"""固定計劃（plan_anchor）：計劃起點的設定，以及固定之後跑步日的變更。"""

from __future__ import annotations

from datetime import date, timedelta

import streamlit as st

from marathon_coach import analysis
from marathon_coach import plan as plan_mod

from .context import Ctx, vdot_as_of

def anchored_plan(ctx: Ctx) -> dict | None:
    """目前選的目標（比賽距離或訓練目標）已固定的計劃；沒有或目標不同時回傳 None。"""
    anchor = st.session_state.get("plan_anchor")
    return anchor if anchor and anchor.get("race") == ctx.plan_key else None


def plan_base_schedule(anchor: dict) -> tuple[list[int], int]:
    """計劃開始時的跑步日與長跑日（舊的固定計劃沒存時，以目前設定為準）。"""
    base = anchor.get("base") or {}
    return list(base.get("run_days") or st.session_state.get("run_days") or [1, 3, 6]), int(
        base.get("long_day", st.session_state.get("long_day", 6))
    )


def effective_schedule(anchor: dict, week: date) -> tuple[list[int], int]:
    """某週實際套用的跑步日與長跑日：計劃開始時的排法，加上該週（含）以前最後一筆變更。"""
    rd, ld = plan_base_schedule(anchor)
    for c in sorted(anchor.get("schedules") or [], key=lambda c: c["from"]):
        if plan_mod.plan_start(c["from"]) <= week:
            rd, ld = list(c["run_days"]), int(c["long_day"])
    return rd, ld


def apply_schedule_edit(ctx: Ctx, run_days: list[int], long_day: int) -> None:
    """固定計劃後在上方改跑步日：從本週起套用（之前的週不變）；計劃還沒開始就直接改起始排法。"""
    anchor = anchored_plan(ctx)
    if not anchor:
        return
    days = sorted(set(run_days) | {long_day})
    this_monday = plan_mod.plan_start(ctx.today)
    base_rd, base_ld = plan_base_schedule(anchor)
    if this_monday <= anchor["start"]:
        st.session_state["plan_anchor"] = {**anchor, "base": {"run_days": days, "long_day": long_day}}
        return
    others = [c for c in anchor.get("schedules") or [] if plan_mod.plan_start(c["from"]) != this_monday]
    prev = effective_schedule({**anchor, "schedules": others, "base": {"run_days": base_rd, "long_day": base_ld}},
                              this_monday - timedelta(days=1))
    if (sorted(set(prev[0]) | {prev[1]}), prev[1]) != (days, long_day):
        others.append({"from": this_monday, "run_days": days, "long_day": long_day})
    st.session_state["plan_anchor"] = {
        **anchor, "base": {"run_days": base_rd, "long_day": base_ld},
        "schedules": sorted(others, key=lambda c: c["from"]),
    }


def on_schedule_widget_change(ctx: Ctx) -> None:
    rd, ld = list(st.session_state.get("run_days") or []), st.session_state.get("long_day", 6)
    if anchored_plan(ctx) is None:
        return
    if 3 <= len(set(rd) | {ld}) <= 6:
        st.session_state.pop("_sched_pending", None)
        apply_schedule_edit(ctx, rd, ld)
    else:
        st.session_state["_sched_pending"] = True  # 還在選（天數不對）：先不套用，也不要蓋掉畫面上的選擇


def render_schedule_changes(ctx: Ctx, anchor: dict, run_days: list[int], long_day: int) -> None:
    """固定計劃後變更跑步日：從指定那週起套用，之前的週維持原本排法（已過的課不會變成未跑）。"""
    names = analysis.WEEKDAY_NAMES
    fmt = lambda d: f"週{names[d]}"  # noqa: E731
    st.markdown("**從某週起變更跑步日**")
    base_rd, base_ld = plan_base_schedule(anchor)
    st.caption(
        "上面的跑步日是本週起的排法，直接改會從本週起套用、之前的週不受影響；要預先安排之後某週的變更，在這裡加一筆。"
        f"　計劃開始時：{'、'.join(fmt(d) for d in sorted(base_rd))}；長跑{fmt(base_ld)}"
    )
    changes = list(anchor.get("schedules") or [])
    for i, c in enumerate(changes):
        a, b = st.columns([4, 1])
        a.caption(f"{c['from']:%m/%d} 那週起：{'、'.join(fmt(d) for d in sorted(c['run_days']))}；長跑{fmt(c['long_day'])}")
        if b.button("刪除", key=f"del_sched_{i}"):
            st.session_state["plan_anchor"] = {**anchor, "schedules": changes[:i] + changes[i + 1:]}
            st.rerun()
    with st.form("schedule_change", border=False):
        c1, c2, c3 = st.columns([1.3, 3, 1.3])
        frm = c1.date_input("從這天所在的週起", value=plan_mod.plan_start(ctx.today) + timedelta(weeks=1))
        rd = c2.multiselect("新的跑步日", list(range(7)), default=run_days, format_func=fmt)
        ld = c3.selectbox("長跑日", list(range(7)), index=long_day, format_func=fmt)
        if st.form_submit_button("加入變更"):
            if not 3 <= len(set(rd) | {ld}) <= 6:
                st.error("請選擇 3–6 個跑步日。")
            else:
                new = [c for c in changes if plan_mod.plan_start(c["from"]) != plan_mod.plan_start(frm)]
                new.append({"from": plan_mod.plan_start(frm), "run_days": sorted(set(rd) | {ld}), "long_day": ld})
                st.session_state["plan_anchor"] = {**anchor, "schedules": sorted(new, key=lambda c: c["from"])}
                st.rerun()


def render_plan_anchor(ctx: Ctx, current_km: float, current_long: float) -> tuple[date | None, float, float, date | None]:
    """固定計劃起點：開始週、起始週跑量、起始長跑與 5K 測驗日存起來，週數與階段才不會每天重來。

    回傳 (開始週一或 None, 起始週跑量, 起始長跑, 測驗日或 None)；None 代表未固定（從本週一、以目前跑量計算）。
    配速仍依目前 VDOT（Daniels：依現有能力訓練）。
    """
    anchor = st.session_state.get("plan_anchor")
    if anchor and anchor["race"] != ctx.plan_key:
        st.info(f"已固定的是「{anchor['race']}」計劃；目前選的是「{ctx.plan_key}」，以下為未固定的新計劃。")
        anchor = None
    this_monday = plan_mod.plan_start(ctx.today)
    pending_test = (
        st.session_state.get("push_test_day")
        if st.session_state.get("test_in_plan") and ctx.source == "intervals.icu" else None
    )

    if anchor:
        if anchor.get("vdot") is None and (est := vdot_as_of(ctx, anchor["start"])) is not None:
            # 舊的固定計劃沒有記起始 VDOT：用開始那週以前的資料補上（可在下方修改）
            anchor = st.session_state["plan_anchor"] = {**anchor, "vdot": round(est, 1)}
        test_txt = f"、5K 測驗 {anchor['test_day']:%m/%d}" if anchor.get("test_day") else ""
        vdot_txt = f"、起始 VDOT {anchor['vdot']:.1f}" if anchor.get("vdot") is not None else ""
        st.success(
            f"📌 計劃已固定：從 **{anchor['start']:%Y/%m/%d}** 那週開始，起始週跑量 {anchor['km']:.1f} km、"
            f"長跑 {anchor['long_km']:.1f} km{vdot_txt}{test_txt}。週數、階段與跑量不再每天重算；配速仍依最新 VDOT 更新。"
        )
    else:
        st.warning(
            f"計劃尚未固定：目前從本週一（{this_monday:%m/%d}）以近期跑量 {current_km:.1f} km 起算，"
            "每天打開都會重新計算，週數與階段會一直往後移。確定要照這份計劃練，請在下方設定起點後按「固定計劃」。"
        )

    with st.expander("📌 設定計劃起點" if not anchor else "📌 調整計劃起點", expanded=not anchor):
        with st.form("plan_anchor_form", border=False):
            f1, f2 = st.columns(2)
            start_in = f1.date_input(
                "第 1 週", value=anchor["start"] if anchor else this_monday,
                help="計劃第一堂課所在的那一週；選該週任一天都會自動對齊到週一",
            )
            test_in = f2.date_input(
                "5K 測驗日（可留空）", value=(anchor or {}).get("test_day") if anchor else pending_test,
                help="測驗日會固定在計劃裡，日期過了也會保留",
            )
            f3, f4 = st.columns(2)
            km_in = f3.number_input(
                "起始週跑量 km", 5.0, 200.0, float(anchor["km"] if anchor else round(current_km, 1)), step=0.5,
                help="第 1 週的週跑量；之後每週依原則遞增",
            )
            long_in = f4.number_input(
                "起始長跑 km", 3.0, 45.0, float(anchor["long_km"] if anchor else round(current_long, 1)), step=0.5,
                help="開始計劃前最近跑過的最長距離",
            )
            start_vdot = (anchor or {}).get("vdot")
            if start_vdot is None:
                start_vdot = vdot_as_of(ctx, plan_mod.plan_start(start_in))
            vdot_in = st.number_input(
                "起始 VDOT", 20.0, 85.0, float(round(start_vdot if start_vdot is not None else ctx.vdot, 1)), step=0.1,
                help="計劃開始時的 VDOT，用來評估整份計劃的目標可行性；預設依開始那週以前的資料推估",
            )
            if st.form_submit_button("固定計劃" if not anchor else "儲存", type="primary"):
                kept = {k: anchor[k] for k in ("adjust", "schedules", "base") if anchor and k in anchor}
                if not anchor:  # 剛固定：目前的跑步日就是計劃開始時的排法
                    kept["base"] = {
                        "run_days": sorted(set(st.session_state.get("run_days") or []) | {st.session_state.get("long_day", 6)}),
                        "long_day": st.session_state.get("long_day", 6),
                    }
                st.session_state["plan_anchor"] = {
                    **kept,
                    "race": ctx.plan_key, "start": plan_mod.plan_start(start_in),
                    "km": round(float(km_in), 1), "long_km": round(float(long_in), 1), "test_day": test_in,
                    "vdot": round(float(vdot_in), 1),
                }
                st.rerun()
        if anchor:
            st.caption("修改「第 1 週」、起始週跑量或起始長跑，等於重新排整份計劃：已經結束的週也會跟著重算。其他欄位不會動到已結束的週。")
        if anchor and st.button("取消固定（回到每天重新計算）"):
            st.session_state["plan_anchor"] = st.session_state["plan_frozen"] = None
            st.rerun()

    if anchor:
        return anchor["start"], anchor["km"], anchor["long_km"], anchor.get("test_day")
    return None, current_km, current_long, pending_test
