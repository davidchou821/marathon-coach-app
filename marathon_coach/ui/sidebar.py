"""側邊欄：資料來源（含多人模式的 Key 輸入、主人登入）、目標設定、進階設定。回傳使用者的選擇。"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date

import streamlit as st

from marathon_coach import goals, predict

from . import auth as auth_mod
from . import data, prefs
from .auth import Auth
from .data import HISTORY_WEEKS, HR_METHODS, VDOT_SOURCES


@dataclass
class Inputs:
    source: str
    api_key: str = field(repr=False)  # 不出現在 repr／錯誤訊息裡
    athlete_id: str
    history_weeks: int
    race: str
    race_date: date
    goal_text: str
    lookback: int
    vdot_source: str
    hr_max_override: float | None  # None = 自動
    hr_rest_override: float | None
    min_hr_frac: float
    hr_method: str
    goal_type: str = goals.GOAL_TYPES[0]  # 「比賽」或非比賽的訓練目標
    vo2_target: float = 0  # 0 = 自動（目前值 + 2）
    speed_dist: str = "5K"
    speed_goal_text: str = ""
    base_km: float = 0  # 0 = 自動
    health_km: float = 0  # 0 = 維持目前的量


def _multi_user_credentials(auth: Auth) -> tuple[str, str]:
    """多人模式：每個人輸入自己的 Athlete ID 與 Key（只留在這次連線）。"""
    st.session_state.setdefault("mu_athlete", st.session_state.get("_mu_athlete", ""))
    st.session_state.setdefault("mu_key", st.session_state.get("_mu_key", ""))
    st.text_input("Athlete ID", key="mu_athlete", placeholder="i123456", on_change=prefs.store_credentials,
                  help="intervals.icu → Settings 頁面最下方的「Developer Settings」可以看到")
    st.text_input("API Key", key="mu_key", type="password", on_change=prefs.store_credentials,
                  help="intervals.icu → Settings → Developer Settings 產生；只用在這次連線，不會存下來")
    api_key, athlete_id = prefs.active_credentials(auth)
    if st.session_state.get("_mu_athlete") and not athlete_id:
        st.error("Athlete ID 格式不正確：應該是 i 開頭的那串，例如 i123456。")
    st.caption("🔒 Key 只用在這次連線、不會儲存；設定存在你自己的 intervals.icu。下載的跑步資料會暫存在伺服器上加快速度，"
               "按「登出」會一併清除。用完可到 intervals.icu 重新產生 Key。")
    if auth_mod.viewer_email():
        st.caption(f"Streamlit 登入帳號：{auth_mod.viewer_email()}")
    if auth_mod.owner_token_in_url():  # 帶了主人連結卻沒認出來：告訴主人是哪裡沒設好
        st.warning("網址帶了 ?owner=，但跟 Secrets 的 OWNER_TOKEN 不一致，或 Secrets 還沒設定 OWNER_TOKEN／"
                   "INTERVALS_ATHLETE_ID／INTERVALS_API_KEY，或改完還沒 Reboot。", icon="⚠️")
    if auth.owner_token:
        with st.expander("主人登入"):
            typed = st.text_input("主人密語（OWNER_TOKEN）", type="password", key="owner_token_input",
                                  help="網址的 ?owner= 被丟掉時，在這裡輸入一次，這台裝置之後就會記住")
            if typed and auth_mod.login_throttle().locked():
                st.error(auth_mod.TOO_MANY_ATTEMPTS)
            elif typed and auth.owner_login(typed):
                st.session_state.pop("owner_token_input", None)
                st.rerun()
            elif typed:
                auth_mod.login_throttle().record_failure()
                time.sleep(auth_mod.FAILED_LOGIN_DELAY_S)
                st.error("主人密語不正確")
    if api_key and st.button("登出", help="清除這次連線輸入的 Key 與設定，以及伺服器上暫存的你的資料"):
        data.forget_user(api_key, athlete_id)
        for k in [k for k in st.session_state.keys() if k != "_authed"]:
            del st.session_state[k]
        st.rerun()
    return api_key, athlete_id


def _server_credentials_note(auth: Auth) -> None:
    who = (f"（{auth_mod.viewer_email()}）" if auth.by_email else "（主人專用連結）" if auth.by_link
           else "（這台裝置已記住主人）" if auth.by_device else "")
    st.caption("✅ 已從伺服器設定讀取 API Key 與 Athlete ID" + who)
    if (auth.by_link or auth.by_device) and st.button(
            "這台裝置不再記住主人", help="借別人的手機用完、或手機要給別人用時按這個"):
        st.session_state["_owner_logout"] = True
        st.session_state.pop("_owner_typed", None)
        auth_mod.forget_guest()  # 不切回同一分頁前一位訪客的 Key，也要重新輸入密碼
        st.query_params.pop("owner", None)
        st.rerun()


def _source_section(auth: Auth) -> tuple[str, str, str, int]:
    st.header("資料來源")
    for tip in auth_mod.weak_secret_warnings(auth):
        st.warning(tip, icon="🔐")
    env_key = auth.setting("INTERVALS_API_KEY")
    env_athlete = auth.setting("INTERVALS_ATHLETE_ID")
    source = st.radio("來源", prefs.SOURCES, key="source")
    if source != "intervals.icu":
        return source, "", "", HISTORY_WEEKS
    # 從環境變數或 secrets 讀到的 Key 只留在伺服器端，不填進輸入框（避免送到瀏覽器）
    if auth.multi_user:
        api_key, athlete_id = _multi_user_credentials(auth)
    elif env_key and env_athlete:
        api_key, athlete_id = env_key, env_athlete
        _server_credentials_note(auth)
    else:
        api_key = env_key or st.text_input("API Key", type="password", help="建議寫在 .streamlit/secrets.toml，詳見 README")
        athlete_id = env_athlete or st.text_input("Athlete ID", placeholder="i123456")
    history_weeks = st.slider("抓取近幾週資料", 8, 52, key="history_weeks", help="週數越多，第一次下載越久")
    if st.button("重新抓取資料", help="從 intervals.icu 重新下載你的資料（資料預設快取 1 小時）", disabled=not (api_key and athlete_id)):
        data.refresh(api_key, athlete_id)  # 只影響這個帳號；同一個伺服器上其他人的快取不動
        st.session_state.pop("_failed_streams", None)
        st.rerun()
    return source, api_key, athlete_id, history_weeks


def render(auth: Auth, today: date) -> Inputs:
    with st.sidebar:
        source, api_key, athlete_id, history_weeks = _source_section(auth)

        st.header("目標設定")
        goal_type = st.selectbox(
            "目標類型", goals.GOAL_TYPES, key="goal_type",
            help="比賽：以比賽日為終點的週期化計劃（含減量）。其他目標沒有比賽：課表排到「計劃結束日」，內容依目標調整，"
            "「訓練計劃」分頁會顯示目標進度",
        )
        speed_dist, speed_goal_text = st.session_state.get("speed_dist", "5K"), ""
        # 比賽（或計劃）已過時保留原本的日期（下限放寬到那一天），由使用者自己設定下一個
        min_date = min(today, st.session_state["race_date"])
        if goal_type == goals.RACE_FOCUS:
            race = st.radio("距離", list(predict.RACES), horizontal=True, key="race")
            race_date = st.date_input("比賽日期", min_value=min_date, key="race_date")
            goal_text = st.text_input("目標完賽時間（h:mm:ss）", key=f"goal_{race}", help="半馬與全馬的目標分開記住")
        else:
            race = st.session_state["race"]  # 成績預測仍顯示上次選的比賽距離
            goal_text = st.session_state.get(f"goal_{race}", "")
            if goal_type == goals.FOCUS_VO2MAX:
                st.number_input("目標 VO2max（0 = 目前值 +2）", 0, goals.VO2_TARGET_RANGE[1], key="vo2_target",
                                help="以手錶的 VO2max 為準；intervals.icu 沒有手錶數值時改用 VDOT 估計")
            elif goal_type == goals.FOCUS_SPEED:
                speed_dist = st.radio("距離", list(goals.SPEED_DISTS), horizontal=True, key="speed_dist")
                speed_goal_text = st.text_input("目標時間（mm:ss）", key=f"goal_{speed_dist}", help="5K 與 10K 的目標分開記住")
            elif goal_type == goals.FOCUS_BASE:
                st.number_input("目標週跑量 km（0 = 自動）", 0, 200, step=5, key="base_km", help="自動：目前週跑量的 1.5 倍（至少 30 km）")
            else:
                st.number_input("每週跑量 km（0 = 維持目前的量）", 0, 200, step=5, key="health_km")
            race_date = st.date_input("計劃結束日", min_value=min_date, key="race_date",
                                      help="課表排到這一天所在的那週；到期後設定新的結束日，就開始下一期")

        with st.expander("進階設定"):
            lookback = st.slider("VDOT 取近幾週的最佳努力", 4, 16, key="lookback")
            vdot_source = st.radio("預測採用的 VDOT", VDOT_SOURCES, horizontal=True, key="vdot_source")
            hr_max_input = st.number_input("最大心率（0 = 自動以紀錄最高值）", 0, 230, key="hr_max_input")
            hr_rest_input = st.number_input(
                "靜止心率（0 = 自動取 intervals.icu 近 30 天中位數）", 0, 120, key="hr_rest_input",
                help="與 RQ 比較時請用 RQ 的站姿安靜心率",
            )
            min_hr_frac = st.slider("全力判定：區段平均心率 ≥ 最大心率的", 0.70, 0.95, step=0.01, format="%.2f", key="min_hr_frac")
            hr_method = st.radio(
                "心率推估的資料", HR_METHODS, key="hr_method",
                help="活動摘要：用 Garmin 的距離、移動時間、平均心率，數字與 Garmin Connect／RQ 相同；"
                "逐秒資料：扣除前 10 分鐘熱身與停頓再計算，較能排除心率延遲的影響",
            )
    return Inputs(
        source=source, api_key=api_key, athlete_id=athlete_id, history_weeks=history_weeks,
        race=race, race_date=race_date, goal_text=goal_text, lookback=lookback, vdot_source=vdot_source,
        hr_max_override=float(hr_max_input) or None, hr_rest_override=float(hr_rest_input) or None,
        min_hr_frac=min_hr_frac, hr_method=hr_method,
        goal_type=goal_type, vo2_target=float(st.session_state.get("vo2_target") or 0), speed_dist=speed_dist,
        speed_goal_text=speed_goal_text, base_km=float(st.session_state.get("base_km") or 0),
        health_km=float(st.session_state.get("health_km") or 0),
    )
