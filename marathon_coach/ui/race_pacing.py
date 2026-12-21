"""「賽事配速」分頁：依訓練資料建議配速策略、依比賽日天氣調整完賽時間，產生檢查點、每公里分段與可下載的配速表。"""

from __future__ import annotations

from statistics import median

import altair as alt
import pandas as pd
import streamlit as st

from marathon_coach import analysis, pacing, predict
from marathon_coach.vdot import format_duration, format_pace

from . import charts, data
from .context import Ctx

TARGET_SOURCES = ["我的目標時間", "目前預測", "自訂"]
RECOMMENDED = "依我的資料建議"
STRATEGIES = {  # 名稱 → (負分段比例, 前幾公里放慢, 每公里放慢秒數)；建議與自訂另外處理
    RECOMMENDED: None,
    "平均配速": (0.0, 0.0, 0.0),
    "保守起跑": (0.0, 3.0, 10.0),
    "負分段": (0.01, 0.0, 0.0),
    "保守起跑＋負分段": (0.01, 3.0, 10.0),
    "自訂": None,
}


def _target(ctx: Ctx) -> float | None:
    """依使用者選的來源決定目標時間（未經天氣調整）；格式錯誤時顯示訊息並回傳 None。"""
    pred = ctx.predictions[ctx.race]
    source = st.radio(
        "目標完賽時間", TARGET_SOURCES, horizontal=True, key=f"pacing_source_{ctx.race}",
        help="「我的目標時間」是左側目標設定裡填的時間；「目前預測」是依目前 VDOT 與訓練量的預測。都是涼爽天氣下的成績，天氣影響在下方另外調整。",
    )
    if source == "目前預測":
        return pred.t_pred
    text = ctx.goal_text if source == "我的目標時間" else st.text_input(
        "自訂完賽時間（h:mm:ss）", value=format_duration(pred.t_pred), key=f"pacing_custom_{ctx.race}"
    )
    try:
        return predict.parse_goal_time(text, ctx.race)
    except ValueError as e:
        reason = str(e) if "之間" in str(e) else "完賽時間格式錯誤"
        st.error(f"{reason}。請輸入 h:mm:ss，例如 {'1:59:00' if ctx.race == '半馬' else '3:45:00'}。")
        return None


def _weather() -> pacing.Heat:
    """比賽日氣溫與濕度（存在設定裡，手機和電腦共用）。"""
    c1, c2, c3 = st.columns([1, 1, 2])
    temp = c1.number_input("比賽日氣溫 °C", -10, 40, step=1, key="race_temp",
                           help="起跑到完賽期間的平均氣溫；比賽前幾天看天氣預報再更新。")
    rh = c2.number_input("相對濕度 %", 10, 100, step=5, key="race_rh")
    heat = pacing.heat_adjustment(temp, rh)
    with c3:
        st.markdown(
            f"**{heat.label}**  \n露點 {heat.dew_point_c:.0f} °C，"
            + (f"完賽時間放慢約 **{heat.slowdown:.1%}**" if heat.slowdown > 0 else "完賽時間不需調整")
        )
    if heat.not_advised:
        st.error("這種天氣中暑風險很高，不建議追求成績：以完賽為目標、跟著體感跑，每個水站都補水。")
    return heat


def _signed(seconds: float) -> str:
    return f"{'+' if seconds >= 0 else '−'}{format_duration(abs(seconds))}"


def _course(ctx: Ctx, flat_s: float | None) -> pacing.Course | None:
    """賽道總爬升與總下降（存在設定裡）；換算成比平坦賽道多花的時間。"""
    c1, c2, c3 = st.columns([1, 1, 2])
    up = c1.number_input("賽道總爬升 m", 0, pacing.MAX_COURSE_M, step=10, key="race_ascent",
                         help="大會公布的高度圖或 GPX 上的總爬升；沒有的話可以看往年跑者在 Strava／Garmin 上的紀錄（取幾位的中間值）。")
    down = c2.number_input("賽道總下降 m", 0, pacing.MAX_COURSE_M, step=10, key="race_descent",
                           help="起終點在同一個高度時，下降與爬升差不多。")
    if flat_s is None:
        return None
    course = pacing.course_adjustment(flat_s, predict.RACES[ctx.race], up, down)
    with c3:
        if up == 0 and down == 0:
            st.markdown("**平坦賽道**  \n填入爬升與下降後，完賽時間會自動調整")
        else:
            st.markdown(
                f"**{course.label}**  \n比平坦賽道{'多' if course.extra_s >= 0 else '少'}約 **{format_duration(abs(course.extra_s))}**"
                "（上坡每公尺約多 0.25% 配速，下坡賺回一半）"
            )
    return course


def _decoupling(ctx: Ctx) -> tuple[float | None, int]:
    """近期長跑心率漂移的中位數與採用的次數。"""
    picked = analysis.decoupling_runs(ctx.runs, ctx.today)
    if picked.empty:
        return None, 0
    intervals = ctx.source == "intervals.icu"
    values = data.long_run_decoupling(
        ctx.source, ctx.api_key if intervals else "", ctx.athlete_id if intervals else "", ctx.today, tuple(picked["id"]),
        data.refresh_token(ctx.api_key, ctx.athlete_id) if intervals else 0,
    )
    return (float(median(values.values())), len(values)) if values else (None, 0)


def _recommendation(ctx: Ctx, target_s: float, heat: pacing.Heat, course: pacing.Course) -> pacing.Recommendation:
    pred = ctx.predictions[ctx.race]
    decoupling, _ = _decoupling(ctx)
    return pacing.recommend(
        ctx.race, target_s, pred.t_pred, longest_km=ctx.stats["longest_km"], weekly_km=ctx.stats["weekly_km"],
        tanda_s=pred.t_tanda, vdot_s=pred.t_vdot, decoupling_pct=decoupling, heat=heat.slowdown,
        ascent_m=course.ascent_m,
    )


def _describe(neg: float, start_km: float, start_s: float) -> str:
    parts = []
    if start_s > 0 and start_km > 0:
        parts.append(f"前 {start_km:.0f} 公里每公里慢 {start_s:.0f} 秒")
    if neg > 0:
        parts.append(f"後半比前半快 {neg:.0%}")
    return "，".join(parts) or "全程同一個配速"


def _render_recommendation(rec: pacing.Recommendation, chosen: str) -> None:
    with st.container(border=True):
        title = f"**📋 依你的資料建議：{rec.name}**（{_describe(rec.negative_split, rec.start_km, rec.start_s)}）"
        if chosen != RECOMMENDED:
            title += f"　·　目前選擇：{chosen}"
        st.markdown(title)
        st.markdown("\n".join(f"- {'✅' if good else '⚠️'} {text}" for good, text in rec.reasons))
        if rec.relax_to_s:
            st.warning(
                f"後段掉速的風險很高：建議把完賽時間放寬到目前預測 {format_duration(rec.relax_to_s)} 左右，"
                "前面照放寬後的配速跑，最後四分之一狀況還好再加速。"
            )


def _strategy(rec: pacing.Recommendation | None) -> tuple[str, float, float, float, float]:
    """回傳 (策略名稱, 負分段比例, 起跑放慢公里數, 每公里放慢秒數, 手錶距離誤差 %)。"""
    c1, c2 = st.columns([3, 2])
    name = c1.selectbox(
        "配速策略", list(STRATEGIES), index=0, key="pacing_strategy",
        help="「依我的資料建議」會看目標有多積極、近期最長跑與週跑量、長跑的心率漂移和比賽日天氣，挑後段最不容易崩的策略。",
    )
    gps = c2.number_input(
        "手錶距離多算 %", 0.0, pacing.MAX_GPS_PCT, 0.5, 0.1, key="pacing_gps",
        help="比賽沒辦法每個彎都切內線，手錶量到的距離通常比官方多 0.5–1%，手錶顯示的配速要比實際需要的快一點才跟得上。填 0 不調整。",
    )
    if name == RECOMMENDED:
        return (name, rec.negative_split, rec.start_km, rec.start_s, gps) if rec else (name, 0.0, 0.0, 0.0, gps)
    if (preset := STRATEGIES[name]) is not None:
        return (name, *preset, gps)
    a, b, c = st.columns(3)
    neg = a.number_input("後半比前半快（%）", 0.0, pacing.MAX_NEGATIVE_SPLIT * 100, 1.0, 0.5, key="pacing_neg") / 100
    km = b.number_input("前幾公里放慢", 0.0, pacing.MAX_START_KM, 3.0, 1.0, key="pacing_start_km")
    sec = c.number_input("每公里放慢（秒）", 0.0, pacing.MAX_START_S, 10.0, 5.0, key="pacing_start_s")
    return name, neg, km, sec, gps

def _pace_chart(p: pacing.PacingPlan, rows: list[pacing.Split]):
    pal = charts.palette()
    # 階梯線：每一點畫到該公里的終點，所以起點補一個 0 公里、配速同第一段
    pts = [(0.0, rows[0].pace_s_per_km, 0.0)] + [(s.end_m / 1000, s.pace_s_per_km, s.elapsed_s) for s in rows]
    df = pd.DataFrame({
        "公里": [km for km, _, _ in pts],
        "配速秒": [pace for _, pace, _ in pts],
        "配速": [format_pace(pace) for _, pace, _ in pts],
        "累計": [format_duration(t) for _, _, t in pts],
    })
    lo, hi = df["配速秒"].min(), df["配速秒"].max()
    pad = max(5.0, (hi - lo) * 0.3)
    y = alt.Y("配速秒:Q", title="配速（/km）", scale=alt.Scale(domain=[lo - pad, hi + pad], reverse=True),
               axis=alt.Axis(labelExpr="floor(datum.value / 60) + ':' + (datum.value % 60 < 10 ? '0' : '') + floor(datum.value % 60)"))
    line = charts.line(alt.Chart(df), color=pal["series"][0], interpolate="step-before").encode(
        x=alt.X("公里:Q", title="公里", scale=alt.Scale(domain=[0, p.distance_m / 1000], nice=False)),
        y=y,
        tooltip=[alt.Tooltip("公里:Q", format=".1f"), alt.Tooltip("配速:N"), alt.Tooltip("累計:N", title="累計時間")],
    )
    avg = alt.Chart(pd.DataFrame({"配速秒": [p.average_pace_s_per_km]})).mark_rule(
        color=pal["ink2"], strokeDash=[4, 3], strokeWidth=1.5
    ).encode(y=y)
    return line + avg


def _table(p: pacing.PacingPlan, rows: list[pacing.Split], first_col: str) -> pd.DataFrame:
    df = pd.DataFrame({
        first_col: [s.label for s in rows],
        "這段配速": [format_pace(s.pace_s_per_km) for s in rows],
        "這段時間": [format_duration(s.time_s) for s in rows],
        "累計時間": [format_duration(s.elapsed_s) for s in rows],
    })
    if p.gps_pct > 0:
        df.insert(2, "手錶配速", [format_pace(p.watch_pace(s.pace_s_per_km)) for s in rows])
    return df.set_index(first_col)


def render_pacing(ctx: Ctx) -> None:
    st.subheader(f"{ctx.race}賽事配速規劃")
    st.caption("把完賽時間分配到每一公里，比賽時對照檢查點就知道自己是超前還是落後。")
    base_s = _target(ctx)
    heat = _weather()
    course = _course(ctx, base_s)
    rec = _recommendation(ctx, base_s, heat, course) if base_s is not None else None
    name, neg, start_km, start_s, gps = _strategy(rec)
    if base_s is None:
        return
    _render_recommendation(rec, name)
    with_course = base_s + course.extra_s
    target_s = with_course * (1 + heat.slowdown)
    try:
        p = pacing.plan(predict.RACES[ctx.race], target_s, neg, start_km, start_s, gps)
    except ValueError as e:
        st.error(data.md_text(e))
        return

    first, second = p.halves
    c1, c2, c3, c4 = st.columns(4)
    adjust = []
    if abs(course.extra_s) >= 1:
        adjust.append(f"賽道 {_signed(course.extra_s)}")
    if p.target_s - with_course >= 1:
        adjust.append(f"天氣 {_signed(p.target_s - with_course)}")
    c1.metric("完賽時間", format_duration(p.target_s), delta="　".join(adjust) or None, delta_color="off",
              help=f"平坦賽道、涼爽天氣下 {format_duration(base_s)}" if adjust else None)
    c2.metric("平均配速", format_pace(p.average_pace_s_per_km),
              help=f"手錶上約 {format_pace(p.watch_pace(p.average_pace_s_per_km))}" if p.gps_pct > 0 else None)
    c3.metric("前半程", format_duration(first))
    c4.metric("後半程", format_duration(second), delta=f"{'快' if second < first else '慢'} {format_duration(abs(first - second))}"
              if abs(first - second) >= 1 else None, delta_color="normal" if second <= first else "inverse")

    notes = [_describe(p.negative_split, p.start_km, p.start_s)]
    if abs(course.extra_s) >= 1:
        notes.append(f"賽道{course.label}的時間平均分攤到全程，上坡路段跟著體感跑、別硬追配速")
    if heat.slowdown > 0:
        notes.append(f"已依 {heat.temp_c:.0f} °C／濕度 {heat.rh_pct:.0f}% 放慢 {heat.slowdown:.1%}")
    if p.gps_pct > 0:
        notes.append(f"「手錶配速」已假設手錶距離多算 {p.gps_pct:.1f}%")
    st.caption("　·　".join(notes) + "。")

    km_rows = p.km_splits()
    charts.show(_pace_chart(p, km_rows), 240)

    left, right = st.columns(2)
    with left:
        st.markdown("**檢查點**")
        st.dataframe(_table(p, p.checkpoints(), "位置"), width="stretch")
    with right:
        st.markdown("**每公里分段**")
        km_table = _table(p, km_rows, "公里")
        st.dataframe(km_table, height=420, width="stretch")
        st.download_button(
            "下載配速表（CSV）", km_table.to_csv().encode("utf-8-sig"),
            file_name=f"pace_{ctx.race}_{format_duration(p.target_s).replace(':', '')}.csv", mime="text/csv",
        )
    st.caption(
        "天氣調整依氣溫＋露點的經驗表（Hadley）估計，賽道爬升多時完賽時間還要再放寬；"
        "補給建議每 30–45 分鐘一次，熱天每個水站都要喝，並在賽前長跑先演練過。"
    )
