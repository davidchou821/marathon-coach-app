"""把課表推送到 intervals.icu（再同步到 Garmin 手錶）：單獨的 5K 測驗，以及整份計劃。"""

from __future__ import annotations

from datetime import timedelta

import streamlit as st

from marathon_coach import workouts
from marathon_coach import plan as plan_mod
from marathon_coach.intervals import IntervalsClient, IntervalsError
from marathon_coach.vdot import format_pace, training_paces

from .context import Ctx
from .data import md_text


def push_start(ctx: Ctx):
    """推送從哪天開始：今天已經跑過就從明天起，不去動今天已完成（已配對）的課，也不會再補一堂空課。"""
    runs = ctx.runs
    ran_today = runs is not None and not runs.empty and (runs["date"].dt.date == ctx.today).any()
    return ctx.today + timedelta(days=1) if ran_today else ctx.today


def render_garmin_target_hint(ctx: Ctx):
    t_pace = format_pace(training_paces(ctx.vdot)["T"])
    st.info(
        "**手錶上看不到配速目標？** intervals.icu 沒設定跑步閾值配速時，傳到 Garmin 會丟掉每一步的配速目標。"
        f"到 intervals.icu **Settings → 運動設定（Run）→ Threshold Pace**，填入你的 T 閾值配速 **{t_pace}/km**，"
        "再勾選下方「刪除後重新建立」推送一次。"
    )


def render_push_test(ctx: Ctx):
    with st.expander("📲 推送 5K 全力測驗到 Garmin 手錶"):
        if ctx.source != "intervals.icu":
            st.caption("需要使用 intervals.icu 資料來源。")
            return
        next_tue = ctx.today + timedelta(days=(1 - ctx.today.weekday()) % 7 or 7)
        st.session_state.setdefault("push_test_day", next_tue)
        c1, c2 = st.columns([1, 2])
        day = c1.date_input("測驗日期", min_value=ctx.today, key="push_test_day")
        c1.checkbox("排入下方訓練計劃", key="test_in_plan", help="勾選後，計劃中這一天的課會換成 5K 全力測驗；測完後可取消勾選")
        ev = workouts.five_k_test(day, ctx.vdot)
        c2.code(ev["description"].split("\n\n", 1)[1], language=None)
        st.caption(
            "會在 intervals.icu 行事曆的這一天新增課表；intervals.icu 再同步到 Garmin Connect 與手錶。"
            "同一天重複推送只會更新，不會重複。"
        )
        render_garmin_target_hint(ctx)
        rebuild = st.checkbox("刪除後重新建立", key="rebuild_test", help="已推送過、但手錶上沒有配速目標時勾選")
        if st.button("推送到 intervals.icu → Garmin", type="primary"):
            try:
                IntervalsClient(ctx.api_key, ctx.athlete_id).sync_events([ev], day, day, ev["external_id"], rebuild=rebuild)
            except IntervalsError as e:
                st.error(md_text(e))
            else:
                st.success(f"已推送 {day:%m/%d} 的「5K 全力測驗」。")
                st.markdown(
                    "接下來：\n"
                    "1. 到 [intervals.icu 行事曆](https://intervals.icu/calendar) 確認那天出現課表，點開看步驟是否正確\n"
                    "2. 第一次使用時，到 intervals.icu 的 **Settings → Garmin**，確認已開啟**上傳計畫課表到 Garmin**（名稱可能略有不同）\n"
                    "3. 手錶同步後：開始跑步 → **訓練／課表** → 選「5K 全力測驗」"
                )


def render_push_plan(ctx: Ctx, pl):
    st.markdown("**📲 推送整份計劃到 intervals.icu → Garmin 手錶**")
    if ctx.source != "intervals.icu":
        st.caption("需要使用 intervals.icu 資料來源。")
        return
    since = push_start(ctx)
    events = plan_mod.to_events(pl, since=since)
    if not events:
        st.caption("沒有可推送的課表。")
        return
    first, last = events[0]["start_date_local"][:10], events[-1]["start_date_local"][:10]
    st.write(
        f"會把 **{first} 到 {last}** 共 **{len(events)} 堂課**（不含比賽本身）推到 intervals.icu 行事曆，"
        "再由 intervals.icu 同步到 Garmin。每堂課都含熱身、主課表、緩和的配速範圍。"
    )
    st.caption(
        "重複推送會更新同一天的課，不會重複；之前由本工具推送、但已不在計劃中的課（例如改了跑步日）會一併移除。"
        "你自己在 intervals.icu 或 Garmin 加的課不受影響。VDOT 更新後重新推送，配速就會跟著更新。"
        + ("今天已經跑過，所以從明天開始推送，今天的課與紀錄不會被動到。" if since > ctx.today else "")
    )
    render_garmin_target_hint(ctx)
    rebuild = st.checkbox(
        "刪除後重新建立", key="rebuild_plan",
        help="intervals.icu 只在新建課表時傳到 Garmin；補設閾值配速後，或手錶上的課表沒更新時勾選",
    )
    if st.button("推送整份計劃", type="primary", key="push_plan"):
        try:
            n_up, n_del = IntervalsClient(ctx.api_key, ctx.athlete_id).sync_events(
                events, since, ctx.race_date, plan_mod.PLAN_EVENT_PREFIX, rebuild=rebuild
            )
        except IntervalsError as e:
            st.error(md_text(e))
        else:
            st.success(f"已推送 {n_up} 堂課" + (f"，移除 {n_del} 堂已不在計劃中的舊課" if n_del else "") + "。")
            st.caption("到 intervals.icu 左側「活動」查看；手錶與手機同步後，會收到近幾天排定的課表。")
