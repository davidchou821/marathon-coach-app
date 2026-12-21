"""Marathon Coach — Streamlit 儀表板。執行：streamlit run app.py

這個檔案只負責每次重跑的流程：登入 → 還原設定 → 側邊欄 → 載入資料 → 決定 VDOT → 畫出四個分頁。
畫面與登入的細節在 marathon_coach/ui/，計算在 marathon_coach/（不依賴 Streamlit）。
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import streamlit as st

from marathon_coach import __version__, analysis, goals, predict
from marathon_coach.dotenv import load_dotenv
from marathon_coach.intervals import IntervalsError
from marathon_coach.ui import auth as auth_mod
from marathon_coach.ui import data, gear_view, plan_view, prediction, prefs, race_pacing, sidebar, style
from marathon_coach.ui.context import Ctx

ROOT = Path(__file__).parent
MIN_HR_RESERVE = 30  # 最大心率與靜止心率至少差這麼多 bpm；更小多半是填錯
_ICON = ROOT / "assets" / "icon.png"
st.set_page_config(page_title="Marathon Coach", page_icon=str(_ICON) if _ICON.exists() else "🏃", layout="wide")
style.apply()
load_dotenv(ROOT / ".env")


def app_version() -> str:
    """讀 .git 取得目前的 commit（不需要 git 指令），方便確認雲端是否已更新到最新版；正式版號見 marathon_coach.__version__。"""
    git = ROOT / ".git"
    try:
        head = (git / "HEAD").read_text().strip()
        if head.startswith("ref: "):
            ref = head[5:]
            ref_file = git / ref
            if ref_file.exists():
                return ref_file.read_text().strip()[:7]
            for line in (git / "packed-refs").read_text().splitlines():
                if line.endswith(" " + ref):
                    return line[:7]
            return "?"
        return head[:7]
    except OSError:
        return "?"


# ---------- 登入 ----------

auth = auth_mod.resolve()
auth_mod.sync_owner_cookie(auth)
auth_mod.stop_on_config_errors(auth)
auth_mod.require_password(auth)

# ---------- 設定與側邊欄 ----------

today = auth_mod.local_today(auth)
prefs.restore_settings(auth, today)
inp = sidebar.render(auth, today)
prefs.persist_settings(auth, today)
with st.sidebar:  # 存檔之後才寫這句，才能照實反映這次有沒有存成功
    st.caption(prefs.storage_note(auth))

oldest = today - timedelta(weeks=inp.history_weeks)

st.title("🏃 Marathon Coach")
attribution_box = st.container()  # 資料來源標示：緊接在標題下方（見下方 garmin_sources）
race_over = inp.race_date < today
if race_over:
    st.info(
        f"🏁 **{inp.race}比賽（{inp.race_date:%Y/%m/%d}）已經結束。** 要準備下一場，請在左側「目標設定」填入新的比賽日期；"
        "在那之前，下方的成績預測仍會依最新的跑步資料更新。"
        if inp.goal_type == goals.RACE_FOCUS else
        f"🏁 **「{inp.goal_type}」這一期計劃（到 {inp.race_date:%Y/%m/%d}）已經結束。** 要開始下一期，請在左側「目標設定」填入新的計劃結束日。"
    )

# ---------- 載入資料 ----------

try:
    if inp.source == "intervals.icu":
        if not inp.api_key or not inp.athlete_id:
            st.info(
                "請在左側輸入你自己的 intervals.icu **Athlete ID** 與 **API Key**（點左上角 » 打開側邊欄），"
                "或先選「模擬資料」試用。" if auth.multi_user else
                "請在左側輸入 intervals.icu 的 API Key 與 Athlete ID，或先選「模擬資料」試用。"
            )
            st.stop()
        # newest 多加一天，確保今天的活動不會因時區被排除
        runs, activity_log, wellness, efforts, hr_vdot, hr_max, hr_rest = data.load_intervals(
            inp.api_key, inp.athlete_id, oldest, today + timedelta(days=1),
            inp.hr_max_override, inp.hr_rest_override, inp.min_hr_frac, inp.hr_method,
        )
    else:
        st.caption("目前顯示的是**模擬資料**。")
        runs, activity_log, wellness, efforts, hr_vdot, hr_max, hr_rest = data.load_demo(
            today, inp.hr_max_override, inp.hr_rest_override, inp.min_hr_frac, inp.hr_method
        )
except IntervalsError as e:
    st.error(data.md_text(e))
    st.stop()

if hr_max and hr_max - hr_rest < MIN_HR_RESERVE:
    st.error(
        f"心率設定不合理：最大心率 {hr_max:.0f} bpm、靜止心率 {hr_rest:.0f} bpm，兩者至少要差 {MIN_HR_RESERVE} bpm 才能推估。"
        "請到左側「進階設定」修正（填 0 會自動判斷）。"
    )
    st.stop()

if runs.empty:
    st.warning(f"近 {inp.history_weeks} 週沒有跑步紀錄（共收到 {len(activity_log)} 筆活動，請看下方資料檢查）。")
    prediction.render_activity_log(activity_log, runs, oldest, today, expanded=True)
    st.stop()

# intervals.icu API 條款 1.1 ＋ Garmin API Brand Guidelines：顯示或運用 Garmin 裝置來源的資料時，
# 必須在資料畫面的標題旁標示「Garmin [裝置型號]」，不能藏在註腳、提示或可收合的區塊裡；
# 推算出來的結果（預測、課表）也要標明 Garmin 是資料來源之一。沒有 Garmin 裝置的資料時不標示。
garmin_sources = analysis.garmin_devices(runs)
garmin_note = (
    f"資料來源：{'、'.join(garmin_sources)}（經 intervals.icu 同步）；成績預測與訓練計劃部分依據 Garmin 裝置的資料推算"
    if garmin_sources else ""
)
if garmin_note:
    with attribution_box:
        st.markdown(
            f"資料來源：**{'、'.join(data.md_text(n) for n in garmin_sources)}**（經 intervals.icu 同步）　·　"
            "成績預測與訓練計劃部分依據 Garmin 裝置的資料推算。"
        )

# ---------- 目前的 VDOT ----------

best = analysis.current_vdot(efforts, today, inp.lookback)
effort_vdot = float(best["vdot"]) if best is not None else None
hr_current = analysis.current_hr_vdot(hr_vdot, today, 4)
hr_vdot_value = hr_current[0] if hr_current else None

if effort_vdot is None and hr_vdot_value is None:
    st.warning(
        f"近 {inp.lookback} 週找不到有效的全力努力（3K 以上，且心率達最大心率 {inp.min_hr_frac:.0%}），"
        "也沒有足夠的心率資料可推估。可在進階設定放寬條件，或安排一次 5K／10K 測驗。"
    )
    prediction.render_activity_log(activity_log, runs, oldest, today)
    st.stop()

if inp.vdot_source == "兩者平均" and effort_vdot is not None and hr_vdot_value is not None:
    vdot, vdot_used = (effort_vdot + hr_vdot_value) / 2, "兩者平均"
elif (inp.vdot_source == "心率推估" and hr_vdot_value is not None) or effort_vdot is None:
    vdot, vdot_used = hr_vdot_value, "心率推估"
else:
    vdot, vdot_used = effort_vdot, "全力區段"
if vdot_used != inp.vdot_source:
    st.info(f"「{inp.vdot_source}」資料不足，預測改用「{vdot_used}」VDOT。")

stats = analysis.training_stats(runs, today, 8)
ctx = Ctx(
    auth=auth, today=today,
    source=inp.source, api_key=inp.api_key, athlete_id=inp.athlete_id, history_weeks=inp.history_weeks, oldest=oldest,
    race=inp.race, race_date=inp.race_date, goal_text=inp.goal_text,
    lookback=inp.lookback, min_hr_frac=inp.min_hr_frac, hr_method=inp.hr_method,
    runs=runs, activity_log=activity_log, wellness=wellness, efforts=efforts, hr_vdot=hr_vdot, hr_max=hr_max, hr_rest=hr_rest,
    best=best, effort_vdot=effort_vdot, hr_current=hr_current, hr_vdot_value=hr_vdot_value, vdot=vdot, vdot_used=vdot_used,
    stats=stats,
    predictions={
        r: predict.predict(r, vdot, stats["weekly_km"], stats["mean_pace_s_per_km"], stats["longest_km"]) for r in predict.RACES
    },
    garmin_note=garmin_note, race_over=race_over,
    goal_type=inp.goal_type, vo2_target=inp.vo2_target, speed_dist=inp.speed_dist, speed_goal_text=inp.speed_goal_text,
    base_km=inp.base_km, health_km=inp.health_km,
)

# ---------- 畫面 ----------

prediction.render_summary(ctx)
# 非比賽目標沒有比賽日，不顯示「賽事配速」
tab_pred, tab_plan, *tab_pacing, tab_gear = st.tabs(
    ["📈 成績預測", "🗓️ 訓練計劃"] + (["🏁 賽事配速"] if ctx.racing else []) + ["👟 裝備"]
)
with tab_pred:
    prediction.render_prediction(ctx)
with tab_plan:
    plan_view.render_plan(ctx)
for tab in tab_pacing:
    with tab:
        race_pacing.render_pacing(ctx)
with tab_gear:
    gear_view.render_gear(ctx)
prediction.render_activity_log(activity_log, runs, oldest, today)

st.caption(f"最大心率 {hr_max:.0f} bpm、靜止心率 {hr_rest:.0f} bpm。預測僅供參考，非醫療建議。　版本 v{__version__}（{app_version()}）")
