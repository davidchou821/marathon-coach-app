"""「訓練計劃」分頁上方的目標進度（非比賽目標）：目前離目標多遠、照趨勢到結束日會在哪裡、可以做什麼。"""

from __future__ import annotations

from datetime import timedelta

import altair as alt
import pandas as pd
import streamlit as st

from marathon_coach import adapt, analysis, goals, outlook

from . import charts
from .context import OUTLOOK_ICONS, Ctx, vdot_history

TREND_WEEKS = 8  # 用近幾週的紀錄估計趨勢
CHART_WEEKS = 12


def _line_chart(points: list, label: str, target: float | None, target_label: str):
    df = pd.DataFrame(points, columns=["日期", label])
    df["日期"] = pd.to_datetime(df["日期"])
    lo = min([*df[label], target if target is not None else df[label].min()]) - 1
    hi = max([*df[label], target if target is not None else df[label].max()]) + 1
    line = charts.line(alt.Chart(df), points=len(df) <= 30, color=charts.palette()["series"][0]).encode(
        x=alt.X("日期:T", title=None, axis=alt.Axis(format="%m/%d")),
        y=alt.Y(f"{label}:Q", title=label, scale=alt.Scale(domain=[lo, hi])),
        tooltip=[alt.Tooltip("日期:T", format="%Y/%m/%d"), alt.Tooltip(f"{label}:Q", format=".1f")],
    )
    return alt.layer(line, charts.ref_rule(target, target_label)) if target is not None else line


def _weekly_chart(weekly: pd.DataFrame, field: str, title: str, target: float | None, target_label: str):
    df = weekly.assign(週=weekly["week"].dt.strftime("%m/%d"))
    bars = charts.bar(alt.Chart(df), color=charts.palette()["series"][0]).encode(
        x=charts.band_x("週:O", "週（週一日期）", labelOverlap="greedy"), y=alt.Y(f"{field}:Q", title=title),
        tooltip=[alt.Tooltip("週:O", title="週一"), alt.Tooltip(f"{field}:Q", title=title, format=".0f")],
    )
    return alt.layer(bars, charts.ref_rule(target, target_label)) if target else bars


def _recent_weeks(ctx: Ctx, weeks: int) -> pd.DataFrame:
    """最近 weeks 個已經結束的週（本週還沒跑完，不列入平均）。"""
    return analysis.weekly_summary(ctx.runs, ctx.today, weeks + 1).iloc[:-1]


def _adherence(ctx: Ctx, pl, reviews: dict[int, adapt.WeekReview], anchor: dict | None) -> float | None:
    if not anchor:
        return None
    since = ctx.oldest + timedelta(days=7)
    done = [reviews[w.index] for w in pl.weeks if w.index in reviews and reviews[w.index].complete and w.start >= since]
    return outlook.adherence([(r.planned_km, r.actual_km) for r in done])


def build_progress(ctx: Ctx, pl, reviews: dict[int, adapt.WeekReview], anchor: dict | None, goal_s: float):
    """回傳 (goals.Progress, 圖或 None, 圖的說明)。"""
    weeks_left = (ctx.race_date - ctx.today).days / 7
    since = ctx.today - timedelta(weeks=TREND_WEEKS)
    if ctx.goal_type == goals.FOCUS_VO2MAX:
        watch = [p for p in analysis.vo2max_series(ctx.wellness or [], ctx.today) if p[0] >= ctx.today - timedelta(weeks=CHART_WEEKS)]
        from_watch = bool(ctx.vo2max)
        current = ctx.vo2max["value"] if from_watch else ctx.vdot
        history = watch if from_watch else vdot_history(ctx, ctx.today - timedelta(weeks=CHART_WEEKS))
        target = ctx.vo2_target if ctx.vo2_target >= goals.VO2_TARGET_RANGE[0] else round(current + goals.VO2_DEFAULT_GAIN)
        prog = goals.vo2max_progress(current, target, [p for p in history if p[0] >= since], weeks_left, from_watch)
        label = "VO2max" if from_watch else "VDOT"
        chart = _line_chart(history, label, target, f"目標 {target:.0f}") if len(history) >= 2 else None
        return prog, chart, f"藍線：{'手錶的 VO2max' if from_watch else '以 VDOT 估計的 VO2max'}；虛線：目標。"
    if ctx.goal_type == goals.FOCUS_SPEED:
        history = vdot_history(ctx, ctx.today - timedelta(weeks=CHART_WEEKS))
        prog = goals.speed_progress(ctx.speed_dist, goal_s, ctx.vdot, [p for p in history if p[0] >= since], weeks_left)
        chart = _line_chart(history, "VDOT", prog.target, f"目標所需 {prog.target:.1f}") if len(history) >= 2 else None
        return prog, chart, "藍線：你的 VDOT；虛線：達成目標時間需要的 VDOT。"
    recent = _recent_weeks(ctx, 4)
    if ctx.goal_type == goals.FOCUS_BASE:
        prog = goals.base_progress(
            pl.peak_km_cap, float(recent["distance_km"].mean()), ctx.stats["longest_km"], pl.long_target_km,
            _adherence(ctx, pl, reviews, anchor), weeks_left,
        )
        chart = _weekly_chart(_recent_weeks(ctx, CHART_WEEKS), "distance_km", "km", pl.peak_km_cap, f"目標 {pl.peak_km_cap:.0f} km")
        return prog, chart, "長條：每週跑量（不含還沒跑完的本週）；虛線：目標週跑量。"
    hr = analysis.resting_hr_trend(ctx.wellness or [], ctx.today)
    prog = goals.health_progress(
        float(recent["time_s"].mean()) / 60, float(recent["runs"].mean()), hr[0] if hr else None, hr[1] if hr else None, ctx.tsb,
    )
    weekly = _recent_weeks(ctx, CHART_WEEKS)
    chart = _weekly_chart(weekly.assign(minutes=weekly["time_s"] / 60), "minutes", "分鐘", goals.HEALTH_MIN_PER_WEEK,
                          f"建議 {goals.HEALTH_MIN_PER_WEEK} 分鐘")
    return prog, chart, "長條：每週跑步時間（不含還沒跑完的本週）；虛線：WHO 建議的每週 150 分鐘。"


def _delta_color(m: goals.Metric) -> str:
    """st.metric 依 delta 的正負號決定箭頭與顏色；這裡要照「好／不好」上色，負號開頭時把顏色反過來。"""
    if m.delta is None or m.good is None:
        return "off"
    negative = m.delta.lstrip().startswith(("-", "−"))
    return "inverse" if negative == m.good else "normal"


def render_progress(ctx: Ctx, pl, reviews: dict[int, adapt.WeekReview], anchor: dict | None, goal_s: float) -> None:
    prog, chart, chart_note = build_progress(ctx, pl, reviews, anchor, goal_s)
    with st.container(border=True):
        st.markdown(
            f"**🎯 目標進度**　{ctx.goal_type}：{OUTLOOK_ICONS[prog.level]} **{prog.verdict}**"
            f"　·　計劃到 {ctx.race_date:%Y/%m/%d}（還有 {max(0, (ctx.race_date - ctx.today).days / 7):.0f} 週）"
        )
        for col, m in zip(st.columns(len(prog.metrics)), prog.metrics):
            col.metric(m.label, m.value, delta=m.delta, delta_color=_delta_color(m), help=m.help)
        with st.expander("為什麼這樣判斷？可以做什麼？"):
            for ok, text in prog.factors:
                st.markdown(f"{'✅' if ok else '⚠️'} {text}")
            if prog.actions:
                st.markdown("**可以做什麼**")
                for a in prog.actions:
                    st.markdown(f"- {a}")
            if chart is not None:
                charts.show(chart, 220)
                st.caption(chart_note)
            st.caption("每次有新的跑步資料都會重新估計；這是依經驗法則的估計，不是保證"
                       + ("，也不是醫療評估。" if ctx.goal_type == goals.FOCUS_HEALTH else "。"))
