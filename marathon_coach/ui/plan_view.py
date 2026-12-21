"""「訓練計劃」分頁：今天的課、目標達成預測、執行狀況與自動調整、每週課表、匯出。"""

from __future__ import annotations

import html
from types import SimpleNamespace
from datetime import date, timedelta

import altair as alt
import pandas as pd
import streamlit as st

from marathon_coach import adapt, analysis, outlook, predict
from marathon_coach import plan as plan_mod
from marathon_coach.intervals import IntervalsClient, IntervalsError
from marathon_coach.vdot import format_duration, format_pace, training_paces

from . import charts, goal_view, prefs
from .context import OUTLOOK_ICONS, Ctx, vdot_history
from .data import md_text
from .plan_anchor import (
    anchored_plan, apply_schedule_edit, effective_schedule, on_schedule_widget_change, plan_base_schedule,
    render_plan_anchor, render_schedule_changes,
)
from .push import render_push_plan, render_push_test

def render_profile(ctx: Ctx, prof: dict):
    names = analysis.WEEKDAY_NAMES
    with st.expander("你的訓練習慣（計劃依此安排）", expanded=not st.session_state.get("plan_anchor")):
        p1, p2, p3, p4 = st.columns(4)
        p1.metric(
            "跑量趨勢", f"{prof['trend_km_per_week']:+.1f} km/週",
            help=f"自 {prof['first_week']:%m/%d} 那週起，每週跑量的線性趨勢",
        )
        p2.metric("近 2 週平均", f"{prof['last2_km']:.1f} km", help=f"近 4 週平均 {prof['last4_km']:.1f} km，近 6 週最高 {prof['max6_km']:.1f} km")
        p3.metric("每週跑步", f"{prof['runs_per_week']} 次", help="近 4 週中位數")
        p4.metric("近 4 週最長跑", f"{prof['longest_4w_km']:.1f} km")
        st.caption(
            "常跑星期：" + "、".join(f"週{names[d]}" for d in prof["run_weekdays"])
            + f"；長跑日：週{names[prof['long_weekday']]}（平均距離最長的那天）"
        )
        weekly = prof["weekly"]
        weekly = weekly[weekly["week"] >= prof["first_week"]].reset_index(drop=True)
        weekly["週"] = weekly["week"].dt.strftime("%m/%d")
        weekly["i"] = range(len(weekly))
        weekly["趨勢"] = weekly["i"] * prof["trend_km_per_week"] + (
            weekly["distance_km"].mean() - prof["trend_km_per_week"] * weekly["i"].mean()
        )
        p = charts.palette()
        x = charts.band_x("週:O", "週（週一日期）", labelOverlap="greedy")
        bars = charts.bar(alt.Chart(weekly), color=p["series"][0]).encode(
            x=x, y=alt.Y("distance_km:Q", title="km"),
            tooltip=[alt.Tooltip("週:O", title="週一"), alt.Tooltip("distance_km:Q", title="跑量 km", format=".1f"),
                     alt.Tooltip("runs:Q", title="次數"), alt.Tooltip("趨勢:Q", title="趨勢 km", format=".1f")],
        )
        trend_line = alt.Chart(weekly).mark_line(color=p["ink2"], strokeWidth=2, strokeDash=[6, 4]).encode(x=x, y="趨勢:Q")
        charts.show(bars + trend_line, 200)
        st.caption("長條：每週跑量；虛線：線性趨勢")

        easy = training_paces(ctx.vdot)["E"]
        pace = prof["median_pace_s_per_km"]
        if pace == pace and pace < easy[0] - 15:
            st.info(
                f"你近 8 週跑步配速中位數 {format_pace(pace)}，比目前 VDOT {ctx.vdot:.1f} 的 E 配速"
                f"（{format_pace(easy[0])}–{format_pace(easy[1])}）快不少，代表 VDOT 可能被低估。"
                "可在進階設定把「預測採用的 VDOT」改成「兩者平均」或「心率推估」，計劃配速會更貼近你的實際能力。"
            )


KIND_COLORS = {
    "E": "#2e9e5b", "Strides": "#2e9e5b", "L": "#1f5fbf", "T": "#e07b00", "I": "#d6336c",
    "M": "#7048e8", "Test": "#c92a2a", "Sharpen": "#e07b00", "Race": "#b8860b",
}


KIND_LABELS = {"E": "E", "Strides": "E", "L": "長", "T": "T", "I": "I", "M": "M", "Test": "測", "Sharpen": "刺激", "Race": "賽"}


STATUS_BADGES = {adapt.DONE: "✅ 完成", adapt.PARTIAL: "🟡 部分", adapt.MISSED: "❌ 未跑"}


def workout_card(ctx: Ctx, x, show_desc: bool = True, status: tuple[str, float] | None = None,
                 feedback: list[str] | None = None) -> str:
    state = "today" if x.day == ctx.today else ("past" if x.day < ctx.today else "")
    badge = '<span class="mc-badge">今天</span>' if x.day == ctx.today else ""
    if status and status[0] in STATUS_BADGES:
        actual = f" {status[1]:.1f} km" if status[1] else ""
        badge += f'<span class="mc-done">{STATUS_BADGES[status[0]]}{actual}</span>'
        if status[0] != adapt.MISSED:
            state = state.replace("past", "")
    kind = f'<span class="mc-kind" style="background:{KIND_COLORS.get(x.kind, "#868e96")}">{KIND_LABELS.get(x.kind, x.kind)}</span>'
    # 換行會結束 Markdown 裡的 HTML 區塊，後面的文字就會被當成 Markdown 解析：一律壓成單行再跳脫
    def esc(text) -> str:
        return html.escape(" ".join(str(text).split()))

    desc = f'<div class="mc-desc">{esc(x.description)}</div>' if show_desc else ""
    fb = (
        '<div class="mc-fb">' + "<br>".join(esc(line) for line in feedback) + "</div>"
        if feedback else ""
    )
    return (
        f'<div class="mc-wo {state}"><div class="mc-top"><span>{x.day:%m/%d}（{plan_mod.WEEKDAYS[x.day.weekday()]}）</span>{badge}'
        f'<span class="mc-km">{x.distance_km:.1f} km</span></div>'
        f'<div class="mc-title">{kind}{esc(x.title)}</div>{desc}{fb}</div>'
    )


def render_today(ctx: Ctx, pl, reviews: dict | None = None, feedback: dict | None = None) -> None:
    """計劃分頁最上方：今天要跑什麼（含是否已完成）、下一堂是什麼（手機最常看的資訊）。"""
    all_workouts = [x for w in pl.weeks for x in w.workouts]
    todays = [x for x in all_workouts if x.day == ctx.today]
    upcoming = [x for x in all_workouts if x.day > ctx.today][:1]
    cur = pl.week_of(ctx.today)
    status = reviews[cur.index].status if (reviews and cur and cur.index in reviews) else {}
    st.markdown("**今天**")
    if todays:
        st.markdown(
            "".join(workout_card(ctx, x, status=status.get(x.day), feedback=(feedback or {}).get(x.day)) for x in todays),
            unsafe_allow_html=True,
        )
        if not any(status.get(x.day, ("",))[0] for x in todays):
            st.caption("跑完後資料同步到 intervals.icu，這裡最晚 1 小時內會標上完成狀態；想立刻更新請按左側「重新抓取資料」。")
    else:
        st.caption("今天休息 😴")
    if upcoming:
        st.markdown("**下一堂**")
        st.markdown(workout_card(ctx, upcoming[0]), unsafe_allow_html=True)


def resting_hr_delta(ctx: Ctx) -> float | None:
    """今天（或最近一天）的靜止心率比近 30 天中位數高多少。"""
    w = pd.DataFrame(ctx.wellness or [])
    if w.empty or "restingHR" not in w.columns:
        return None
    w = w.dropna(subset=["restingHR"])
    w = w[pd.to_datetime(w["id"]) <= pd.Timestamp(ctx.today)]
    if len(w) < 7 or pd.to_datetime(w["id"]).max() < pd.Timestamp(ctx.today - timedelta(days=1)):
        return None
    return float(w["restingHR"].iloc[-1] - w["restingHR"].tail(30).median())


FEEDBACK_CACHE_ENTRIES = 3000  # 每筆是一堂已跑的課的幾行文字


@st.cache_data(ttl=24 * 3600, max_entries=FEEDBACK_CACHE_ENTRIES, show_spinner=False)
def _run_feedback(api_key: str, athlete_id: str, run_id: str, kind: str, km: float, moving_s: float, avg_hr: float | None,
                  elapsed_s: float | None, vdot: float, hr_max: float | None) -> list[str]:
    """一堂已跑的課的回饋文字。逐秒資料要從磁碟讀出來再逐點計算，所以把結果快取起來：

    同一筆跑步、同一種課、同樣的 VDOT 與最大心率，結果不會變，不必每次互動都重算。
    下載失敗會丟出 IntervalsError（不會被快取），由呼叫端記下來、這次連線不再重試。
    """
    streams = IntervalsClient(api_key, athlete_id).streams(run_id) if api_key and athlete_id else {}
    run = {"distance_km": km, "moving_time_s": moving_s, "avg_hr": avg_hr}
    pauses = analysis.pause_summary(streams, elapsed_s, moving_s)
    return adapt.workout_feedback(SimpleNamespace(kind=kind), run, streams, training_paces(vdot), hr_max, pauses)


def _num(value) -> float | None:
    return None if value is None or pd.isna(value) else float(value)


def compute_feedback(ctx: Ctx, pl) -> dict:
    """已跑的課 → 回饋文字（配速、心率、暫停）。"""
    online = ctx.source == "intervals.icu"
    failed_ids = st.session_state.setdefault("_failed_streams", set())  # 下載失敗的活動本次連線不再重試
    out = {}
    for w in pl.weeks:
        if w.start > ctx.today:
            break
        for day, run in adapt.matched_runs(w, ctx.runs, ctx.today).items():
            workout = next(x for x in w.workouts if x.day == day)
            use_streams = online and run["id"] not in failed_ids
            args = (workout.kind, float(run["distance_km"]), _num(run.get("moving_time_s")) or 0.0, _num(run.get("avg_hr")),
                    _num(run.get("elapsed_s")), ctx.vdot, ctx.hr_max)
            try:
                out[day] = _run_feedback(ctx.api_key if use_streams else "", ctx.athlete_id if use_streams else "", str(run["id"]), *args)
            except IntervalsError:
                failed_ids.add(run["id"])
                out[day] = _run_feedback("", "", str(run["id"]), *args)  # 沒有逐秒資料時，仍給配速與心率的回饋
    return out


def plan_outlook(ctx: Ctx, pl, reviews: dict[int, adapt.WeekReview], goal_s: float, anchor: dict | None):
    """目標達成預測：VDOT 趨勢＋計劃執行率＋賽前預計訓練量。比賽當天或已過回傳 None。"""
    weeks_left = (ctx.race_date - ctx.today).days / 7
    if weeks_left <= 0:
        return None
    since = ctx.oldest + timedelta(days=7)
    done_weeks = [w for w in pl.weeks if w.index in reviews and reviews[w.index].complete and w.start >= since]
    adh = outlook.adherence([(reviews[w.index].planned_km, reviews[w.index].actual_km) for w in done_weeks]) if anchor else None
    future = [(w.km, w.long_km) for w in pl.weeks if not (w.index in reviews and reviews[w.index].complete) and w.phase != "比賽週"]
    race_km, race_long = outlook.race_day_training(
        [(reviews[w.index].actual_km, reviews[w.index].actual_long) for w in done_weeks] if anchor else [],
        future, adh, ctx.stats["weekly_km"], ctx.stats["longest_km"],
    )
    start = max(anchor["start"], since) if anchor else ctx.today - timedelta(weeks=12)
    return outlook.forecast(
        ctx.race, goal_s, ctx.vdot, weeks_left,
        weekly_km=ctx.stats["weekly_km"], mean_pace_s_per_km=ctx.stats["mean_pace_s_per_km"], longest_km=ctx.stats["longest_km"],
        history=vdot_history(ctx, min(start, ctx.today - timedelta(weeks=6))),
        start_vdot=(anchor or {}).get("vdot"), plan_weeks=(ctx.race_date - pl.weeks[0].start).days / 7 if anchor else None,
        adh=adh, race_weekly_km=race_km, race_longest_km=race_long,
    )


def outlook_chart(ctx: Ctx, ol, since: date):
    """VDOT 實際走勢 → 比賽日預估（含可能範圍）與目標所需 VDOT。"""
    hist = pd.DataFrame(vdot_history(ctx, since), columns=["日期", "VDOT"])
    hist["日期"] = pd.to_datetime(hist["日期"])
    proj = pd.DataFrame({
        "日期": pd.to_datetime([ctx.today, ctx.race_date]),
        "VDOT": [ol.current_vdot, ol.projected_vdot],
        "低": [ol.current_vdot, ol.projected_vdot - ol.sd],
        "高": [ol.current_vdot, ol.projected_vdot + ol.sd],
    })
    goal = pd.DataFrame({"日期": pd.to_datetime([hist["日期"].min() if len(hist) else ctx.today, ctx.race_date]), "VDOT": [ol.required_vdot] * 2})
    lo = min(hist["VDOT"].min() if len(hist) else ol.current_vdot, ol.projected_vdot - ol.sd, ol.required_vdot) - 0.5
    hi = max(hist["VDOT"].max() if len(hist) else ol.current_vdot, ol.projected_vdot + ol.sd, ol.required_vdot) + 0.5
    p = charts.palette()
    blue = p["series"][0]
    x = alt.X("日期:T", title=None, axis=alt.Axis(format="%m/%d", labelOverlap="greedy"))
    scale = alt.Scale(domain=[lo, hi], nice=False)
    y = alt.Y("VDOT:Q", scale=scale, title="VDOT")
    band = alt.Chart(proj).mark_area(opacity=0.12, color=blue).encode(
        x=x, y=alt.Y("低:Q", scale=scale), y2="高:Q",
        tooltip=[alt.Tooltip("日期:T", format="%Y/%m/%d"), alt.Tooltip("低:Q", title="可能範圍（低）", format=".1f"),
                 alt.Tooltip("高:Q", title="可能範圍（高）", format=".1f")],
    )
    target = alt.Chart(goal).mark_line(color=p["ink2"], strokeWidth=1.5).encode(x=x, y=y)
    target_label = alt.Chart(goal.tail(1)).mark_text(align="right", baseline="bottom", dy=-4, color=p["ink2"], fontSize=11).encode(
        x=x, y=y, text=alt.value(f"目標需要 {ol.required_vdot:.1f}"),
    )
    actual = charts.line(alt.Chart(hist), points=True, color=blue).encode(
        x=x, y=y, tooltip=[alt.Tooltip("日期:T", format="%Y/%m/%d"), alt.Tooltip("VDOT:Q", format=".1f")],
    )
    ahead = alt.Chart(proj).mark_line(strokeDash=[6, 4], strokeWidth=2, color=blue).encode(x=x, y=y)
    end = proj.tail(1).assign(標籤=f"比賽日 {ol.projected_vdot:.1f}")
    end_dot = alt.Chart(end).mark_point(filled=True, size=charts.POINT_SIZE, color=blue, stroke=p["surface"], strokeWidth=2, opacity=1).encode(
        x=x, y=y, tooltip=[alt.Tooltip("日期:T", title="比賽日", format="%Y/%m/%d"), alt.Tooltip("VDOT:Q", title="預估 VDOT", format=".1f")],
    )
    end_label = alt.Chart(end).mark_text(align="right", baseline="top", dy=8, color=p["ink"], fontSize=11).encode(x=x, y=y, text="標籤:N")
    return alt.layer(band, target, target_label, actual, ahead, end_dot, end_label)


def render_outlook(ctx: Ctx, ol, pl) -> None:
    """計劃分頁上方：依最新資料，比賽日預估成績與達標機率。"""
    if ol is None:
        return
    with st.container(border=True):
        st.markdown(
            f"**🎯 目標達成預測**　目標 {format_duration(ol.goal_s)}：{OUTLOOK_ICONS[ol.level]} **{ol.verdict}**"
            f"（達標機率{ol.probability_text}）"
        )
        c1, c2, c3 = st.columns(3)
        c1.metric(
            "比賽日預估", format_duration(ol.t_proj),
            delta=f"{'快' if ol.t_proj <= ol.goal_s else '慢'}於目標 {format_duration(abs(ol.t_proj - ol.goal_s))}",
            delta_color="normal" if ol.t_proj <= ol.goal_s else "inverse",
            help=f"可能範圍 {format_duration(ol.t_fast)} – {format_duration(ol.t_slow)}（約七成機率落在這個範圍）",
        )
        c2.metric(
            "比賽日 VDOT", f"{ol.projected_vdot:.1f}",
            delta=f"{ol.projected_vdot - ol.required_vdot:+.1f}（目標需要 {ol.required_vdot:.1f}）",
            help=f"目前 {ol.current_vdot:.1f}；以每週 {ol.rate:+.2f} VDOT 推估，還有 {ol.weeks_left:.0f} 週",
        )
        if ol.track:
            c3.metric("目前進度", ol.track, delta=f"{ol.track_gap:+.1f} VDOT",
                      help="與「從起始 VDOT 等速進步到目標」此刻應有的 VDOT 相比")
        elif ol.adherence is not None:
            c3.metric("計劃執行率", f"{ol.adherence:.0%}")
        else:
            c3.metric("距離比賽", f"{ol.weeks_left:.0f} 週")
        if ol.suggestion:
            st.info(ol.suggestion)
        with st.expander("為什麼這樣判斷？可以做什麼？"):
            for ok, text in ol.factors:
                st.markdown(f"{'✅' if ok else '⚠️'} {text}")
            if ol.actions:
                st.markdown("**可以做什麼**")
                for a in ol.actions:
                    st.markdown(f"- {a}")
            charts.show(outlook_chart(ctx, ol, min(pl.weeks[0].start, ctx.today - timedelta(weeks=6))), 240)
            st.caption("實線：過去的 VDOT；虛線與淺藍範圍：推估到比賽日（約七成機率落在範圍內）；灰線：達成目標需要的 VDOT。")
            st.caption(
                "藍線：實際 VDOT；虛線與色帶：依趨勢推估到比賽日與可能範圍；紅線：達成目標需要的 VDOT（含耐力修正）。"
                "每次有新的跑步資料都會重新估計；這是依經驗法則的估計，不是保證。"
            )


CHANGE_ICONS = {"rebase": "⏬", "return": "⏬", "hold": "⏸", "long": "⏸", "up": "⏫", "ease": "🧘"}


def render_changes(ctx: Ctx, pl, changes: list[adapt.Change]) -> None:
    """自動調整紀錄：這週與下週的放在外面，較早的收起來。"""
    cur = w.index if (w := pl.week_of(ctx.today)) else 0
    recent = [c for c in changes if c.week_index >= cur]
    older = [c for c in changes if c.week_index < cur]
    if not changes:
        st.caption("✓ 目前照原計劃進行，沒有需要調整的地方。每週會依上一週實際跑的量自動檢查。")
    for c in recent:
        (st.warning if c.kind in ("rebase", "return", "ease") else st.info)(f"{CHANGE_ICONS.get(c.kind, '🔄')} **{c.title}**　{c.detail}")
    if recent and ctx.source == "intervals.icu":
        st.caption("課表已自動更新；要讓手錶同步，請到最下方勾選「刪除後重新建立」再推送。")
    if older:
        with st.expander(f"較早的自動調整（{len(older)} 筆）"):
            for c in reversed(older):
                st.markdown(f"{CHANGE_ICONS.get(c.kind, '🔄')} **第 {c.week_index} 週 · {c.title}**　{c.detail}")


def render_review(ctx: Ctx, pl, reviews: dict[int, adapt.WeekReview], changes: list[adapt.Change] | None = None) -> None:
    """執行狀況：自動調整模式（changes 不是 None）列出調整紀錄；否則只提建議，按「套用」才會調整之後的課表。"""
    anchor = st.session_state.get("plan_anchor")
    auto = changes is not None
    with st.container(border=True):
        st.markdown("**🔄 執行狀況與自動調整**" if auto else "**📋 執行狀況與建議**")
        cur = pl.week_of(ctx.today)
        for w in [x for x in pl.weeks if cur and x.index in (cur.index - 1, cur.index) and x.index in reviews]:
            r = reviews[w.index]
            label = "本週（到今天）" if w is cur else "上週"
            st.caption(f"{label}：實際 {r.actual_km:.1f} / 計劃 {r.planned_km:.1f} km（{r.ratio:.0%}）．最長 {r.actual_long:.1f} km")
        if not anchor:
            st.caption("固定計劃後，才會依執行狀況調整課表。")
            return
        sugs = adapt.suggest(pl, ctx.runs, ctx.today, tsb=ctx.tsb, resting_hr_delta=resting_hr_delta(ctx))
        adjust = dict(anchor.get("adjust") or {})
        if auto:
            render_changes(ctx, pl, changes)
            sugs = [sg for sg in sugs if not sg.override and sg.title not in ("疲勞偏高", "靜止心率偏高")] if changes else [
                sg for sg in sugs if not sg.override
            ]
        for i, sg in enumerate(sugs):
            box = {"warning": st.warning, "success": st.success}.get(sg.level, st.info)
            box(f"**{sg.title}**　{sg.detail}")
            if sg.override and sg.week_index:
                applied = adjust.get(str(sg.week_index), {})
                if all(applied.get(k) == v for k, v in sg.override.items()):
                    st.caption(f"✓ 已套用到第 {sg.week_index} 週")
                elif st.button("套用這個調整", key=f"apply_{i}_{sg.week_index}"):
                    adjust[str(sg.week_index)] = {**applied, **sg.override}
                    st.session_state["plan_anchor"] = {**anchor, "adjust": adjust}
                    st.rerun()
        if not sugs and not auto:
            st.caption("目前沒有需要調整的地方。")
        if adjust:
            items = "、".join(
                f"第 {k} 週" + "".join(f"{'跑量' if kk == 'km' else '長跑'} {vv:.1f} km " for kk, vv in v.items())
                for k, v in sorted(adjust.items(), key=lambda kv: int(kv[0]))
            )
            c1, c2 = st.columns([4, 1])
            c1.caption(f"已套用的調整：{items}。套用後記得到最下方勾選「刪除後重新建立」再推送，手錶才會更新。")
            if c2.button("全部撤銷", key="undo_adjust"):
                st.session_state["plan_anchor"] = {**anchor, "adjust": {}}
                st.rerun()


def freeze_ended_weeks(ctx: Ctx, anchor: dict, pl) -> None:
    """把剛結束的週的計劃存下來。之後再改設定（跑量上限、目標、跑步天數…），這些週的計劃量與完成狀態都不會變。"""
    new = plan_mod.newly_ended_weeks(pl, ctx.today)
    if new:
        prefs.add_frozen_weeks(anchor, new, ctx.today)
        ctx.persist()


def plan_builder(ctx: Ctx, goal_s: float, anchor: dict | None, *, start: date | None, start_km: float, start_long: float,
                 test_day: date | None, days: list[int], long_day: int, as_of: date):
    """回傳 build(overrides)：以同一組設定產生計劃（自動調整會帶著不同的 overrides 反覆呼叫）。

    start 為 None 代表計劃未固定（從本週一起算，不套用調整）。as_of：以哪一天的角度產生（比賽結束後回顧時是比賽日）。
    """
    max_km = float(st.session_state.get("max_km") or 0) or None
    auto_tests = bool(st.session_state.get("auto_tests", True))
    schedules = [(c["from"], c["run_days"], c["long_day"]) for c in (anchor or {}).get("schedules") or []] if start else None
    frozen = prefs.frozen_weeks(anchor, ctx.today) if start else None  # 已結束的週：沿用當時的計劃，不隨之後的設定改變

    def build(overrides: dict[int, dict[str, float]] | None):
        return plan_mod.generate_plan(
            ctx.race, ctx.race_date, goal_s, ctx.vdot, start_km, start_long,
            long_weekday=long_day, run_weekdays=days, start=start, max_weekly_km=max_km, today=as_of,
            test_day=test_day, auto_tests=auto_tests, overrides=overrides if start else None, schedule_changes=schedules,
            frozen=frozen, moves=prefs.plan_moves(), **ctx.focus_kwargs(),
        )

    return build


def render_weeks(ctx: Ctx, pl, reviews: dict[int, adapt.WeekReview], feedback: dict, expanded_index: int | None = None) -> None:
    """每週一個可展開的區塊：當週的課、完成狀態、回饋與實際跑量。"""
    for w in pl.weeks:
        title = f"第 {w.index} 週 · {w.start:%m/%d}–{w.start + timedelta(days=6):%m/%d} · {w.phase}{'·減量' if w.cutback else ''} · {w.km:.0f} km"
        with st.expander(title, expanded=w.index == expanded_index):
            status = reviews[w.index].status if w.index in reviews else {}
            st.markdown(
                "".join(workout_card(ctx, x, status=status.get(x.day), feedback=feedback.get(x.day)) for x in w.workouts),
                unsafe_allow_html=True,
            )
            if w.index in reviews:
                r = reviews[w.index]
                st.caption(f"實際 {r.actual_km:.1f} / 計劃 {r.planned_km:.1f} km（{r.ratio:.0%}）")
            elif w.start <= ctx.today:
                st.caption(
                    f"這週早於目前抓取的資料範圍（{ctx.oldest:%Y/%m/%d} 起），沒有比對實際跑步；"
                    "要看到完成狀態，請把左側「抓取近幾週資料」調大。" if ctx.source == "intervals.icu" else
                    "這週早於模擬資料的範圍，沒有比對實際跑步。"
                )
            for note in w.notes:
                st.caption(md_text(note))  # 已結束的週的備註來自存檔，跳脫後再顯示


def _wo_label(x) -> str:
    return f"{x.day:%m/%d}（{plan_mod.WEEKDAYS[x.day.weekday()]}）{x.title} {x.distance_km:.1f} km"


def render_moves(ctx: Ctx, pl) -> None:
    """手動挪課：把本週或下週某天的課改到同一週的另一天；推送時手錶會收到新日期的課。"""
    cur = pl.week_of(ctx.today)
    weeks = [w for w in pl.weeks if cur and w.index in (cur.index, cur.index + 1) and not w.frozen]
    moves = prefs.plan_moves()
    with st.expander("🔀 挪課：把某天的課改到同一週的另一天", expanded=False):
        candidates = [x for w in weeks for x in w.workouts if x.kind != "Race"]
        if not candidates:
            st.caption("本週與下週沒有可以挪的課。")
        else:
            c1, c2 = st.columns(2)
            by_date = {x.day: x for x in candidates}  # 選項用日期（每次重跑都一樣），不用每次重新產生的課表物件
            pick = by_date[c1.selectbox("要挪的課", list(by_date), format_func=lambda d: _wo_label(by_date[d]))]
            week = pl.week_of(pick.day)
            by_day = {x.day: x for x in week.workouts}
            targets = [week.start + timedelta(days=i) for i in range(7) if week.start + timedelta(days=i) != pick.day]
            targets = [d for d in targets if not (d in by_day and by_day[d].kind == "Race")]

            def target_label(d: date) -> str:
                other = by_day.get(d)
                head = f"{d:%m/%d}（{plan_mod.WEEKDAYS[d.weekday()]}）"
                return f"{head}　和「{other.title}」互換" if other else f"{head}　原本休息"

            to = c2.selectbox("挪到", targets, format_func=target_label)
            for warn in plan_mod.move_warnings(week, pick.day, to):
                st.warning(warn)
            if st.button("挪過去", key="move_apply"):
                prefs.set_plan_moves(moves + [(pick.day, to)], ctx.today)
                ctx.persist()
                st.rerun()
        moved = [x for w in pl.weeks for x in w.workouts if x.moved_from and x.day >= (cur.start if cur else ctx.today)]
        if moved:
            st.markdown("**目前挪過的課**")
            for x in moved:
                st.caption(f"{x.moved_from:%m/%d}（{plan_mod.WEEKDAYS[x.moved_from.weekday()]}）→ {_wo_label(x)}")
        if moves:
            if st.button("全部改回原本的日期", key="move_undo_all"):
                prefs.set_plan_moves([], ctx.today)
                ctx.persist()
                st.rerun()
        st.caption(
            "只會挪這一次（同一週內），之後的週照原本的跑步日。週跑量不變，完成狀態照新的日期比對。"
            + ("挪好後到最下方按「推送整份計劃」：原本那天的課會從 intervals.icu 移除，新日期的課會重新建立並同步到手錶。"
               if ctx.source == "intervals.icu" else "")
        )
        st.caption("想長期改跑步日，請用上方「計劃設定」；不要直接在 intervals.icu 拖課表，下次推送會被改回來。")


def render_plan_review(ctx: Ctx, anchor: dict) -> None:
    """比賽（或計劃）結束後的回顧：比賽當天的紀錄、整份計劃的執行率、每週計劃與實際跑量、每堂課的完成狀態。"""
    try:
        goal_s = ctx.plan_goal_s()
    except ValueError:
        st.error("請先在左側輸入正確的目標時間，才能顯示計劃回顧。")
        return
    days, long_day = plan_base_schedule(anchor)
    build = plan_builder(ctx, goal_s, anchor, start=anchor["start"], start_km=anchor["km"], start_long=anchor["long_km"],
                         test_day=anchor.get("test_day"), days=days, long_day=long_day, as_of=ctx.race_date)
    manual = {int(k): v for k, v in (anchor.get("adjust") or {}).items()}
    try:
        if st.session_state.get("auto_adapt", True):  # 和訓練期間看到的是同一份（含每週的自動調整）
            pl, _ = adapt.auto_adjust(build, ctx.runs, ctx.today, data_since=ctx.oldest + timedelta(days=7), manual=manual)
        else:
            pl = build(manual)
    except ValueError as e:
        st.error(md_text(e))
        return
    freeze_ended_weeks(ctx, anchor, pl)
    reviews = adapt.review_weeks(pl, ctx.runs, ctx.today, data_since=ctx.oldest)
    feedback = compute_feedback(ctx, pl)

    st.markdown("**📖 計劃回顧**")
    # 比賽當天：對到比賽那堂課、距離也夠的那筆跑步（手錶紀錄，不是大會成績）
    race_week = pl.weeks[-1]
    race_km = predict.RACES[ctx.race] / 1000
    race_run = adapt.matched_runs(race_week, ctx.runs, ctx.today).get(ctx.race_date) if ctx.racing and race_week.index in reviews else None
    if race_run is not None and float(race_run["distance_km"]) < race_km * 0.95:
        race_run = None
    trained = [reviews[w.index] for w in pl.weeks if w.index in reviews and w.phase != "比賽週"]
    planned, actual = sum(r.planned_km for r in trained), sum(r.actual_km for r in trained)
    statuses = [
        r.status.get(x.day, (adapt.UPCOMING,))[0] for r in trained for x in r.week.workouts
    ]
    done = sum(st_ in (adapt.DONE, adapt.PARTIAL) for st_ in statuses)

    m1, m2, m3, m4 = st.columns(4)
    if not ctx.racing:
        m1.metric("計劃結束日", f"{ctx.race_date:%m/%d}", help=f"訓練目標：{ctx.goal_type}")
    elif race_run is not None:
        elapsed = race_run.get("elapsed_s")
        finish = float(elapsed if elapsed is not None and not pd.isna(elapsed) else race_run["moving_time_s"])
        m1.metric(
            "比賽當天", format_duration(finish),
            delta=f"{'快' if finish <= goal_s else '慢'}於目標 {format_duration(abs(finish - goal_s))}",
            delta_color="normal" if finish <= goal_s else "inverse",
            help=f"{ctx.race_date:%m/%d} 的跑步紀錄 {float(race_run['distance_km']):.1f} km（手錶的總時間，不是大會成績）；目標 {format_duration(goal_s)}",
        )
    else:
        m1.metric("比賽當天", "—", help=f"{ctx.race_date:%m/%d} 沒有找到距離足夠的跑步紀錄")
    m2.metric("計劃執行率", f"{actual / planned:.0%}" if planned else "—",
              help=f"實際 {actual:.0f} / 計劃 {planned:.0f} km（不含比賽週）")
    m3.metric("完成的課", f"{done} / {len(statuses)}" if statuses else "—", help="含只跑了一部分的課；不含比賽週")
    m4.metric("計劃週數", f"{len(pl.weeks)} 週", help=f"{pl.weeks[0].start:%Y/%m/%d} 開始")
    missing = sum(1 for w in pl.weeks if w.index not in reviews)
    if missing:
        st.caption(
            f"有 {missing} 週早於目前抓取的資料範圍（{ctx.oldest:%Y/%m/%d} 起），沒有列入上面的統計；"
            "把左側「抓取近幾週資料」調大就能看到完整的回顧。"
        )

    df = pd.DataFrame([
        {"週": w.index, "開始": w.start.strftime("%m/%d"), "階段": w.phase, "計劃": round(w.km, 1),
         "實際": round(reviews[w.index].actual_km, 1) if w.index in reviews else None}
        for w in pl.weeks
    ])
    p = charts.palette()
    x = charts.band_x("週:O", "週")
    bars = charts.bar(alt.Chart(df), opacity=0.55).encode(
        x=x, y=alt.Y("計劃:Q", title="km"), color=charts.phase_color(),
        tooltip=["週", "開始", "階段", alt.Tooltip("計劃:Q", title="計劃 km"), alt.Tooltip("實際:Q", title="實際 km")],
    )
    line = charts.line(alt.Chart(df.dropna(subset=["實際"]).assign(圖例="實際跑量")), points=True).encode(
        x=x, y="實際:Q", color=charts.legend_line("實際跑量", p["series"][1]),
        tooltip=["週", "開始", alt.Tooltip("計劃:Q", title="計劃 km"), alt.Tooltip("實際:Q", title="實際 km")],
    )
    charts.show(alt.layer(bars, line).resolve_scale(color="independent"), 260)
    st.caption("長條：計劃的週跑量，顏色由淺到深是訓練階段（比賽週不含比賽本身）；橘線：實際跑的量。課表上的配速依目前的 VDOT 顯示，可能和訓練當時不同。")
    render_weeks(ctx, pl, reviews, feedback)


def render_plan_after_race(ctx: Ctx) -> None:
    """比賽日期（或計劃結束日）已過：不再排新的課；固定過的計劃顯示回顧，並請使用者設定下一場。"""
    st.subheader(ctx.plan_title)
    st.info(
        f"{ctx.race}比賽（{ctx.race_date:%Y/%m/%d}）已經結束，這份計劃到此為止。在左側填入下一場比賽的日期後，這裡會產生新的計劃。"
        if ctx.racing else
        f"這一期計劃（到 {ctx.race_date:%Y/%m/%d}）已經結束。在左側填入新的計劃結束日後，這裡會產生下一期的計劃。"
    )
    anchor = anchored_plan(ctx)
    if not anchor:
        return
    render_plan_review(ctx, anchor)
    st.caption(
        f"這份計劃還固定著（從 {anchor['start']:%Y/%m/%d} 那週開始）。設定新的日期後，如果不取消固定，"
        "新計劃會從這個舊的起點一路排到新的日期；通常應該先結束這份計劃、重新開始。結束後就看不到上面的回顧了。"
    )
    if st.button("結束這份計劃（取消固定）", type="primary"):
        st.session_state["plan_anchor"] = st.session_state["plan_frozen"] = None
        ctx.persist()
        st.rerun()


def render_plan(ctx: Ctx):
    if ctx.race_over:
        render_plan_after_race(ctx)
        return
    st.subheader(ctx.plan_title)
    today_box = st.container()
    try:
        goal_s = ctx.plan_goal_s()
    except ValueError as e:
        st.error("請先在左側輸入正確的目標完賽時間。" if ctx.racing else f"請先在左側輸入正確的目標時間（例如 25:00）。{md_text(e)}")
        return

    prof = analysis.training_profile(ctx.runs, ctx.today)
    if prof["has_data"]:
        render_profile(ctx, prof)
        default_days, default_long = prof["run_weekdays"], prof["long_weekday"]
        current_km, current_long = prof["start_km"], prof["longest_4w_km"]
        start_help = "依近期跑量趨勢：最近 2 週與近 4 週平均取較高者（不超過近 6 週最高週）"
    else:
        default_days, default_long = [1, 3, 6], 6
        current_km = float(analysis.weekly_summary(ctx.runs, ctx.today, 4)["distance_km"].mean())
        current_long = analysis.training_stats(ctx.runs, ctx.today, 8)["longest_km"]
        start_help = "近 4 週平均"

    names = analysis.WEEKDAY_NAMES
    with st.expander("⚙️ 計劃設定：跑步日、長跑日、跑量上限", expanded=not st.session_state.get("plan_anchor")):
        o1, o2, o3 = st.columns([3, 1.3, 1.5])
        # 沒有存過才用偵測到的習慣當預設
        st.session_state.setdefault("run_days", default_days)
        st.session_state.setdefault("long_day", default_long)
        anchor = anchored_plan(ctx)
        if anchor is not None:
            if not anchor.get("base"):  # 舊的固定計劃：目前的設定就是計劃開始時的排法
                rd0, ld0 = plan_base_schedule(anchor)
                anchor = st.session_state["plan_anchor"] = {**anchor, "base": {"run_days": rd0, "long_day": ld0}}
            if not st.session_state.get("_sched_pending"):
                # 固定計劃後，上方顯示本週實際套用的排法（含「從某週起變更」）
                st.session_state["run_days"], st.session_state["long_day"] = effective_schedule(
                    anchor, plan_mod.plan_start(ctx.today)
                )
        run_days = o1.multiselect(
            "每週跑步日" if anchor is None else "每週跑步日（本週起）", list(range(7)),
            format_func=lambda d: f"週{names[d]}", key="run_days", on_change=on_schedule_widget_change, args=(ctx,),
        )
        long_day = o2.selectbox(
            "長跑日", list(range(7)), format_func=lambda d: f"週{names[d]}", key="long_day",
            help="不在跑步日中時會自動加入", on_change=on_schedule_widget_change, args=(ctx,),
        )
        o3.number_input("每週跑量上限 km（0 = 自動）", 0, 200, step=5, key="max_km")
        st.checkbox(
            "自動安排 5K 測驗", key="auto_tests",
            help="排在減量週的品質課那天；與其他測驗相隔至少 4 週，比賽前 2 週內不排。測完 VDOT 會自動更新",
        )
        st.checkbox(
            "依執行狀況自動調整課表", key="auto_adapt",
            help="固定計劃後，每週依上一週實際跑的量與長跑自動調整之後的課表（少跑不補、先不加量；連續不足就以實際量重新起算；"
            "跑得比計劃多就跟上），疲勞偏高時把近兩天的品質課改成輕鬆跑。關閉後只提出建議，由你決定是否套用",
        )
        ctx.persist()
        if st.button("改回我的跑步習慣", help=f"偵測到的習慣：{'、'.join('週' + names[d] for d in default_days)}，長跑週{names[default_long]}"):
            st.session_state["_prefs"]["run_days"], st.session_state["_prefs"]["long_day"] = default_days, default_long
            del st.session_state["run_days"], st.session_state["long_day"]
            st.session_state.pop("_sched_pending", None)
            apply_schedule_edit(ctx, default_days, default_long)
            st.rerun()
        if anchored_plan(ctx):
            st.divider()
            render_schedule_changes(ctx, anchored_plan(ctx), run_days, long_day)
    if not 3 <= len(set(run_days) | {long_day}) <= 6:
        st.error("請選擇 3–6 個跑步日。")
        return
    plan_start, start_km, start_long, test_day = render_plan_anchor(ctx, current_km, current_long)
    plan_days, plan_long = (plan_base_schedule(anchored_plan(ctx)) if plan_start and anchored_plan(ctx) else (run_days, long_day))
    anchor = st.session_state.get("plan_anchor") if plan_start else None
    manual = {int(k): v for k, v in ((anchor or {}).get("adjust") or {}).items()}

    build = plan_builder(ctx, goal_s, anchor, start=plan_start, start_km=start_km, start_long=start_long, test_day=test_day,
                         days=plan_days, long_day=plan_long, as_of=ctx.today)
    auto = bool(anchor) and bool(st.session_state.get("auto_adapt", True))
    changes: list[adapt.Change] = []
    try:
        if auto:
            # 抓取範圍以前的週沒有資料，不能當成「沒跑」
            pl, changes = adapt.auto_adjust(build, ctx.runs, ctx.today, data_since=ctx.oldest + timedelta(days=7), manual=manual)
            changes += adapt.ease_for_readiness(pl, ctx.today, tsb=ctx.tsb, resting_hr_delta=resting_hr_delta(ctx))
        else:
            pl = build(manual)
    except ValueError as e:
        st.error(md_text(e))
        return

    if anchor:
        freeze_ended_weeks(ctx, anchor, pl)
    reviews = adapt.review_weeks(pl, ctx.runs, ctx.today, data_since=ctx.oldest)  # 抓取範圍以前的週沒有資料，不標示完成狀態
    feedback = compute_feedback(ctx, pl)
    with today_box:
        render_today(ctx, pl, reviews, feedback)
        ol = plan_outlook(ctx, pl, reviews, goal_s, anchor) if ctx.racing else None
        render_outlook(ctx, ol, pl)
        if not ctx.racing:
            goal_view.render_progress(ctx, pl, reviews, anchor, goal_s)
        render_review(ctx, pl, reviews, changes if auto else None)

    train = [w for w in pl.weeks if w.phase not in ("減量期", "比賽週")]
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("計劃週數", f"{len(pl.weeks)} 週", help=f"{pl.weeks[0].start:%m/%d} 開始")
    m2.metric("起始週跑量", f"{start_km:.1f} km", help="計劃固定時的週跑量" if plan_start else start_help)
    m3.metric("巔峰週跑量" if ctx.racing else "最高週跑量", f"{max(w.km for w in train) if train else 0:.0f} km",
              help=f"建議 {pl.peak_km_recommended if ctx.racing else pl.peak_km_cap:.0f} km")
    m4.metric("最長跑", f"{max((w.long_km for w in train), default=0):.1f} km", help=f"建議 {pl.long_target_km:.0f} km")
    st.caption(
        f"配速依目前 VDOT {ctx.vdot:.1f} 安排（Daniels 原則：依現有能力訓練）。"
        "VDOT 進步後重新整理頁面，計劃會自動更新配速與跑量，建議每週看一次。"
    )
    for note in pl.notes:
        st.warning(note)

    with st.expander("計劃評估"):
        checks = []
        if ol is not None:
            checks.append(plan_mod.Check(
                ol.level == "success", f"目標達成預測：{ol.verdict}（達標機率{ol.probability_text}）",
                f"比賽日預估 {format_duration(ol.t_proj)}，目標 {format_duration(goal_s)}；詳見上方「目標達成預測」。",
            ))
        checks += plan_mod.evaluate_plan(pl, start_km)
        for c in checks:
            st.markdown(f"{'✅' if c.ok else '⚠️'} **{c.title}**　{c.detail}")

    st.markdown("**每週跑量與長跑**")
    df = pd.DataFrame(
        [{"週": w.index, "開始": w.start.strftime("%m/%d"), "階段": w.phase, "週跑量": round(w.km, 1), "長跑": round(w.long_km, 1)} for w in pl.weeks]
    )
    p = charts.palette()
    x = charts.band_x("週:O", "週")
    tip = ["週", "開始", "階段", alt.Tooltip("週跑量:Q", title="週跑量 km"), alt.Tooltip("長跑:Q", title="長跑 km")]
    bars = charts.bar(alt.Chart(df)).encode(x=x, y=alt.Y("週跑量:Q", title="km"), color=charts.phase_color(), tooltip=tip)
    line = charts.line(alt.Chart(df.assign(圖例="長跑")), points=True).encode(
        x=x, y="長跑:Q", color=charts.legend_line("長跑", p["series"][1]), tooltip=tip,
    )
    charts.show(alt.layer(bars, line).resolve_scale(color="independent"), 280)
    st.caption("長條：週跑量，顏色由淺到深是訓練階段；橘線：長跑距離")

    st.markdown("**每週課表**")
    if anchor and ctx.today >= pl.weeks[0].start + timedelta(days=7):
        st.caption("🔒 已經結束的週會保留當時的計劃；之後修改跑量上限、目標、跑步天數等設定，只會影響還沒結束的週。")
    render_moves(ctx, pl)
    render_weeks(ctx, pl, reviews, feedback, expanded_index=w.index if (w := pl.week_of(ctx.today)) else 1)

    d1, d2 = st.columns(2)
    d1.download_button(
        "📅 下載行事曆（.ics）", plan_mod.to_ics(pl, ctx.garmin_note), file_name=f"{ctx.plan_slug}-plan-{ctx.race_date:%Y%m%d}.ics", mime="text/calendar",
        help="可匯入 Google 日曆、Apple 行事曆",
    )
    d2.download_button(
        "📄 下載課表（CSV）",
        pd.DataFrame(plan_mod.to_rows(pl)).assign(**({"資料來源": ctx.garmin_note} if ctx.garmin_note else {})).to_csv(index=False).encode("utf-8-sig"),
        file_name=f"{ctx.plan_slug}-plan-{ctx.race_date:%Y%m%d}.csv", mime="text/csv",
    )
    render_push_test(ctx)
    render_push_plan(ctx, pl)
