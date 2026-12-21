"""「裝備」分頁：跑鞋清單與累計里程、跑完記錄這次穿哪雙、各雙鞋的配速比較。

整個分頁是一個 fragment：新增鞋子、選鞋子時只重畫這個分頁，不會整頁重新載入。
"""

from __future__ import annotations

from datetime import timedelta

import pandas as pd
import streamlit as st
from streamlit.errors import StreamlitAPIException

from marathon_coach import gear as gear_mod
from marathon_coach import plan as plan_mod
from marathon_coach.vdot import format_pace

from . import prefs
from .context import Ctx
from .data import md_text

RECENT_MAX = 10  # 一次最多列出幾筆最近的跑步
CARDS_PER_ROW = 4


def _save(ctx: Ctx, gear: dict) -> None:
    prefs.set_gear(ctx.source, gear_mod.compact(gear, ctx.today))
    ctx.persist()
    try:
        st.rerun(scope="fragment")  # 只重畫裝備分頁；整頁重跑會重新算一次預測與課表，畫面會閃一下
    except StreamlitAPIException:  # 不是在 fragment 的局部重跑裡（例如整頁重跑時）
        st.rerun()


def _render_edit(ctx: Ctx, gear: dict, shoe: dict, logged_km: float) -> None:
    """一雙鞋自己的編輯視窗：改名、修正里程、退役、刪除。"""
    sid = shoe["id"]
    # key 帶著存檔裡的內容：存檔後（或刪掉再新增、id 被沿用時）欄位會照存檔重新建立，不會留著上一次打的字
    tag = f"{sid}_{shoe['name']}_{shoe['base_km']}_{shoe['retired']}"
    with st.popover("✏️ 編輯"):
        new_name = st.text_input("名稱", value=shoe["name"], max_chars=gear_mod.NAME_MAX, key=f"gear_edit_name_{tag}")
        new_base = st.number_input(
            "逐筆紀錄以外的里程 km", min_value=0.0, max_value=gear_mod.MAX_BASE_KM, value=float(shoe["base_km"]), step=10.0,
            key=f"gear_edit_base_{tag}",
            help=f"開始記錄前已跑的里程，加上超過 {gear_mod.LOG_KEEP_DAYS} 天、已經結算的舊紀錄。"
                 f"累計里程 = 這個數字 + 近 {gear_mod.LOG_KEEP_DAYS} 天逐筆記錄的 {logged_km:.1f} km。里程不對時改這裡。",
        )
        retired = st.checkbox("已退役（不再出現在選單裡，里程保留）", value=shoe["retired"], key=f"gear_edit_retired_{tag}")
        if st.button("儲存修改", key=f"gear_edit_save_{sid}", type="primary"):
            try:
                _save(ctx, gear_mod.update_shoe(gear, sid, name=new_name, base_km=new_base, retired=retired))
            except ValueError as e:
                st.error(md_text(e))  # 訊息裡帶著使用者輸入的鞋名
        st.divider()
        sure = st.checkbox("我確定要刪除這雙鞋和它的紀錄", key=f"gear_delete_sure_{tag}")
        if st.button("刪除這雙鞋", key=f"gear_delete_{sid}", disabled=not sure):
            _save(ctx, gear_mod.remove_shoe(gear, sid))


def _render_cards(ctx: Ctx, gear: dict) -> None:
    """每雙鞋一張卡片：累計里程、進度條、提醒，以及這雙鞋的編輯按鈕。已退役的收在下面。"""
    total = gear_mod.totals(gear)
    active = [s for s in gear["shoes"] if not s["retired"]]
    for start in range(0, len(active), CARDS_PER_ROW):
        for col, shoe in zip(st.columns(CARDS_PER_ROW), active[start:start + CARDS_PER_ROW]):
            km = total[shoe["id"]]
            with col, st.container(border=True):
                st.metric(md_text(shoe["name"]), f"{km:.0f} km")
                st.progress(min(km / gear_mod.REPLACE_KM, 1.0))
                if note := gear_mod.wear_note(km):
                    st.caption(f"⚠️ {note}")
                _render_edit(ctx, gear, shoe, km - shoe["base_km"])
    retired = [s for s in gear["shoes"] if s["retired"]]
    if retired:
        with st.expander(f"已退役的鞋（{len(retired)} 雙）"):
            for shoe in retired:
                c1, c2 = st.columns([3, 1])
                c1.markdown(f"{md_text(shoe['name'])}　{total[shoe['id']]:.0f} km")
                with c2:
                    _render_edit(ctx, gear, shoe, total[shoe["id"]] - shoe["base_km"])


def _render_recent_runs(ctx: Ctx, gear: dict) -> None:
    """最近的跑步各穿哪雙鞋：選了就記錄，里程馬上加上去。"""
    since = pd.Timestamp(ctx.today - timedelta(days=gear_mod.RECENT_DAYS))
    recent = ctx.runs[ctx.runs["date"] >= since].sort_values("date", ascending=False).head(RECENT_MAX)
    st.markdown("**② 這次穿哪雙？**")
    if recent.empty:
        st.caption(f"近 {gear_mod.RECENT_DAYS} 天沒有跑步紀錄。")
        return
    names = {s["id"]: s["name"] for s in gear["shoes"]}
    active = [s["id"] for s in gear["shoes"] if not s["retired"]]
    missing = sum(gear_mod.shoe_of(gear, r.id) is None for r in recent.itertuples())
    if missing:
        st.caption(f"有 {missing} 筆跑步還沒記錄鞋子。選好就會自動存檔。")
    for run in recent.itertuples():
        current = gear_mod.shoe_of(gear, run.id)
        options = [None, *active] + ([current] if current and current not in active else [])  # 已退役但這次有穿的鞋也要列出
        c1, c2 = st.columns([3, 2])
        day = run.date.date()
        label = f"{day:%m/%d}（{plan_mod.WEEKDAYS[day.weekday()]}）{run.name or run.type} {run.distance_km:.1f} km"
        c1.markdown(f"{'✅' if current else '▫️'} {md_text(label)}")
        # key 帶著目前存的值：別的裝置改過、或鞋子被刪掉時，元件會照存檔重新建立，不會拿舊畫面的選擇蓋回去
        picked = c2.selectbox(
            f"{md_text(label)} 的鞋子", options, index=options.index(current), format_func=lambda i: names[i] if i else "—（未記錄）",
            key=f"gear_run_{run.id}_{current or 'none'}", label_visibility="collapsed",
        )
        if picked != current:
            _save(ctx, gear_mod.assign(gear, run.id, picked, float(run.distance_km), day))


def _render_stats(ctx: Ctx, gear: dict) -> None:
    stats = gear_mod.shoe_stats(gear, ctx.runs)
    days = gear_mod.LOG_KEEP_DAYS
    table = pd.DataFrame({
        "鞋子": stats["name"],
        "累計里程 km": stats["total_km"].round(1),
        f"近 {days} 天次數": stats["recent_runs"],
        f"近 {days} 天 km": stats["recent_km"].round(1),
        "平均配速": [format_pace(p) if pd.notna(p) else "—" for p in stats["pace_s_per_km"]],
        "平均心率": [f"{h:.0f}" if pd.notna(h) else "—" for h in stats["avg_hr"]],
        "最後一次穿": [f"{d:%Y-%m-%d}" if d else "—" for d in stats["last_day"]],
        "狀態": ["已退役" if r else "使用中" for r in stats["retired"]],
    })
    st.markdown("**③ 各雙鞋的紀錄**")
    st.dataframe(table, hide_index=True, width="stretch")
    st.caption(
        f"平均配速與心率只看近 {days} 天有記錄鞋子的跑步。不同的鞋通常穿去跑不同的課（長跑、間歇…），"
        "配速差不一定是鞋子造成的；比較「差不多的心率下，哪一雙配速比較快」會比較準。"
    )


def _render_add(ctx: Ctx, gear: dict) -> None:
    # 大多數人不只一雙鞋：有兩雙之前直接把表單攤開，方便一雙接一雙加；之後收進折疊區塊
    few = len(gear["shoes"]) < 2
    box = st.container() if few else st.expander("➕ 新增鞋子")
    with box:
        with st.form("gear_add", clear_on_submit=True, border=False):
            c1, c2 = st.columns([3, 2])
            name = c1.text_input("鞋子名稱", max_chars=gear_mod.NAME_MAX, placeholder="例如：品牌 型號")
            base = c2.number_input("已經跑了幾公里", min_value=0.0, max_value=gear_mod.MAX_BASE_KM, value=0.0, step=10.0,
                                   help="開始在這裡記錄之前，這雙鞋已經跑的里程；新鞋填 0。")
            if st.form_submit_button("新增鞋子"):
                try:
                    _save(ctx, gear_mod.add_shoe(gear, name, base))
                except ValueError as e:
                    st.error(md_text(e))  # 訊息裡帶著使用者輸入的鞋名


@st.fragment
def render_gear(ctx: Ctx) -> None:
    stored = prefs.gear(ctx.source)
    gear = gear_mod.compact(stored, ctx.today)
    if gear is not stored:  # 有舊紀錄結算進鞋子的里程：下一次存檔時一起寫回去
        prefs.set_gear(ctx.source, gear)
    st.subheader("👟 跑鞋里程")
    if ctx.source != prefs.SOURCES[0]:
        st.caption("目前是模擬資料：可以試用，但這裡的鞋子與紀錄只留在這次連線，不會存檔。")
    # 版面由上到下：① 我的跑鞋（清單、新增、管理）→ ② 這次穿哪雙 → ③ 各雙鞋的紀錄，各自一個區塊
    with st.container(border=True):
        st.markdown("**① 我的跑鞋**")
        if not gear["shoes"]:
            st.info("還沒有鞋子。先在這裡新增你的跑鞋（有幾雙就加幾雙），之後每次跑完到下方選「這次穿哪雙」，就會自動累計每雙鞋的里程。")
        else:
            _render_cards(ctx, gear)
        _render_add(ctx, gear)
        st.caption(
            f"一般跑鞋的緩震大約在 {gear_mod.WARN_KM:.0f}–{gear_mod.REPLACE_KM:.0f} km 之間明顯退化（依鞋款、體重與路面而異），"
            "進度條以這個範圍的上限為滿格。"
        )
    with st.container(border=True):
        if gear["shoes"]:
            _render_recent_runs(ctx, gear)
        else:
            st.markdown("**② 這次穿哪雙？**")
            st.caption("新增鞋子後，這裡會列出最近的跑步讓你選。")
    if gear["shoes"]:
        with st.container(border=True):
            _render_stats(ctx, gear)
