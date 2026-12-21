"""資料載入：從 intervals.icu（或模擬資料）取得活動並分析，結果以 st.cache_data 快取。"""

from __future__ import annotations

import hashlib
import re
from datetime import date

import pandas as pd
import streamlit as st

from marathon_coach import analysis, demo
from marathon_coach.intervals import IntervalsClient, IntervalsError, safe_streams

HISTORY_WEEKS = 16
CACHE_MAX_ENTRIES = 32  # 每種快取最多保留幾組結果，避免多人或反覆調整設定時記憶體一直長大
DEFAULT_HR_REST = 60.0
VDOT_SOURCES = ["全力區段", "心率推估", "兩者平均"]

HR_METHODS = ["活動摘要（同 Garmin／RQ）", "逐秒資料（扣除熱身與停頓）"]


def _analyse(runs, fetch, wellness, hr_max, hr_rest, min_hr_frac, hr_method=HR_METHODS[0]):
    hr_max = hr_max or analysis.observed_max_hr(runs)
    hr_rest = hr_rest or analysis.resting_hr_from_wellness(wellness) or DEFAULT_HR_REST
    efforts = analysis.compute_efforts(runs, fetch, hr_max, min_hr_frac)
    if not hr_max:
        hr_vdot = pd.DataFrame(columns=analysis.HR_VDOT_COLUMNS)
    elif hr_method == HR_METHODS[0]:
        hr_vdot = analysis.compute_hr_vdot_summary(runs, hr_max, hr_rest)
    else:
        hr_vdot = analysis.compute_hr_vdot(runs, fetch, hr_max, hr_rest)
    return efforts, hr_vdot, hr_max, hr_rest


STREAM_RUN_TYPES = analysis.EFFORT_RUN_TYPES | analysis.HR_VDOT_RUN_TYPES


_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()<>#+!|~$:-])")


def md_text(text) -> str:
    """把來自 API 的文字（活動名稱）放進 Markdown 前先跳脫，避免被當成連結或圖片顯示。"""
    return _MD_SPECIAL.sub(r"\\\1", str(text))


@st.cache_resource
def _refresh_counters() -> dict[str, int]:
    return {}


def _user_key(api_key: str, athlete_id: str) -> str:
    return hashlib.sha256(f"{athlete_id}:{api_key}".encode()).hexdigest()


def refresh_token(api_key: str, athlete_id: str) -> int:
    """這個使用者按過幾次「重新抓取資料」。當成快取的 key 之一：按一次，這個人所有裝置都會重新下載，其他人的快取不受影響。"""
    return _refresh_counters().get(_user_key(api_key, athlete_id), 0)


def forget_user(api_key: str, athlete_id: str) -> None:
    """多人模式訪客按「登出」：刪掉伺服器上這個人的逐秒資料，並清空記憶體快取（裡面有他的活動與健康資料）。

    st.cache_data 沒辦法只清單一使用者，所以整個清掉；其他人只是下次載入時重新下載一次。
    """
    try:
        IntervalsClient(api_key, athlete_id).clear_stream_cache()
    except (IntervalsError, ValueError):  # Athlete ID 格式不正確時從來沒寫過快取
        pass
    st.cache_data.clear()


def refresh(api_key: str, athlete_id: str) -> None:
    counters = _refresh_counters()
    if len(counters) >= 1000:  # 公開部署時不讓這張表無限長大；清掉只會讓大家多重新下載一次
        counters.clear()
    key = _user_key(api_key, athlete_id)
    counters[key] = counters.get(key, 0) + 1


@st.cache_data(ttl=3600, max_entries=CACHE_MAX_ENTRIES, show_spinner=False)
def fetch_lists(api_key: str, athlete_id: str, oldest: date, newest: date, refresh_n: int = 0):
    client = IntervalsClient(api_key, athlete_id)
    activities = client.activities(oldest, newest)
    try:
        wellness = client.wellness(oldest, newest)
    except IntervalsError:
        wellness = []
    return activities, wellness


def prefetch_streams(api_key: str, athlete_id: str, runs: pd.DataFrame) -> None:
    """下載尚未快取的逐秒資料，並顯示進度條（已下載過的會直接略過）。"""
    client = IntervalsClient(api_key, athlete_id)
    failed_ids = st.session_state.setdefault("_failed_streams", set())  # 失敗的活動本次連線不再重試
    todo = [
        r for r in runs[runs["type"].isin(STREAM_RUN_TYPES)].itertuples()
        if r.id not in failed_ids and not client.has_cached_streams(r.id)
    ]
    if not todo:
        return
    bar = st.progress(0.0, text=f"下載逐秒資料 0/{len(todo)}…")
    failed = 0
    for i, run in enumerate(todo, 1):
        try:
            client.streams(run.id)
        except IntervalsError:
            failed += 1
            failed_ids.add(run.id)
        bar.progress(i / len(todo), text=f"下載逐秒資料 {i}/{len(todo)}：{run.date:%m/%d} {md_text(run.name)}")
    bar.empty()
    if failed:
        st.toast(f"{failed} 筆活動的逐秒資料無法下載，已略過")


@st.cache_data(ttl=3600, max_entries=CACHE_MAX_ENTRIES, show_spinner="分析訓練資料…")
def analyse_intervals(api_key: str, athlete_id: str, oldest: date, newest: date, hr_max, hr_rest, min_hr_frac: float, hr_method: str,
                      refresh_n: int = 0):
    activities, wellness = fetch_lists(api_key, athlete_id, oldest, newest, refresh_n)
    runs = analysis.runs_dataframe(activities)
    client = IntervalsClient(api_key, athlete_id)
    fetch = lambda aid: safe_streams(client, aid)  # noqa: E731
    log = analysis.classify_activities(activities)
    return (runs, log, wellness, *_analyse(runs, fetch, wellness, hr_max, hr_rest, min_hr_frac, hr_method))


@st.cache_data(ttl=3600, max_entries=CACHE_MAX_ENTRIES, show_spinner="核對資料…")
def verify_intervals(api_key: str, athlete_id: str, oldest: date, newest: date, since: date, refresh_n: int = 0):
    activities, _ = fetch_lists(api_key, athlete_id, oldest, newest, refresh_n)
    client = IntervalsClient(api_key, athlete_id)
    return analysis.verify_runs(analysis.runs_dataframe(activities), lambda aid: safe_streams(client, aid), since)


def load_intervals(api_key: str, athlete_id: str, oldest: date, newest: date, hr_max, hr_rest, min_hr_frac: float, hr_method: str):
    refresh_n = refresh_token(api_key, athlete_id)
    with st.spinner("從 intervals.icu 取得活動清單…"):
        activities, _ = fetch_lists(api_key, athlete_id, oldest, newest, refresh_n)
    prefetch_streams(api_key, athlete_id, analysis.runs_dataframe(activities))
    return analyse_intervals(api_key, athlete_id, oldest, newest, hr_max, hr_rest, min_hr_frac, hr_method, refresh_n)


@st.cache_data(max_entries=CACHE_MAX_ENTRIES, show_spinner="產生模擬資料…")
def load_demo(today: date, hr_max, hr_rest, min_hr_frac: float, hr_method: str):
    activities, streams, wellness = demo.generate(today, HISTORY_WEEKS)
    runs = analysis.runs_dataframe(activities)
    log = analysis.classify_activities(activities)
    return (runs, log, wellness, *_analyse(runs, streams.__getitem__, wellness, hr_max or demo.HR_MAX, hr_rest, min_hr_frac, hr_method))


@st.cache_data(ttl=3600, max_entries=CACHE_MAX_ENTRIES, show_spinner="分析長跑心率漂移…")
def long_run_decoupling(source: str, api_key: str, athlete_id: str, today: date, run_ids: tuple[str, ...],
                        refresh_n: int = 0) -> dict[str, float]:
    """近期長跑的有氧脫鉤（%），{活動 ID: 數值}；沒有逐秒資料或心率的活動略過。

    intervals.icu 的逐秒資料在載入時已下載並快取在磁碟上，這裡不會重新下載。
    """
    if source == "intervals.icu":
        client = IntervalsClient(api_key, athlete_id)
        fetch = lambda aid: safe_streams(client, aid)  # noqa: E731
    else:
        streams = demo.generate(today, HISTORY_WEEKS)[1]
        fetch = lambda aid: streams.get(aid, {})  # noqa: E731
    out = {}
    for aid in run_ids:
        if (pct := analysis.aerobic_decoupling(fetch(aid))) is not None:
            out[aid] = pct
    return out
