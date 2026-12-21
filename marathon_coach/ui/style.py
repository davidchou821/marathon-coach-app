"""頁面樣式。手機版面：縮小標題與留白、數字卡片兩兩一排；課表卡片樣式（深淺色主題都適用）。"""

import streamlit as st

CSS = """
<style>
.mc-wo {border: 1px solid rgba(128,128,128,.28); border-radius: .6rem; padding: .55rem .75rem; margin: .35rem 0;}
.mc-wo.today {border-left: 4px solid #ff4b4b; background: rgba(255,75,75,.07);}
.mc-wo.past {opacity: .5;}
.mc-top {display: flex; align-items: center; gap: .5rem; font-size: .85rem; opacity: .8;}
.mc-top .mc-km {margin-left: auto; font-weight: 600; opacity: 1;}
.mc-done {font-size: .78rem; opacity: 1;}
.mc-fb {font-size: .8rem; margin-top: .35rem; padding-top: .3rem; border-top: 1px dashed rgba(128,128,128,.3); line-height: 1.55;}
.mc-badge {background: #ff4b4b; color: #fff; border-radius: .6rem; padding: 0 .45rem; font-size: .75rem;}
.mc-title {font-weight: 600; margin-top: .15rem; display: flex; align-items: center; gap: .4rem;}
.mc-kind {color: #fff; border-radius: .3rem; padding: 0 .35rem; font-size: .72rem; font-weight: 700;}
.mc-desc {font-size: .82rem; opacity: .72; margin-top: .2rem; line-height: 1.45;}
@media (max-width: 640px) {
  [data-testid="stMainBlockContainer"], .block-container {padding: 2.75rem .9rem 3rem !important;}
  h1 {font-size: 1.65rem !important;}
  h2 {font-size: 1.3rem !important;}
  h3 {font-size: 1.1rem !important;}
  [data-testid="stHorizontalBlock"]:has([data-testid="stMetric"]) {flex-wrap: wrap !important; row-gap: .6rem !important;}
  [data-testid="stHorizontalBlock"]:has([data-testid="stMetric"]) > div {
    flex: 1 1 calc(50% - 1rem) !important; min-width: calc(50% - 1rem) !important; width: calc(50% - 1rem) !important;
  }
  [data-testid="stMetricValue"] {font-size: 1.45rem !important;}
  [data-testid="stMetricLabel"] p {font-size: .8rem !important;}
  [data-testid="stExpander"] summary p {font-size: .9rem !important;}
}
</style>
"""


def apply() -> None:
    st.markdown(CSS, unsafe_allow_html=True)
