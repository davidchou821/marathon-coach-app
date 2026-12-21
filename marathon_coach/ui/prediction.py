"""「成績預測」分頁：預測摘要、目標可行性、訓練配速、趨勢圖與各種明細表。"""

from __future__ import annotations

from datetime import date, timedelta

import altair as alt
import pandas as pd
import streamlit as st

from marathon_coach import analysis, outlook, predict
from marathon_coach.vdot import format_duration, format_pace, training_paces

from . import charts
from .context import OUTLOOK_ICONS, Ctx, vdot_history
from .data import HR_METHODS, md_text, refresh_token, verify_intervals

_FORM_BANDS = [  # (下限, 上限, 分區, 配色角色)；分區與 analysis.FORM_ZONES 相同
    (20, 200, "過渡期", "warning"),
    (5, 20, "精神飽滿", "series0"),
    (-10, 5, "灰色地帶", "neutral"),
    (-30, -10, "最佳訓練", "good"),
    (-200, -30, "高風險", "critical"),
]


def _form_chart(shown: pd.DataFrame):
    """體能／疲勞（上）與狀態 TSB（下）分成兩張共用日期軸的圖：兩者意義不同，狀態會變負數，疊在一起不好讀。"""
    p = charts.palette()
    x = alt.X("date:T", title=None, axis=alt.Axis(format="%m/%d", labelOverlap="greedy"))
    hover_fields = [
        alt.Tooltip("date:T", title="日期", format="%Y/%m/%d"),
        alt.Tooltip("ctl:Q", title="體能 CTL", format=".1f"),
        alt.Tooltip("atl:Q", title="疲勞 ATL", format=".1f"),
        alt.Tooltip("tsb:Q", title="狀態 TSB", format="+.1f"),
    ]
    sel = alt.selection_point(name="form_hover", nearest=True, on="pointerover", fields=["date"], empty=False, clear="pointerout")
    rule = alt.Chart(shown).mark_rule(color=p["muted"], strokeWidth=1).encode(
        x=x, opacity=alt.condition(sel, alt.value(1), alt.value(0))
    )

    long = shown.rename(columns={"ctl": "體能 CTL", "atl": "疲勞 ATL"}).melt("date", ["體能 CTL", "疲勞 ATL"], var_name="指標", value_name="值")
    x_top = alt.X("date:T", title=None, axis=alt.Axis(labels=False, ticks=False, domain=False))
    color = charts.series_color("指標:N", ["體能 CTL", "疲勞 ATL"], orient="top")
    crosshair = charts.crosshair_enabled()
    top_layers = [charts.line(alt.Chart(long)).encode(x=x_top, y=alt.Y("值:Q", title="負荷", scale=alt.Scale(zero=False)), color=color)]
    if crosshair:
        top_layers += [
            alt.Chart(shown).mark_rule(strokeWidth=24, opacity=0).encode(x=x_top, tooltip=hover_fields).add_params(sel),
            rule.encode(x=x_top),
        ]
    else:  # 手機：最近一天標一個點，點它看數值（不用整張圖的感應區，避免提示卡住）
        top_layers.append(alt.Chart(shown.tail(1)).mark_point(filled=True, size=charts.POINT_SIZE, color=p["series"][0], opacity=1)
                          .encode(x=x_top, y="ctl:Q", tooltip=hover_fields))
    top = alt.layer(*top_layers).properties(height=200, width="container")

    lo = min(float(shown["tsb"].min()), -10) - 5
    hi = max(float(shown["tsb"].max()), 5) + 5
    colors = {**p, "series0": p["series"][0]}
    bands = pd.DataFrame(
        [{"lo": max(a, lo), "hi": min(b, hi), "分區": name, "c": colors[role]} for a, b, name, role in _FORM_BANDS if b > lo and a < hi]
    )
    bands["mid"] = (bands["lo"] + bands["hi"]) / 2
    y = alt.Y("tsb:Q", title="狀態 TSB", scale=alt.Scale(domain=[lo, hi], nice=False))
    wash = alt.Chart(bands).mark_rect(opacity=0.12).encode(
        y=alt.Y("lo:Q", scale=alt.Scale(domain=[lo, hi], nice=False)), y2="hi:Q", color=alt.Color("c:N", scale=None, legend=None),
        tooltip=[alt.Tooltip("分區:N")],
    )
    names = alt.Chart(bands[(bands["hi"] - bands["lo"]) >= (hi - lo) * 0.1]).mark_text(
        align="left", baseline="middle", dx=4, color=p["ink2"], fontSize=11,
    ).encode(y=alt.Y("mid:Q", scale=alt.Scale(domain=[lo, hi], nice=False)), x=alt.value(0), text="分區:N")
    bottom = alt.layer(
        wash,
        charts.ref_rule(0, dash=False),
        alt.Chart(shown).mark_line(strokeWidth=2, color=p["ink"], strokeCap="round", strokeJoin="round").encode(x=x, y=y),
        names,
        *([
            # 同一個 selection 只能掛在一張圖上：滑鼠在下圖時只顯示提示，對齊線由上圖帶動
            alt.Chart(shown).mark_rule(strokeWidth=24, opacity=0).encode(x=x, tooltip=hover_fields),
            rule,
        ] if crosshair else []),
    ).properties(height=150, width="container")
    return alt.vconcat(top, bottom, spacing=6).resolve_scale(x="shared")


_DYN_METRICS = [  # (欄位, 圖上名稱, 小數位)：步頻、步幅之外，其餘依 analysis.DYNAMIC_METRICS（各品牌回傳的指標）
    ("cadence_spm", "步頻 spm", 0),
    ("stride_m", "步幅 m", 2),
] + [(m.col, f"{m.name} {m.unit}", m.digits) for m in analysis.DYNAMIC_METRICS]
_PACE_LABEL = "floor(datum.value / 60) + ':' + (datum.value % 60 < 9.5 ? '0' : '') + format(datum.value % 60, '.0f')"


def _dynamics_trend_chart(dyn: pd.DataFrame, metrics: list[tuple[str, str, int]]):
    """步頻／步幅／觸地時間的走勢：每筆跑步一個淡色點，加上每週平均線；各指標一張小圖、共用日期軸（單位不同，不疊在同一個 y 軸）。"""
    p = charts.palette()
    weekly = dyn.set_index("date")[[m for m, _, _ in metrics]].resample("W-SUN").mean().reset_index()
    weekly["date"] = weekly["date"] - pd.Timedelta(days=3)  # 點畫在週中
    panels = []
    for i, (col, label, digits) in enumerate(metrics):
        last = i == len(metrics) - 1
        x = alt.X("date:T", title=None, axis=alt.Axis(format="%m/%d", labelOverlap="greedy", tickCount=8, labels=last, ticks=last))
        y = alt.Y(f"{col}:Q", title=label, scale=alt.Scale(zero=False, padding=8))
        tip = [alt.Tooltip("date:T", title="日期", format="%Y/%m/%d"), alt.Tooltip("name:N", title="活動"),
               alt.Tooltip(f"{col}:Q", title=label, format=f".{digits}f")]
        dots = alt.Chart(dyn.dropna(subset=[col])).mark_circle(size=36, color=p["muted"], opacity=0.55).encode(x=x, y=y, tooltip=tip)
        avg = charts.line(alt.Chart(weekly.dropna(subset=[col])), points=True, color=p["series"][0]).encode(
            x=x, y=y, tooltip=[alt.Tooltip("date:T", title="那週", format="%m/%d"), alt.Tooltip(f"{col}:Q", title=f"週平均 {label}", format=f".{digits}f")],
        )
        panels.append(alt.layer(dots, avg).properties(height=120, width="container"))
    return alt.vconcat(*panels, spacing=6).resolve_scale(x="shared")


def _pace_cadence_chart(dyn: pd.DataFrame):
    """配速對步頻：每筆跑步一個點，越近期顏色越深；灰線是整體趨勢。x 軸往右越快。"""
    p = charts.palette()
    d = dyn.copy()
    d["配速"] = d["pace_s_per_km"].map(format_pace)
    d["週數前"] = ((d["date"].max() - d["date"]).dt.days // 7).astype(int)
    x = alt.X("pace_s_per_km:Q", title="配速（/km，往右越快）", scale=alt.Scale(reverse=True, zero=False, padding=12),
              axis=alt.Axis(labelExpr=_PACE_LABEL, tickCount=6))
    y = alt.Y("cadence_spm:Q", title="步頻 spm", scale=alt.Scale(zero=False, padding=12))
    newest, oldest = int(d["週數前"].min()), int(d["週數前"].max())
    # 最近的點要最醒目：淺色底用最深的藍，深色底用最淺的藍
    ramp = [p["phase"][0], p["phase"][-1]] if p is not charts._DARK else [p["phase"][-1], p["phase"][0]]
    dots = alt.Chart(d).mark_circle(size=60, opacity=0.9, stroke=p["surface"], strokeWidth=1).encode(
        x=x, y=y,
        color=alt.Color("週數前:Q", title="幾週前", scale=alt.Scale(domain=[oldest, newest], range=ramp),
                        legend=alt.Legend(orient="bottom", direction="horizontal", gradientLength=160, tickCount=3)),
        tooltip=[alt.Tooltip("date:T", title="日期", format="%Y/%m/%d"), alt.Tooltip("name:N", title="活動"),
                 alt.Tooltip("配速:N"), alt.Tooltip("cadence_spm:Q", title="步頻 spm", format=".0f"),
                 alt.Tooltip("stride_m:Q", title="步幅 m", format=".2f"), alt.Tooltip("distance_km:Q", title="距離 km", format=".1f")],
    )
    layers = [dots]
    if len(d) >= 5:
        layers.insert(0, alt.Chart(d).transform_regression("pace_s_per_km", "cadence_spm").mark_line(
            color=p["ink2"], strokeWidth=1.5, strokeDash=[6, 4]).encode(x=x, y=y))
    return alt.layer(*layers)


def render_running_dynamics(runs: pd.DataFrame) -> None:
    st.subheader("跑步動態")
    dyn = analysis.running_dynamics(runs)
    if dyn.empty:
        st.caption("這段期間的跑步紀錄沒有步頻資料（手錶要有記錄步頻，並同步到 intervals.icu）。")
        return
    metrics = [m for m in _DYN_METRICS if dyn[m[0]].notna().any()]
    missing = [label.split()[0] for col, label, _ in _DYN_METRICS if col not in {m[0] for m in metrics}]
    recent = dyn[dyn["date"] > dyn["date"].max() - pd.Timedelta(weeks=4)]
    for i in range(0, len(metrics), 4):  # 一列最多 4 個，指標多的手錶（例如有心率帶、功率計）會換行
        for c, (col, label, digits) in zip(st.columns(4), metrics[i:i + 4]):
            name, unit = label.rsplit(" ", 1)
            v = recent[col].median()
            c.metric(f"近 4 週{name}（中位數）", "—" if pd.isna(v) else f"{v:.{digits}f} {unit}")
    st.markdown("**" + "、".join(label.rsplit(" ", 1)[0] for _, label, _ in metrics) + "趨勢**")
    charts.show(_dynamics_trend_chart(dyn, metrics))
    st.caption("灰點：每筆跑步；藍線：每週平均。只算戶外跑（跑步機的配速不準）。滑鼠移到點上可看是哪一趟。")
    st.markdown("**配速 vs 步頻**")
    charts.show(_pace_cadence_chart(dyn), 300)
    st.caption("每個點是一趟跑步，越近期顏色越明顯；灰色虛線是整體趨勢。"
               "同樣配速下，近期的點落在較高處＝步頻提高、步幅變短；落在較低處＝步幅變大。")
    if missing:
        st.caption(
            f"你的資料沒有：{'、'.join(missing)}。這些需要手錶支援跑步動態或跑步功率，有些還要搭配心率帶或跑步感測器"
            "（各品牌支援的項目不同），並同步到 intervals.icu；有資料的活動會自動出現在上面。"
        )


def render_activity_log(activity_log: pd.DataFrame, runs: pd.DataFrame, oldest: date, today: date, expanded: bool = False):
    """資料檢查：收到哪些活動、哪些有納入、各用在哪些計算。資料還沒分析完（沒有跑步、算不出 VDOT）時也會顯示，所以不吃 Ctx。"""
    log = activity_log
    included = int(log["included"].sum())
    with st.expander(f"資料檢查：收到 {len(log)} 筆活動，納入 {included} 筆跑步", expanded=expanded):
        if log.empty:
            st.write("intervals.icu 沒有回傳任何活動。請確認 Athlete ID 與日期範圍。")
            return
        st.write(
            f"日期範圍 {oldest:%Y/%m/%d} – {today:%Y/%m/%d}；"
            f"實際收到最早 {log['date'].min():%Y/%m/%d}、最晚 {log['date'].max():%Y/%m/%d}。"
        )
        by_type = log.groupby("type").agg(筆數=("id", "count"), 納入=("included", "sum")).reset_index()
        st.dataframe(by_type.rename(columns={"type": "類型"}), hide_index=True)
        if not runs.empty:
            recent = runs.sort_values("date", ascending=False).head(10).copy()
            recent["日期"] = recent["date"].dt.strftime("%Y-%m-%d")
            recent["平均心率"] = pd.to_numeric(recent["avg_hr"], errors="coerce")
            recent["用在哪裡"] = [
                analysis.run_usage(t, pd.notna(h) and h > 0) for t, h in zip(recent["type"], recent["平均心率"])
            ]
            st.markdown("**最近納入的跑步**")
            st.dataframe(
                recent[["日期", "name", "type", "distance_km", "平均心率", "用在哪裡"]]
                .rename(columns={"name": "活動", "type": "類型", "distance_km": "距離 km"}).round(1),
                hide_index=True,
                width="stretch",
            )
            st.caption(
                "每一筆納入的跑步都會算進跑量、並用來標示課表的完成狀態。VDOT 的兩種算法各有條件："
                "全力區段只看戶外跑（Run／TrailRun）；心率推估只看有平均心率的一般戶外跑（Run）。"
                "所以跑步機（VirtualRun）或沒戴心率帶的跑步，不會出現在 VDOT 的明細裡，這是正常的。"
            )
        skipped = log[~log["included"]].copy()
        if skipped.empty:
            st.write("所有跑步活動都已納入。")
        else:
            skipped["日期"] = skipped["date"].dt.strftime("%Y-%m-%d")
            st.markdown("**未納入的活動**")
            st.dataframe(
                skipped[["日期", "name", "type", "distance_km", "reason"]]
                .rename(columns={"name": "活動", "type": "類型", "distance_km": "距離 km", "reason": "原因"})
                .round(1),
                hide_index=True,
                width="stretch",
            )


# ---------- 預測摘要 ----------
def render_summary(ctx: Ctx):
    c1, c2, c6, c3, c4, c5 = st.columns(6)
    c1.metric(
        "全力區段 VDOT",
        f"{ctx.effort_vdot:.1f}" if ctx.effort_vdot is not None else "—",
        help=f"近 {ctx.lookback} 週全力區段中最高的 VDOT",
    )
    c2.metric(
        "心率推估 VDOT",
        f"{ctx.hr_vdot_value:.1f}" if ctx.hr_vdot_value is not None else "—",
        delta=f"{ctx.hr_vdot_value - ctx.effort_vdot:+.1f}" if ctx.hr_vdot_value is not None and ctx.effort_vdot is not None else None,
        delta_color="off",
        help="近 4 週每次跑步以配速與心率推估的 VDOT 中位數（類似 RQ 跑力）；差值為相對全力區段 VDOT",
    )
    vo2 = ctx.vo2max
    c6.metric(
        "VO2max（手錶）",
        f"{vo2['value']:.0f}" if vo2 else "—",
        delta=f"{vo2['value'] - vo2['previous']:+.0f}" if vo2 and vo2["previous"] is not None else None,
        help=(
            f"手錶估計的最大攝氧量（ml/kg/min），{vo2['date']:%Y/%m/%d} 更新；差值為相對 4 週前。僅供參考，成績預測仍採用 VDOT"
            if vo2
            else "intervals.icu 沒有 VO2max 資料：請在 intervals.icu 的 Settings → Garmin（或你的手錶品牌）勾選同步 Wellness 的 VO2max"
        ),
    )
    c3.metric("半馬預測", format_duration(ctx.predictions["半馬"].t_pred), help=f"VDOT 原始值 {format_duration(ctx.predictions['半馬'].t_vdot)}")
    c4.metric("全馬預測", format_duration(ctx.predictions["全馬"].t_pred), help=f"VDOT 原始值 {format_duration(ctx.predictions['全馬'].t_vdot)}")
    c5.metric("近 8 週平均週跑量", f"{ctx.stats['weekly_km']:.1f} km", help=f"最長跑 {ctx.stats['longest_km']:.1f} km，共 {ctx.stats['runs']} 次")

    source_notes = [f"預測採用 **{ctx.vdot_used}** VDOT {ctx.vdot:.1f}"]
    if ctx.best is not None:
        source_notes.append(f"全力區段：{ctx.best['date']:%Y/%m/%d}「{md_text(ctx.best['name'])}」最佳 {ctx.best['label']}（{format_duration(ctx.best['time_s'])}）")
    if ctx.hr_current:
        source_notes.append(f"心率推估：近 4 週 {ctx.hr_current[1]} 次跑步，靜止心率 {ctx.hr_rest:.0f}／最大心率 {ctx.hr_max:.0f}")
    st.caption("　·　".join(source_notes))


def render_rq_comparison(ctx: Ctx):
    with st.expander("🔍 與 RQ 跑力逐筆對照"):
        stored = dict(st.session_state.get("rq_values") or {})
        picks = analysis.pick_comparison_runs(ctx.hr_vdot, ctx.today)
        # 以前填過的跑步也一直列出，方便每次跑完累積對照
        earlier = ctx.hr_vdot[ctx.hr_vdot["valid"] & ctx.hr_vdot["activity_id"].isin(stored) & ~ctx.hr_vdot["activity_id"].isin(picks["activity_id"])]
        picks = pd.concat([picks, earlier.assign(reason="先前填過")]).sort_values("date", ascending=False)
        if picks.empty:
            st.caption("近 8 週沒有可用的心率推估資料。")
            return
        st.write(
            "程式從近 8 週挑出幾筆代表性的跑步。請在 RQ 找到**同一天的同一次跑步**，把「即時跑力」填在最右欄。"
            "看不到的就留空；RQ 免費版至少看得到最新一筆，每次跑完填「最近一次」那列即可，填過的會一直保留在表格中。"
        )
        table = pd.DataFrame(
            {
                "挑選原因": picks["reason"],
                "日期": picks["date"].dt.strftime("%m/%d（") + picks["date"].dt.weekday.map(lambda d: analysis.WEEKDAY_NAMES[d]) + "）",
                "活動": picks["name"],
                "距離 km": picks["distance_km"].round(1),
                "配速": picks["pace_s_per_km"].map(format_pace),
                "平均心率": picks["avg_hr"].round(0),
                "本工具": picks["vdot"].round(1),
                "RQ 即時跑力": [stored.get(a) for a in picks["activity_id"]],
            }
        ).reset_index(drop=True)
        edited = st.data_editor(
            table,
            hide_index=True,
            width="stretch",
            disabled=[c for c in table.columns if c != "RQ 即時跑力"],
            column_config={"RQ 即時跑力": st.column_config.NumberColumn(min_value=10.0, max_value=90.0, step=0.1, format="%.1f")},
            key="rq_editor",
        )
        new_values = {
            aid: float(v) for aid, v in zip(picks["activity_id"], edited["RQ 即時跑力"]) if pd.notna(v)
        }
        merged = {**stored, **new_values}
        for aid in picks["activity_id"]:  # 清空的格子也要從存檔移除
            if aid not in new_values:
                merged.pop(aid, None)
        if merged != stored:
            st.session_state["rq_values"] = merged
            ctx.persist()

        filled = edited.dropna(subset=["RQ 即時跑力"])
        if filled.empty:
            st.caption("填入後會自動計算差距；數字會記住，下次開啟仍在。")
            return
        diff = filled["本工具"] - filled["RQ 即時跑力"]
        c1, c2 = st.columns(2)
        c1.metric("平均差距（本工具 − RQ）", f"{diff.mean():+.1f}")
        c2.metric("差距範圍", f"{diff.min():+.1f} ～ {diff.max():+.1f}", help=f"已填 {len(filled)} 筆")
        if len(filled) >= 3:
            if diff.max() - diff.min() <= 1.0:
                st.info("每筆差距都差不多，代表兩邊算法一致、只差一個固定偏移，通常是心率設定（最大／靜止心率）不同造成。")
            else:
                worst = filled.loc[(diff - diff.mean()).abs().idxmax()]
                st.info(f"差距隨跑步類型變化，差最多的是「{worst['挑選原因']}」那筆（{worst['日期']}），代表該類型跑步兩邊的處理方式不同。")


def render_data_check(ctx: Ctx):
    with st.expander("🧪 資料解析核對（intervals.icu 摘要 vs 逐秒資料）"):
        if ctx.source != "intervals.icu":
            st.caption("僅在資料來源為 intervals.icu 時提供。")
            return
        st.write(
            "同一次跑步，左邊是 intervals.icu 提供的活動摘要（與 Garmin 相同），右邊是本工具從逐秒資料自己算的。"
            "兩邊一致代表資料解析正確；不一致的會標出來。"
        )
        v = verify_intervals(ctx.api_key, ctx.athlete_id, ctx.oldest, ctx.today + timedelta(days=1), ctx.today - timedelta(weeks=8),
                             refresh_token(ctx.api_key, ctx.athlete_id))
        if v.empty:
            st.caption("近 8 週沒有跑步紀錄。")
            return
        ok = int((v["issues"] == "").sum())
        (st.success if ok == len(v) else st.warning)(f"近 8 週 {len(v)} 筆跑步中，{ok} 筆完全一致。")

        def mmss(x):
            return format_duration(x) if pd.notna(x) else "—"

        table = pd.DataFrame(
            {
                "日期": v["date"].dt.strftime("%m/%d"),
                "活動": v["name"],
                "距離 km（摘要）": v["dist_api"].round(2),
                "距離 km（逐秒）": pd.to_numeric(v["dist_stream"]).round(2),
                "移動時間（摘要）": v["moving_api"].map(mmss),
                "移動時間（逐秒）": v["moving_stream"].map(mmss),
                "平均心率（摘要）": pd.to_numeric(v["hr_api"]).round(0),
                "平均心率（逐秒）": pd.to_numeric(v["hr_stream"]).round(0),
                "結果": v["issues"].replace("", "✓"),
            }
        ).iloc[::-1]
        st.dataframe(table, hide_index=True, width="stretch")
        st.caption("容許誤差：距離 3%、移動時間 5%、平均心率 3 bpm。移動時間的判定標準（速度低於約 16:40/km 視為停下）可能與 Garmin 略有不同。")


def render_prediction(ctx: Ctx):
    st.subheader(f"{ctx.race}預測")
    p = ctx.predictions[ctx.race]
    left, right = st.columns([3, 2])
    with left:
        rows = [
            ("預測完賽時間", format_duration(p.t_pred)),
            ("可能區間", f"{format_duration(p.low)} – {format_duration(p.high)}"),
            ("建議平均配速", format_pace(p.pace_s_per_km)),
            ("VDOT 推算", format_duration(p.t_vdot)),
        ]
        if p.t_tanda:
            rows.append(("訓練量模型（Tanda）", format_duration(p.t_tanda)))
        st.table(pd.DataFrame(rows, columns=["項目", "數值"]).set_index("項目"))
        for note in p.notes:
            st.warning(note)

    with right:
        if not ctx.racing:
            st.caption(f"目前的訓練目標是「{ctx.goal_type}」，進度請看「🗓️ 訓練計劃」分頁；這裡的{ctx.race}預測只是依目前體能的參考。")
        try:
            goal_s = predict.parse_goal_time(ctx.goal_text, ctx.race) if ctx.racing else None
        except ValueError as e:
            goal_s = None
            reason = str(e) if "之間" in str(e) else "目標時間格式錯誤"
            st.error(f"{reason}。請輸入 h:mm:ss，例如 {'1:59:00' if ctx.race == '半馬' else '3:45:00'}。")
        if goal_s is not None and ctx.race_over:
            st.caption("比賽已經結束；設定下一場比賽的日期後，這裡會顯示目標達成預測。")
        elif goal_s is not None:
            weeks_left = (ctx.race_date - ctx.today).days / 7
            ol = outlook.forecast(
                ctx.race, goal_s, ctx.vdot, weeks_left, weekly_km=ctx.stats["weekly_km"],
                mean_pace_s_per_km=ctx.stats["mean_pace_s_per_km"], longest_km=ctx.stats["longest_km"],
                history=vdot_history(ctx, ctx.today - timedelta(weeks=12)),
            )
            st.markdown(f"**目標 {format_duration(goal_s)}：{OUTLOOK_ICONS[ol.level]} {ol.verdict}**（達標機率{ol.probability_text}）")
            st.write(f"目標所需 VDOT **{ol.goal_vdot:.1f}**（目前 {ctx.vdot:.1f}），距離比賽 {weeks_left:.0f} 週。")
            st.write(
                f"假設維持目前的訓練量，比賽日預估 **{format_duration(ol.t_proj)}**"
                f"（{format_duration(ol.t_fast)} – {format_duration(ol.t_slow)}）。"
            )
            if ol.suggestion:
                st.write(ol.suggestion)
            st.caption("依 VDOT 趨勢與訓練量估計；「訓練計劃」分頁會再納入課表與執行率，並隨新資料更新。")

    # ---------- 訓練配速 ----------

    st.subheader("Daniels 訓練配速（依目前 VDOT）")
    paces = training_paces(ctx.vdot)
    st.table(
        pd.DataFrame(
            [
                ("E 輕鬆跑 / 長跑", f"{format_pace(paces['E'][0])} – {format_pace(paces['E'][1])}", "有氧基礎、恢復"),
                ("M 馬拉松配速", format_pace(paces["M"]), "全馬配速練習（VDOT 理論值，未含耐力修正）"),
                ("T 閾值跑", format_pace(paces["T"]), "節奏跑、巡航間歇"),
                ("I 間歇", format_pace(paces["I"]), "3–5 分鐘間歇，提升 VO2max"),
                ("R 反覆跑", format_pace(paces["R"]), "200–400 m，跑步經濟性"),
            ],
            columns=["區間", "配速", "用途"],
        ).set_index("區間")
    )

    # ---------- 趨勢 ----------

    st.subheader("訓練趨勢")
    t1, t2 = st.columns(2)
    with t1:
        st.markdown("**每週跑量（km）**")
        weekly = analysis.weekly_summary(ctx.runs, ctx.today, ctx.history_weeks)
        weekly["週"] = weekly["week"].dt.strftime("%m/%d")
        charts.show(
            charts.bar(alt.Chart(weekly), color=charts.palette()["series"][0]).encode(
                x=charts.band_x("週:O", labelOverlap="greedy"),
                y=alt.Y("distance_km:Q", title="km"),
                tooltip=[alt.Tooltip("週:O", title="週一"), alt.Tooltip("distance_km:Q", title="跑量 km", format=".1f"),
                         alt.Tooltip("runs:Q", title="次數")],
            ),
            260,
        )
    with t2:
        st.markdown("**每週 VDOT：全力區段（最高） vs 心率推估（中位數）**")
        trend = pd.concat(
            {
                "全力區段": analysis.weekly_vdot_trend(ctx.efforts).set_index("week")["vdot"],
                "心率推估": analysis.weekly_hr_vdot_trend(ctx.hr_vdot).set_index("week")["vdot"],
            },
            axis=1,
        )
        if trend.dropna(how="all").empty:
            st.caption("沒有有效的 VDOT 資料。")
        else:
            wide = trend.astype(float).reset_index()
            long = wide.melt("week", var_name="來源", value_name="VDOT").dropna()
            x = alt.X("week:T", title=None, axis=alt.Axis(format="%m/%d", labelOverlap="greedy"))
            lines = charts.line(alt.Chart(long), points=True).encode(
                x=x, y=alt.Y("VDOT:Q", title="VDOT", scale=alt.Scale(zero=False)),
                color=charts.series_color("來源:N", ["全力區段", "心率推估"]),
                tooltip=[alt.Tooltip("week:T", title="週一", format="%Y/%m/%d"), "來源:N", alt.Tooltip("VDOT:Q", format=".1f")],
            )
            hover = charts.hover_rule(wide, x, [
                alt.Tooltip("week:T", title="週一", format="%Y/%m/%d"),
                alt.Tooltip("全力區段:Q", format=".1f"), alt.Tooltip("心率推估:Q", format=".1f"),
            ], name="vdot_hover")
            charts.show(alt.layer(lines, *hover), 260)

    form = ctx.form
    if not form.empty:
        st.markdown("**體能（CTL）、疲勞（ATL）與狀態（TSB）**")
        now = form.iloc[-1]
        zone, zone_desc = analysis.form_zone(now["tsb"])
        week_ago = form[form["date"] <= now["date"] - pd.Timedelta(days=7)]
        delta = lambda col: f"{now[col] - week_ago.iloc[-1][col]:+.1f}（7 天）" if not week_ago.empty else None  # noqa: E731
        f1, f2, f3 = st.columns(3)
        f1.metric("體能 CTL", f"{now['ctl']:.1f}", delta("ctl"), help="近 42 天的平均訓練負荷：長期累積的體能")
        f2.metric("疲勞 ATL", f"{now['atl']:.1f}", delta("atl"), delta_color="inverse", help="近 7 天的平均訓練負荷：短期疲勞")
        f3.metric(
            "狀態 TSB", f"{now['tsb']:+.1f}", zone,
            delta_color="off", help="狀態 = 體能 − 疲勞，分區與 intervals.icu 健康度圖表相同",
        )
        st.caption(f"{now['date']:%m/%d} 狀態：**{zone}**，{zone_desc}。"
                   "分區（與 intervals.icu 相同）：> 20 過渡期、5～20 精神飽滿、−10～5 灰色地帶、−30～−10 最佳訓練、< −30 高風險。")
        if now["ctl"] > 0 and now["tsb"] / now["ctl"] <= -0.4 and zone != "高風險":
            st.caption(
                f"⚠️ 體能還不高時，同樣的狀態值代表相對更累：目前疲勞是體能的 {now['atl'] / now['ctl']:.1f} 倍。"
                "這週如果腿很沉、靜止心率偏高，就把一堂課換成輕鬆跑。"
            )
        span = st.radio("顯示範圍", ["6 週", "3 個月", "全部"], horizontal=True, key="form_span", label_visibility="collapsed")
        days = {"6 週": 42, "3 個月": 91}.get(span)
        shown = form[form["date"] > now["date"] - pd.Timedelta(days=days)] if days else form
        charts.show(_form_chart(shown))
        st.caption("上：體能與疲勞；下：狀態（體能 − 疲勞），底色是 intervals.icu 的狀態分區。滑鼠移到圖上可看當天數值（手機上點最右邊的點）。")

    render_running_dynamics(ctx.runs)

    # ---------- 明細 ----------

    with st.expander("最佳努力明細"):
        show = ctx.efforts.sort_values(["date", "distance_m"], ascending=[False, True]).copy()
        show["日期"] = show["date"].dt.strftime("%Y-%m-%d")
        show["時間"] = show["time_s"].map(format_duration)
        show["心率%"] = show["hr_frac"].map(lambda x: f"{x:.1%}" if pd.notna(x) else "—")
        show["VDOT"] = show["vdot"].round(1)
        show["有效"] = show["valid"].map({True: "✓", False: "✗"})
        st.dataframe(
            show[["日期", "name", "label", "時間", "心率%", "VDOT", "有效", "note"]].rename(columns={"name": "活動", "label": "距離", "note": "備註"}),
            hide_index=True,
            width="stretch",
        )

    with st.expander("心率推估 VDOT 明細"):
        hv = ctx.hr_vdot.sort_values("date", ascending=False).copy()
        hv["日期"] = hv["date"].dt.strftime("%Y-%m-%d")
        hv["配速"] = hv["pace_s_per_km"].map(format_pace)
        hv["儲備心率%"] = hv["hrr"].map(lambda x: f"{x:.0%}")
        hv["VDOT"] = hv["vdot"].round(1)
        hv["有效"] = hv["valid"].map({True: "✓", False: "✗"})
        st.dataframe(
            hv[["日期", "name", "配速", "avg_hr", "儲備心率%", "VDOT", "有效", "note"]]
            .rename(columns={"name": "活動", "avg_hr": "平均心率", "note": "備註"})
            .round(1),
            hide_index=True,
            width="stretch",
        )
        st.caption(
            ("使用活動摘要的平均移動配速與平均心率（與 Garmin Connect 相同）" if ctx.hr_method == HR_METHODS[0]
             else "扣除前 10 分鐘熱身與停頓後，以逐秒資料的平均移動配速與平均心率")
            + "計算；儲備心率低於 50% 的輕鬆慢跑不採用。天熱、疲勞、光學心率不準都會讓數值偏低。"
        )

    render_rq_comparison(ctx)
    render_data_check(ctx)

    with st.expander("跑步紀錄"):
        r = ctx.runs.sort_values("date", ascending=False).copy()
        r["日期"] = r["date"].dt.strftime("%Y-%m-%d")
        r["配速"] = (r["moving_time_s"] / r["distance_km"]).map(format_pace)
        dyn_cols = {col: label for col, label, _ in _DYN_METRICS if pd.to_numeric(r[col], errors="coerce").notna().any()}
        shown = r[["日期", "name", "type", "distance_km", "配速", "avg_hr", "max_hr", *dyn_cols, "device"]].rename(
            columns={"name": "活動", "type": "類型", "distance_km": "距離 km", "avg_hr": "平均心率", "max_hr": "最高心率",
                     "device": "裝置", **dyn_cols}
        )
        digits = {"距離 km": 1, "平均心率": 0, "最高心率": 0} | {label: d for col, label, d in _DYN_METRICS if col in dyn_cols}
        st.dataframe(shown.round(digits), hide_index=True, width="stretch")
        st.caption("只列出你的資料裡有的跑步動態欄位（各品牌、手錶支援的項目不同）。步幅 = 移動速度 ÷ 步頻（與 Garmin 相同）。步頻是每分鐘總步數（兩腳合計），與 Garmin Connect 相同；intervals.icu 分段表顯示的是單腳值，約為這裡的一半。")

    with st.expander("❤️ 最高心率紀錄（協助設定最大心率）"):
        top = analysis.top_max_hr(ctx.runs)
        if top.empty:
            st.caption("沒有心率資料。")
        else:
            top["日期"] = top["date"].dt.strftime("%Y-%m-%d")
            st.dataframe(
                top[["日期", "name", "distance_km", "avg_hr", "max_hr", "note"]]
                .rename(columns={"name": "活動", "distance_km": "距離 km", "avg_hr": "平均心率", "max_hr": "最高心率", "note": "備註"})
                .round(1),
                hide_index=True,
                width="stretch",
            )
            st.caption(
                f"目前使用的最大心率：{ctx.hr_max:.0f} bpm。"
                "若有一筆可信的最高心率（全力衝刺、爬坡時，且心率圖不是瞬間跳高）高於目前設定，"
                "就到左側「進階設定 → 最大心率」改成那個數字。一般跑步的最高心率通常低於真正的最大心率。"
            )
