"""裝備（跑鞋）紀錄：每次跑步穿哪雙鞋、每雙鞋累計跑了多少公里。

資料存在使用者設定的 "gear" 這一項（和其他設定一樣存在本機或使用者自己的 intervals.icu）：

    {"shoes": [{"id": "s1", "name": "鞋名", "base_km": 120.0, "retired": False}],
     "log": {"<活動 ID>": ["s1", 10.2, "2026-12-03"]}}

- base_km：開始記錄之前已經跑的公里數，加上已經「結算」的舊紀錄。
- log：最近的跑步各穿哪雙鞋。里程記在這裡，不依賴畫面載入的資料範圍；
  超過 LOG_KEEP_DAYS 的紀錄會結算進 base_km（compact），存檔不會越長越大。

這個模組不依賴 Streamlit；所有修改都回傳新的 dict，不改動傳進來的那一份。
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

import pandas as pd

MAX_SHOES = 20
NAME_MAX = 40
MAX_BASE_KM = 20000.0
MAX_RUN_KM = 500.0
LOG_KEEP_DAYS = 60  # 這麼多天內的紀錄逐筆保留（可以改選鞋子、算配速），更早的結算進 base_km
RECENT_DAYS = 30  # 畫面上列出這麼多天內的跑步讓使用者選鞋（要比 LOG_KEEP_DAYS 短，結算掉的跑步才不會被重複記錄）
MAX_LOG = 400
WARN_KM = 500.0  # 一般跑鞋的中底大約 500–800 km 後明顯退化
REPLACE_KM = 800.0


def empty() -> dict[str, Any]:
    return {"shoes": [], "log": {}}


def _km(v, hi: float) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0 <= v <= hi


def _day(v) -> date | None:
    try:
        return date.fromisoformat(v) if isinstance(v, str) and len(v) == 10 else None
    except ValueError:
        return None


def valid(v) -> bool:
    """存檔裡的 gear 是否可以直接使用（存檔可能損毀或被改過：型別、範圍、長度都檢查）。"""
    if not isinstance(v, dict) or set(v) != {"shoes", "log"}:
        return False
    shoes, log = v["shoes"], v["log"]
    if not isinstance(shoes, list) or len(shoes) > MAX_SHOES or not isinstance(log, dict) or len(log) > MAX_LOG:
        return False
    for s in shoes:
        if not (isinstance(s, dict) and set(s) == {"id", "name", "base_km", "retired"}):
            return False
        if not (isinstance(s["id"], str) and s["id"][:1] == "s" and s["id"][1:].isascii() and s["id"][1:].isdigit() and len(s["id"]) <= 6):
            return False
        if not (isinstance(s["name"], str) and 0 < len(s["name"]) <= NAME_MAX and s["name"] == s["name"].strip()):
            return False
        if any(ord(c) < 32 or ord(c) == 127 for c in s["name"]):  # 單行純文字，不收換行與控制字元
            return False
        if not (_km(s["base_km"], MAX_BASE_KM) and isinstance(s["retired"], bool)):
            return False
    ids = {s["id"] for s in shoes}
    if len(ids) != len(shoes):
        return False
    for run_id, entry in log.items():
        if not (isinstance(run_id, str) and 0 < len(run_id) <= 64 and isinstance(entry, list) and len(entry) == 3):
            return False
        if not (entry[0] in ids and _km(entry[1], MAX_RUN_KM) and _day(entry[2])):
            return False
    return True


def _clean_name(name: str) -> str:
    return " ".join(str(name).split())[:NAME_MAX]


def _check_name(gear: dict, name: str, except_id: str | None = None) -> None:
    if not name:
        raise ValueError("請輸入鞋子的名稱")
    if any(s["name"].casefold() == name.casefold() and s["id"] != except_id for s in gear["shoes"]):
        raise ValueError(f"已經有一雙叫「{name}」的鞋子了")


def add_shoe(gear: dict, name: str, base_km: float = 0.0) -> dict:
    """新增一雙鞋。名稱空白、重複或數量超過上限時丟出 ValueError（訊息可以直接顯示給使用者）。"""
    name = _clean_name(name)
    _check_name(gear, name)
    if len(gear["shoes"]) >= MAX_SHOES:
        raise ValueError(f"最多記錄 {MAX_SHOES} 雙鞋，請先刪除不再需要的")
    if not _km(base_km, MAX_BASE_KM):
        raise ValueError("已跑里程不正確")
    used = {int(s["id"][1:]) for s in gear["shoes"]}
    next_id = max(used, default=0) + 1
    if next_id > 99999:  # 編號最多 5 位數（valid 的上限）：用完就改找最小的空號，不然下次載入整份紀錄會驗證失敗
        next_id = min(set(range(1, MAX_SHOES + 2)) - used)
    shoe = {"id": f"s{next_id}", "name": name, "base_km": round(float(base_km), 1), "retired": False}
    return {"shoes": [*gear["shoes"], shoe], "log": dict(gear["log"])}


def update_shoe(gear: dict, shoe_id: str, *, name: str, base_km: float, retired: bool) -> dict:
    name = _clean_name(name)
    _check_name(gear, name, except_id=shoe_id)
    if not _km(base_km, MAX_BASE_KM):
        raise ValueError("已跑里程不正確")
    shoes = [
        {**s, "name": name, "base_km": round(float(base_km), 1), "retired": bool(retired)} if s["id"] == shoe_id else s
        for s in gear["shoes"]
    ]
    return {"shoes": shoes, "log": dict(gear["log"])}


def remove_shoe(gear: dict, shoe_id: str) -> dict:
    """刪除一雙鞋，連同它的跑步紀錄。"""
    return {
        "shoes": [s for s in gear["shoes"] if s["id"] != shoe_id],
        "log": {k: e for k, e in gear["log"].items() if e[0] != shoe_id},
    }


def assign(gear: dict, run_id: str, shoe_id: str | None, km: float, day: date) -> dict:
    """記錄某次跑步穿哪雙鞋；shoe_id 為 None 表示取消記錄。"""
    log = {k: e for k, e in gear["log"].items() if k != str(run_id)}
    if shoe_id is not None:
        if shoe_id not in {s["id"] for s in gear["shoes"]}:
            raise ValueError("找不到這雙鞋")
        log[str(run_id)] = [shoe_id, round(min(max(float(km), 0.0), MAX_RUN_KM), 2), day.isoformat()]
    return {"shoes": list(gear["shoes"]), "log": log}


def compact(gear: dict, today: date) -> dict:
    """把超過 LOG_KEEP_DAYS 的紀錄結算進各雙鞋的 base_km（總里程不變）。沒有東西要結算時回傳原本那一份。"""
    cutoff = today - timedelta(days=LOG_KEEP_DAYS)
    dated = sorted(gear["log"].items(), key=lambda kv: kv[1][2])
    old = [kv for kv in dated if date.fromisoformat(kv[1][2]) < cutoff]
    keep = dated[len(old):]
    if len(keep) > MAX_LOG:  # 一天跑很多次也不會超過上限：最舊的先結算
        old, keep = old + keep[: len(keep) - MAX_LOG], keep[len(keep) - MAX_LOG:]
    if not old:
        return gear
    folded: dict[str, float] = {}
    for _, (shoe_id, km, _) in old:
        folded[shoe_id] = folded.get(shoe_id, 0.0) + km
    shoes = [
        {**s, "base_km": round(min(s["base_km"] + folded[s["id"]], MAX_BASE_KM), 1)} if s["id"] in folded else s
        for s in gear["shoes"]
    ]
    return {"shoes": shoes, "log": dict(keep)}


def totals(gear: dict) -> dict[str, float]:
    """每雙鞋的累計里程（km）。"""
    out = {s["id"]: float(s["base_km"]) for s in gear["shoes"]}
    for shoe_id, km, _ in gear["log"].values():
        out[shoe_id] = out.get(shoe_id, 0.0) + km
    return out


def shoe_of(gear: dict, run_id: str) -> str | None:
    entry = gear["log"].get(str(run_id))
    return entry[0] if entry else None


def wear_note(km: float) -> str:
    """依累計里程給的一句提醒（沒有需要提醒時為空字串）。"""
    if km >= REPLACE_KM:
        return f"已超過 {REPLACE_KM:.0f} km，緩震多半已經退化，建議換新"
    if km >= WARN_KM:
        return f"已超過 {WARN_KM:.0f} km，留意緩震與鞋底磨損"
    return ""


STATS_COLUMNS = ["id", "name", "retired", "total_km", "recent_runs", "recent_km", "pace_s_per_km", "avg_hr", "last_day"]


def shoe_stats(gear: dict, runs: pd.DataFrame) -> pd.DataFrame:
    """每雙鞋一列：累計里程，以及逐筆保留的紀錄（近 LOG_KEEP_DAYS 天）的次數、距離、平均配速、平均心率、最後一次穿的日期。

    配速與心率取自載入的跑步資料（runs），依時間加權；紀錄裡有、但不在載入範圍內的跑步只算進次數與距離。
    """
    total = totals(gear)
    by_id = runs.set_index("id") if not runs.empty else None
    rows = []
    for s in gear["shoes"]:
        entries = [(rid, e) for rid, e in gear["log"].items() if e[0] == s["id"]]
        dist_km = time_s = hr_weighted = hr_time = 0.0
        for rid, _e in entries:
            if by_id is None or rid not in by_id.index:
                continue
            run = by_id.loc[rid]
            km, secs = float(run["distance_km"]), float(run["moving_time_s"])
            if km <= 0 or secs <= 0:
                continue
            dist_km, time_s = dist_km + km, time_s + secs
            hr = pd.to_numeric(run["avg_hr"], errors="coerce")
            if pd.notna(hr) and hr > 0:
                hr_weighted, hr_time = hr_weighted + float(hr) * secs, hr_time + secs
        rows.append({
            "id": s["id"], "name": s["name"], "retired": s["retired"], "total_km": total[s["id"]],
            "recent_runs": len(entries), "recent_km": sum(e[1] for _, e in entries),
            "pace_s_per_km": time_s / dist_km if dist_km else None,
            "avg_hr": hr_weighted / hr_time if hr_time else None,
            "last_day": max((date.fromisoformat(e[2]) for _, e in entries), default=None),
        })
    return pd.DataFrame(rows, columns=STATS_COLUMNS)
