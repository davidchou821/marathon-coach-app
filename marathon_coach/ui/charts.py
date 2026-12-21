"""圖表共用樣式：配色、線條／長條規格與滑鼠提示，讓 app 裡每張圖看起來是同一套。

配色依 dataviz 原則挑選並跑過驗證（色盲可分辨、對比足夠）：
- 類別色（不同指標）固定依序使用 SERIES 的前三個顏色，不循環、不依排名換色。
- 有先後順序的類別（訓練階段）用單一藍色由淺到深（PHASE）。
- 參考線（目標、0 線）用中性灰黑，不用類別色或紅綠燈色。
- 狀態色（好／注意／危險）只用在真的代表好壞的地方，而且一定搭配文字。
淺色與深色模式各有一組顏色，依 Streamlit 目前的主題挑選。
"""

from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

_LIGHT = {
    "series": ["#2a78d6", "#eb6834", "#1baf7a"],  # 藍、橘、青
    "phase": ["#86b6ef", "#5598e7", "#2a78d6", "#1c5cab", "#0d366b"],  # 基礎 → 比賽週，由淺到深
    "ink": "#0b0b0b",
    "ink2": "#52514e",
    "muted": "#898781",
    "grid": "#e1e0d9",
    "axis": "#c3c2b7",
    "surface": "#fcfcfb",
    "good": "#0ca30c",
    "warning": "#fab219",
    "critical": "#d03b3b",
    "neutral": "#898781",
}
_DARK = {
    "series": ["#3987e5", "#d95926", "#199e70"],
    "phase": ["#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95"],
    "ink": "#f0efec",
    "ink2": "#c3c2b7",
    "muted": "#898781",
    "grid": "#2c2c2a",
    "axis": "#383835",
    "surface": "#1a1a19",
    "good": "#0ca30c",
    "warning": "#fab219",
    "critical": "#d03b3b",
    "neutral": "#898781",
}

PHASES = ["基礎期", "強化期", "巔峰期", "減量期", "比賽週"]
FONT = 'system-ui, -apple-system, "Segoe UI", "PingFang TC", "Noto Sans TC", sans-serif'
POINT_SIZE = 50  # 面積 px²，約直徑 8px


def palette() -> dict:
    """目前主題的配色；讀不到主題（測試、舊版 Streamlit）時用淺色。"""
    try:
        dark = st.context.theme.type == "dark"
    except Exception:  # noqa: BLE001 — 主題資訊只影響配色，任何錯誤都退回淺色
        dark = False
    return _DARK if dark else _LIGHT


_TOUCH_UA = ("mobi", "android", "iphone", "ipad", "ipod")


def crosshair_enabled() -> bool:
    """整張圖的滑鼠對齊線只在電腦上開。

    手機沒有「滑鼠移開」：手指捲動頁面經過圖表就會觸發提示，捲走後提示卡在畫面上不會消失。
    手機上改為只有點到資料點才顯示提示，點圖上其他地方就會收起來。
    """
    try:
        ua = (st.context.headers.get("User-Agent") or "").lower()
    except Exception:  # noqa: BLE001 — 讀不到（測試環境）就當作電腦
        return True
    return not any(t in ua for t in _TOUCH_UA)


def phase_color(legend: bool = True) -> alt.Color:
    p = palette()
    return alt.Color(
        "階段:N",
        scale=alt.Scale(domain=PHASES + ["維持期"], range=p["phase"] + [p["phase"][1]]),  # 維持期（維持健康）：沒有週期，用中間的顏色
        legend=alt.Legend(orient="bottom", title=None, columns=5, symbolType="square") if legend else None,
    )


def series_color(field: str, domain: list[str], orient: str = "bottom") -> alt.Color:
    """2 個以上的指標：固定依序取類別色，圖例放下方。"""
    return alt.Color(
        field, scale=alt.Scale(domain=domain, range=palette()["series"][: len(domain)]),
        legend=alt.Legend(orient=orient, title=None, symbolType="stroke", symbolStrokeWidth=2),
    )


def bar(chart: alt.Chart, **kw) -> alt.Chart:
    """長條：頂端 4px 圓角、底部平；不要外框。"""
    return chart.mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, **kw)


def band_x(field: str, title: str | None = None, **axis) -> alt.X:
    """長條的 x 軸：留空隙讓長條不擠在一起（長條間至少 2px）。"""
    return alt.X(field, title=title, sort=None, scale=alt.Scale(paddingInner=0.4, paddingOuter=0.2),
                 axis=alt.Axis(labelAngle=0, **axis))


def line(chart: alt.Chart, points: bool = False, **kw) -> alt.Chart:
    """2px 圓角線；需要時加上 8px 的點，外圈一圈底色讓交叉處看得清楚。"""
    p = palette()
    point = {"filled": True, "size": POINT_SIZE, "stroke": p["surface"], "strokeWidth": 2} if points else False
    return chart.mark_line(strokeWidth=2, strokeCap="round", strokeJoin="round", point=point, **kw)


def hover_rule(data: pd.DataFrame, x: alt.X, tooltip: list, name: str = "hover") -> list[alt.Chart]:
    """滑鼠移到圖上任何位置時，對齊最近的日期畫一條直線並顯示該日所有數值。

    `data` 每個 x 值一列（寬表），tooltip 列出要顯示的欄位。手機上不加（見 crosshair_enabled），回傳空清單。
    """
    if not crosshair_enabled():
        return []
    p = palette()
    sel = alt.selection_point(name=name, nearest=True, on="pointerover", fields=[x.shorthand.split(":")[0]], empty=False, clear="pointerout")
    base = alt.Chart(data).encode(x=x)
    hit = base.mark_rule(strokeWidth=24, opacity=0).encode(tooltip=tooltip).add_params(sel)
    rule = base.mark_rule(color=p["muted"], strokeWidth=1).encode(
        opacity=alt.condition(sel, alt.value(1), alt.value(0))
    )
    return [hit, rule]


def ref_rule(y: float, label: str | None = None, dash: bool = True) -> alt.LayerChart:
    """水平參考線（0 線、目標），中性色，必要時在右端加文字。"""
    p = palette()
    df = pd.DataFrame({"y": [y], "label": [label or ""]})
    rule = alt.Chart(df).mark_rule(color=p["ink2"], strokeWidth=1, strokeDash=[4, 4] if dash else []).encode(y="y:Q")
    if not label:
        return alt.layer(rule)
    text = alt.Chart(df).mark_text(align="right", baseline="bottom", dx=-2, dy=-3, color=p["ink2"], fontSize=11).encode(
        y="y:Q", x=alt.value("width"), text="label:N",
    )
    return alt.layer(rule, text)


def style(chart, height: int | None = None) -> alt.TopLevelMixin:
    """統一的外觀：細格線、淡色軸、系統字型、透明背景（跟著 Streamlit 的底色）。上下拼接的圖各自設好高度，height 傳 None。"""
    p = palette()
    if height is not None:
        chart = chart.properties(height=height)
    return (
        chart
        .configure(background="transparent", font=FONT)
        .configure_view(stroke=None)
        .configure_axis(
            gridColor=p["grid"], gridWidth=1, domainColor=p["axis"], tickColor=p["axis"], tickSize=4,
            labelColor=p["muted"], titleColor=p["ink2"], labelFontSize=11, titleFontSize=11, titleFontWeight="normal",
            labelPadding=4,
        )
        .configure_axisX(grid=False)
        .configure_legend(labelColor=p["ink2"], labelFontSize=12, symbolSize=120, padding=4, offset=8)
    )


def legend_line(field_value: str, color: str) -> alt.Color:
    """單一條疊加線（例如長跑、實際跑量）也要出現在圖例裡，跟長條的圖例並排。"""
    return alt.Color("圖例:N", scale=alt.Scale(domain=[field_value], range=[color]),
                     legend=alt.Legend(orient="bottom", title=None, symbolType="stroke", symbolStrokeWidth=2))


def show(chart, height: int | None = None) -> None:
    st.altair_chart(style(chart, height), width="stretch", theme=None)
