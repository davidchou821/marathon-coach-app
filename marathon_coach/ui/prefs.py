"""記住使用者設定：存檔內容的驗證、還原與儲存（本機檔案，以及使用者自己的 intervals.icu）。"""

from __future__ import annotations

import hashlib
import math
import os
import time
from datetime import date, timedelta
from pathlib import Path

import streamlit as st

from marathon_coach import gear as gear_mod
from marathon_coach import goals, predict
from marathon_coach import plan as plan_mod
from marathon_coach import settings as user_settings
from marathon_coach.intervals import SAFE_ID, IntervalsClient, IntervalsError

from .auth import ROOT, Auth
from .data import HISTORY_WEEKS, HR_METHODS, VDOT_SOURCES


def settings_path() -> Path:
    """本機存檔的位置（每次讀環境變數，測試與不同部署可以各自指定）。"""
    return Path(os.environ.get("MARATHON_COACH_SETTINGS") or ROOT / "user_settings.json")

def _int_setting(auth: Auth, name: str) -> int:
    try:
        return int(float(auth.setting(name) or 0))
    except ValueError:
        return 0


SOURCES = ["intervals.icu", "模擬資料（試用）"]


PERSIST_KEYS = [
    "source", "history_weeks", "race", "race_date", "goal_半馬", "goal_全馬", "lookback", "vdot_source",
    "hr_max_input", "hr_rest_input", "min_hr_frac", "run_days", "long_day", "max_km", "rq_values", "hr_method",
    "push_test_day", "test_in_plan", "plan_anchor", "auto_tests", "auto_adapt", "plan_frozen", "race_temp", "race_rh", "race_ascent", "race_descent",
    "plan_moves", "gear", "goal_type", "vo2_target", "speed_dist", "goal_5K", "goal_10K", "base_km", "health_km",
]


MAX_AHEAD = timedelta(weeks=plan_mod.MAX_PLAN_WEEKS + 4)  # 存檔裡的日期離今天最多這麼遠


INT_RANGES = {"history_weeks": (8, 52), "lookback": (4, 16), "hr_max_input": (0, 230), "hr_rest_input": (0, 120), "max_km": (0, 200),
              "race_temp": (-10, 40), "race_rh": (10, 100),
              "race_ascent": (0, 3000), "race_descent": (0, 3000),
              "vo2_target": (0, goals.VO2_TARGET_RANGE[1]), "base_km": (0, 200), "health_km": (0, 200)}
PLAN_KEYS = set(predict.RACES) | set(plan_mod.FOCUSES)  # 固定的計劃屬於哪個目標：比賽距離，或非比賽的訓練目標


def _num(v, lo: float, hi: float) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and lo <= v <= hi


def _int(v, lo: int, hi: int) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def _near(v, today: date) -> bool:
    return isinstance(v, date) and abs(v - today) <= MAX_AHEAD


def _weekdays(v) -> bool:
    return isinstance(v, list) and len(v) <= 7 and all(_int(d, 0, 6) for d in v)


def _valid_anchor(v, today: date) -> bool:
    if v is None:
        return True
    if not isinstance(v, dict) or v.get("race") not in PLAN_KEYS or not _near(v.get("start"), today):
        return False
    if not (_num(v.get("km"), 5, 200) and _num(v.get("long_km"), 3, 45)):
        return False
    if not (v.get("vdot") is None or _num(v["vdot"], 20, 85)) or not (v.get("test_day") is None or _near(v["test_day"], today)):
        return False
    adjust = v.get("adjust", {})
    if not isinstance(adjust, dict) or len(adjust) > plan_mod.MAX_PLAN_WEEKS:
        return False
    for week, ov in adjust.items():
        if not (isinstance(week, str) and week.isascii() and week.isdigit() and 1 <= int(week) <= plan_mod.MAX_PLAN_WEEKS):
            return False
        if not (isinstance(ov, dict) and set(ov) <= {"km", "long"} and all(_num(x, 1, 300) for x in ov.values())):
            return False
    base = v.get("base")
    if base is not None and not (isinstance(base, dict) and _weekdays(base.get("run_days")) and _int(base.get("long_day"), 0, 6)):
        return False
    schedules = v.get("schedules", [])
    return isinstance(schedules, list) and len(schedules) <= plan_mod.MAX_PLAN_WEEKS and all(
        isinstance(c, dict) and _near(c.get("from"), today) and _weekdays(c.get("run_days")) and _int(c.get("long_day"), 0, 6)
        for c in schedules
    )


PHASES = {"基礎期", "強化期", "巔峰期", "減量期", "比賽週", plan_mod.HEALTH_PHASE}
WORKOUT_KINDS = {"E", "Strides", "L", "T", "I", "M", "Test", "Sharpen", "Race"}


def _text(v, limit: int) -> bool:
    """單行純文字：長度在上限內，而且沒有換行或其他控制字元。

    存檔裡的文字會被放進畫面與匯出檔：換行可以讓後面的內容跳出原本的區塊（HTML 區塊、.ics 的欄位），所以一律不收。
    """
    return isinstance(v, str) and len(v) <= limit and not any(ord(c) < 32 or ord(c) == 127 for c in v)


def frozen_for(anchor: dict) -> dict:
    """已凍結的週屬於哪一份計劃：比賽距離與起點。使用者改了起點（重新排整份計劃）之後，舊的凍結資料就不再適用。"""
    return {"race": anchor["race"], "start": anchor["start"], "km": anchor["km"], "long_km": anchor["long_km"]}


def _valid_frozen(v, today: date) -> bool:
    """已結束的週當時的計劃（plan.freeze_week 的結果）。和其他存檔一樣可能被改過：型別、範圍、長度都要檢查。"""
    if v is None:
        return True
    if not isinstance(v, dict) or set(v) != {"for", "weeks"}:
        return False
    owner, weeks = v["for"], v["weeks"]
    if not (isinstance(owner, dict) and set(owner) == {"race", "start", "km", "long_km"} and owner["race"] in PLAN_KEYS
            and _near(owner["start"], today) and _num(owner["km"], 5, 200) and _num(owner["long_km"], 3, 45)):
        return False
    if not isinstance(weeks, list) or len(weeks) > plan_mod.MAX_PLAN_WEEKS:
        return False
    for w in weeks:
        if not (isinstance(w, dict) and set(w) == {"start", "phase", "cutback", "target", "long", "w", "n"}):
            return False
        if not (_near(w["start"], today) and w["start"].weekday() == 0 and w["phase"] in PHASES and isinstance(w["cutback"], bool)
                and _num(w["target"], 0, 300) and _num(w["long"], 0, 60)):
            return False
        if not (isinstance(w["w"], list) and len(w["w"]) <= 8 and isinstance(w["n"], list) and len(w["n"]) <= plan_mod.FROZEN_NOTES_MAX
                and all(_text(n, 120) for n in w["n"])):
            return False
        for item in w["w"]:
            if not (isinstance(item, list) and len(item) == 4 and _int(item[0], 0, 6) and item[1] in WORKOUT_KINDS
                    and _num(item[2], 0, 100) and _text(item[3], 80)):
                return False
    return len({w["start"] for w in weeks}) == len(weeks)


def frozen_weeks(anchor: dict | None, today: date) -> list[dict]:
    """這份固定計劃已凍結的週（沒有、或屬於別的起點時回傳空清單）。

    只有已經結束的週才會被凍結。存檔裡若出現還沒結束的週（存檔被改過），一律忽略：
    不然它可以把接下來的課表換成任意內容，還會被推送到行事曆。
    """
    stored = st.session_state.get("plan_frozen")
    if not anchor or not stored or stored.get("for") != frozen_for(anchor):
        return []
    return [w for w in stored["weeks"] if w["start"] + timedelta(days=7) <= today]


def add_frozen_weeks(anchor: dict, new: list[dict], today: date) -> None:
    """把剛結束的週加進凍結資料（呼叫端之後要存檔）。"""
    weeks = {w["start"]: w for w in frozen_weeks(anchor, today)}
    weeks.update({w["start"]: w for w in new})
    st.session_state["plan_frozen"] = {"for": frozen_for(anchor), "weeks": [weeks[k] for k in sorted(weeks)]}


def _valid_moves(v, today: date) -> bool:
    """手動挪課：[{"from": 原本的日期, "to": 挪到的日期}]，兩天在同一週（週一到週日）。"""
    return isinstance(v, list) and len(v) <= plan_mod.MAX_MOVES and all(
        isinstance(m, dict) and set(m) == {"from", "to"} and _near(m["from"], today) and _near(m["to"], today)
        and plan_mod.plan_start(m["from"]) == plan_mod.plan_start(m["to"])
        for m in v
    )


MOVES_KEEP = timedelta(weeks=plan_mod.MAX_PLAN_WEEKS)  # 比這更早的挪課不再需要（計劃最長就這麼久）


def plan_moves() -> list[tuple[date, date]]:
    """目前的手動挪課，依套用順序。"""
    return [(m["from"], m["to"]) for m in st.session_state.get("plan_moves") or []]


def set_plan_moves(moves: list[tuple[date, date]], today: date) -> None:
    """存回手動挪課（呼叫端之後要存檔）：太舊的丟掉，總數不超過上限（保留最新的）。"""
    kept = [(a, b) for a, b in moves if a >= today - MOVES_KEEP][-plan_mod.MAX_MOVES:]
    st.session_state["plan_moves"] = [{"from": a, "to": b} for a, b in kept]


def _gear_key(source: str) -> str:
    """模擬資料的跑步不是真的：記在另一個只留在這次連線的位置，不混進真正的里程，也不存檔。"""
    return "gear" if source == SOURCES[0] else "_gear_demo"


def gear(source: str) -> dict:
    """目前的裝備紀錄（鞋子與每次跑步穿哪雙）。"""
    return st.session_state.get(_gear_key(source)) or gear_mod.empty()


def set_gear(source: str, value: dict) -> None:
    """存回裝備紀錄（呼叫端之後要存檔）。"""
    st.session_state[_gear_key(source)] = value


def _valid(key: str, value, today: date) -> bool:
    """存檔（本機檔案或 intervals.icu 上的備註）裡的值是否可以直接套用。

    存檔可能損毀、來自舊版，或被人改過：型別與範圍都要檢查，任何不合格的值都丟掉改用預設值，
    不能讓它使程式當掉或空轉（例如比賽日期填到西元 9999 年）。
    """
    checks = {
        "source": lambda v: v in SOURCES,
        "race": lambda v: v in predict.RACES,
        "goal_type": lambda v: v in goals.GOAL_TYPES,
        "speed_dist": lambda v: v in goals.SPEED_DISTS,
        "goal_5K": lambda v: _text(v, 20), "goal_10K": lambda v: _text(v, 20),
        "vdot_source": lambda v: v in VDOT_SOURCES,
        "race_date": lambda v: _near(v, today),  # 已過的比賽日期照樣保留：畫面會顯示「比賽已結束」，不自動換成新日期
        "run_days": _weekdays,
        "long_day": lambda v: _int(v, 0, 6),
        "goal_半馬": lambda v: _text(v, 20), "goal_全馬": lambda v: _text(v, 20),
        "rq_values": lambda v: isinstance(v, dict) and len(v) <= 2000 and all(
            isinstance(k, str) and len(k) <= 64 and (x is None or _num(x, 0, 200)) for k, x in v.items()
        ),
        "hr_method": lambda v: v in HR_METHODS,
        "push_test_day": lambda v: _near(v, today) and v >= today,
        "test_in_plan": lambda v: isinstance(v, bool),
        "auto_tests": lambda v: isinstance(v, bool),
        "auto_adapt": lambda v: isinstance(v, bool),
        "min_hr_frac": lambda v: _num(v, 0.70, 0.95),
        "plan_anchor": lambda v: _valid_anchor(v, today),
        "plan_frozen": lambda v: _valid_frozen(v, today),
        "plan_moves": lambda v: _valid_moves(v, today),
        "gear": gear_mod.valid,
        **{name: (lambda v, r=r: _int(v, *r)) for name, r in INT_RANGES.items()},
    }
    if key not in checks:
        return False
    try:
        return bool(checks[key](value))
    except Exception:  # 型別完全不對（例如該是字串的地方放了 list）
        return False


def active_credentials(auth: Auth) -> tuple[str, str]:
    """目前使用者的 (API Key, Athlete ID)：多人模式取自側邊欄輸入（只存在這次連線），否則取自伺服器設定。"""
    if auth.multi_user:
        key, athlete = str(st.session_state.get("_mu_key", "")), str(st.session_state.get("_mu_athlete", ""))
        # 格式不對的 Athlete ID 不送出任何請求（側邊欄會提示）
        return key, athlete if SAFE_ID.fullmatch(athlete) else ""
    return auth.setting("INTERVALS_API_KEY"), auth.setting("INTERVALS_ATHLETE_ID")


def store_credentials() -> None:
    """輸入框沒顯示時（例如切到模擬資料）Streamlit 會清掉它的值，所以另存一份在這次連線的狀態裡（只在記憶體）。"""
    st.session_state["_mu_athlete"] = str(st.session_state.get("mu_athlete", "")).strip()
    st.session_state["_mu_key"] = str(st.session_state.get("mu_key", "")).strip()


def settings_client(auth: Auth) -> IntervalsClient | None:
    """有 Key 時，設定也存一份到使用者自己的 intervals.icu，手機與電腦共用（SETTINGS_STORE=local 可關閉）。"""
    key, athlete = active_credentials(auth)
    if not key or not athlete or (auth.setting("SETTINGS_STORE") == "local" and not auth.multi_user):
        return None
    try:
        return IntervalsClient(key, athlete, cache_dir=None, timeout=10)
    except IntervalsError:  # Athlete ID 格式不正確：載入資料時會顯示錯誤訊息
        return None


# 只屬於目前這個身分的暫存狀態（不是設定本身）：換人時要一起清掉
PER_USER_STATE = ["_gear_demo", "_incoming", "_frozen_not_synced", "_remote_retry_at", "_saved_local", "_sched_pending", "_failed_streams"]


def restore_settings(auth: Auth, today: date) -> None:
    """第一次載入（或多人模式換人）時讀取存檔；每次重跑時，把未顯示而被清掉的元件狀態補回來。"""
    if auth.multi_user:  # 以 Athlete ID ＋ Key 雜湊辨識使用者（填完兩欄才算登入）
        key, athlete = active_credentials(auth)
        owner = f"{athlete}:{hashlib.sha256(key.encode()).hexdigest()[:12]}" if key and athlete else ""
    else:
        owner = "local"
    if st.session_state.get("_prefs_for") != owner:
        defaults = {
            "source": SOURCES[0] if (auth.setting("INTERVALS_API_KEY") or auth.multi_user) else SOURCES[1],
            "history_weeks": HISTORY_WEEKS, "race": "全馬", "race_date": today + timedelta(weeks=16),
            "goal_半馬": "1:45:00", "goal_全馬": "3:45:00", "lookback": 8, "vdot_source": VDOT_SOURCES[0],
            "hr_max_input": _int_setting(auth, "HR_MAX"), "hr_rest_input": _int_setting(auth, "HR_REST"),
            "min_hr_frac": 0.85, "max_km": 0, "rq_values": {}, "hr_method": HR_METHODS[0], "test_in_plan": True,
            "auto_tests": True, "auto_adapt": True, "race_temp": 12, "race_rh": 70, "race_ascent": 0, "race_descent": 0,
            "goal_type": goals.GOAL_TYPES[0], "vo2_target": 0, "speed_dist": "5K", "base_km": 0, "health_km": 0,
            **{f"goal_{d}": t for d, t in goals.SPEED_GOAL_DEFAULT.items()},
            "gear": gear_mod.empty(),
        }
        remote = user_settings.load_remote(client) if (client := settings_client(auth)) else None
        st.session_state["_remote_ok"] = remote is not None
        stored = remote or ({} if auth.multi_user else user_settings.load(settings_path()))
        saved = {k: v for k, v in stored.items() if k in PERSIST_KEYS and _valid(k, v, today)}
        prefs = {**defaults, **saved}
        if "_prefs_for" in st.session_state:
            # 這次連線換了一個人（訪客換人，或訪客在側邊欄輸入主人密語變成主人）：清掉上一個身分留在畫面上的
            # 計劃、選項與暫存狀態，套用這個人的設定。不清的話，上一個身分的值會被當成「這台裝置剛改過」，
            # 存檔時蓋掉這個人原本存好的設定（例如主人的跑鞋紀錄與比賽設定）。
            for key in PERSIST_KEYS + ["run_days", "long_day", *PER_USER_STATE]:
                st.session_state.pop(key, None)
            if auth.multi_user:
                prefs["source"] = SOURCES[0]
        st.session_state["_prefs"] = prefs
        # intervals.icu 上還沒有設定時，下一次存檔就把本機設定上傳
        st.session_state["_saved"] = {} if remote == {} else dict(saved)
        st.session_state["_prefs_for"] = owner
    # 上一次存檔時發現別的裝置改過的項目：在元件建立之前套用到這次連線
    for key, value in st.session_state.pop("_incoming", {}).items():
        st.session_state["_prefs"][key] = st.session_state[key] = value
    for key, value in st.session_state["_prefs"].items():
        if key not in st.session_state:
            st.session_state[key] = value


def latest_stored(auth: Auth, today: date) -> dict | None:
    """存檔目前的內容（別的裝置或分頁可能剛改過）；讀不到、或這次連線沒有存檔位置時回傳 None。"""
    if st.session_state.get("_remote_ok") and (client := settings_client(auth)):
        stored = user_settings.load_remote(client)
    elif not auth.multi_user and settings_path().is_file():
        stored = user_settings.load(settings_path())
    else:
        return None
    if stored is None:
        return None
    return {k: v for k, v in stored.items() if k in PERSIST_KEYS and _valid(k, v, today)}


REMOTE_RETRY_S = 60  # 同步到 intervals.icu 失敗後，隔這麼久才再試（每次重試可能要等連線逾時）


def _save_local(auth: Auth, values: dict) -> None:
    if auth.multi_user or values == st.session_state.get("_saved_local"):  # 多人模式不寫伺服器上的共用檔案
        return
    try:
        user_settings.save(settings_path(), values)
    except OSError:
        pass  # 唯讀環境無法存檔時，僅保留在本次連線
    st.session_state["_saved_local"] = dict(values)


REJECTED_STATUSES = {400, 413, 414, 422, 500}  # intervals.icu 收到了但不接受這份內容（例如太長）


def _save_remote(client, values: dict) -> None:
    """存到 intervals.icu。已凍結的週讓存檔變大；如果因此被拒絕，改成不帶那一項再存一次，其他設定照常同步。"""
    slim = {k: v for k, v in values.items() if k != "plan_frozen"}
    if st.session_state.get("_frozen_not_synced"):
        user_settings.save_remote(client, slim)
        return
    try:
        user_settings.save_remote(client, values)
    except IntervalsError as e:
        if not values.get("plan_frozen") or e.status_code not in REJECTED_STATUSES:
            raise
        user_settings.save_remote(client, slim)
        st.session_state["_frozen_not_synced"] = True


def _sync_failed() -> None:
    """同步失敗：記下再試的時間。`_saved` 不更新，所以時間到了之後的下一次重跑會自動再試，改過的設定不會掉。"""
    if "_remote_retry_at" not in st.session_state:
        st.toast("設定暫時傳不到 intervals.icu，稍後會自動再試")
    st.session_state["_remote_retry_at"] = time.monotonic() + REMOTE_RETRY_S


def persist_settings(auth: Auth, today: date) -> None:
    prefs = st.session_state["_prefs"]
    for key in PERSIST_KEYS:
        if key in st.session_state:
            prefs[key] = st.session_state[key]
    changed = {k: prefs[k] for k in PERSIST_KEYS if k in prefs}
    if changed == st.session_state["_saved"]:
        return
    client = settings_client(auth) if st.session_state.get("_remote_ok") else None
    if client and time.monotonic() < st.session_state.get("_remote_retry_at", 0):
        _save_local(auth, changed)  # 還沒到再試的時間：先寫本機，不去等連線逾時
        return
    # 手機與電腦可能同時開著：只把這次連線改過的項目寫回去，其餘沿用存檔裡較新的內容
    theirs = latest_stored(auth, today)
    if client and theirs is None:  # 連讀都讀不到：不要盲目整包覆寫，等一下再試
        _save_local(auth, changed)
        _sync_failed()
        return
    incoming: dict = {}
    if theirs is not None:
        changed, incoming = user_settings.merge(st.session_state["_saved"], changed, theirs)
    _save_local(auth, changed)
    if client:
        try:
            _save_remote(client, changed)
        except Exception:
            _sync_failed()
            return
        if st.session_state.pop("_remote_retry_at", None) is not None:
            st.toast("設定已同步到 intervals.icu")
    st.session_state["_saved"] = dict(changed)
    if incoming:
        # 元件已經建立，不能直接改它的值：記下來，重跑一次，在最上方套用
        st.session_state["_incoming"] = incoming
        st.toast("已套用你在其他裝置上改過的設定")
        st.rerun()


def storage_note(auth: Auth) -> str:
    """側邊欄下方的一句話：設定現在實際上存在哪裡、會不會被記住（要照實說）。"""
    if st.session_state.get("_remote_ok"):
        if "_remote_retry_at" in st.session_state:
            return "⚠️ 設定暫時傳不到 intervals.icu，稍後會自動再試；在那之前請先不要關閉這個頁面。"
        if st.session_state.get("_frozen_not_synced"):
            return ("設定會自動記住，並同步到 intervals.icu（手機與電腦共用）。"
                    "⚠️ 但「已結束的週的計劃」內容太多存不進去，換裝置或重新開啟後，過去的週會依目前的設定重新計算。")
        return "設定會自動記住，並同步到 intervals.icu（手機與電腦共用）"
    if settings_client(auth) is not None:  # 應該要能同步，但一開始就讀不到
        if auth.multi_user:
            return "⚠️ 讀不到你存在 intervals.icu 的設定，這次的修改**不會被記住**。請重新整理頁面再試。"
        return "⚠️ 讀不到 intervals.icu 上的設定，這次的修改只存在這台主機、不會同步到其他裝置。重新整理頁面可以再試。"
    if auth.multi_user:
        return "輸入自己的 Athlete ID 與 API Key 之後，設定才會被記住（存在你自己的 intervals.icu）；在那之前的修改只留在這次連線。"
    return "設定會自動記住，下次開啟會沿用"
