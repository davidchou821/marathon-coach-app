"""非比賽目標的進度評估（goals.py）。"""

from datetime import date, timedelta

import pytest

from marathon_coach import goals
from marathon_coach.vdot import time_from_vdot

TODAY = date(2026, 12, 3)


def series(start: float, per_week: float, weeks: int = 8) -> list[tuple[date, float]]:
    return [(TODAY - timedelta(weeks=weeks - i), start + per_week * i) for i in range(weeks + 1)]


def test_parse_time_goal():
    assert goals.parse_time_goal("25:00", "5K") == 1500
    assert goals.parse_time_goal(" 52：30 ", "10K") == 3150
    assert goals.parse_time_goal("1:05:00", "10K") == 3900
    assert goals.parse_time_goal("24", "5K") == 24 * 60  # 只打分鐘
    for bad in ("5:00", "3:00:00", "abc", ""):
        with pytest.raises(ValueError):
            goals.parse_time_goal(bad, "5K")


def test_vo2max_progress_verdicts():
    on_track = goals.vo2max_progress(50, 52, series(48, 0.25), weeks_left=12, from_watch=True)
    assert on_track.level == "success" and on_track.target == 52 and "達標" in on_track.verdict
    short = goals.vo2max_progress(50, 56, series(49.2, 0.1), weeks_left=8, from_watch=True)
    assert short.level == "warning" and any("偏快" in text for _, text in short.factors)
    flat = goals.vo2max_progress(50, 52, series(50.8, -0.1), weeks_left=8, from_watch=False)
    assert flat.level == "error" and "VDOT" in flat.metrics[0].label
    reached = goals.vo2max_progress(53, 52, [], weeks_left=8, from_watch=True)
    assert reached.level == "success" and reached.metrics[1].delta == "已達標"
    unknown = goals.vo2max_progress(50, 52, series(50, 0.3)[:2], weeks_left=8, from_watch=True)
    assert unknown.level == "warning" and unknown.metrics[2].value == "—"
    # 手錶數值偶爾跳動：不能把短期的大跳動整段外推
    jumpy = goals.vo2max_progress(50, 70, series(40, 1.25), weeks_left=10, from_watch=True)
    assert float(jumpy.metrics[2].value) == pytest.approx(50 + goals.VO2_MAX_RATE * 10)


def test_speed_progress():
    goal = time_from_vdot(50, 5000)
    ahead = goals.speed_progress("5K", goal, 51, series(50, 0.1), weeks_left=8)
    assert ahead.level == "success" and ahead.target == pytest.approx(50, abs=0.01)
    closing = goals.speed_progress("5K", goal, 48, series(46.4, 0.2), weeks_left=12)
    assert closing.level == "success" and "趨勢" in closing.verdict
    short = goals.speed_progress("5K", goal, 45, series(44.2, 0.1), weeks_left=6)
    assert short.level == "warning" and any("比較實際的目標" in a for a in short.actions)
    stalled = goals.speed_progress("10K", time_from_vdot(50, 10000), 45, series(45.8, -0.1), weeks_left=6)
    assert stalled.level == "error"


def test_base_and_health_progress():
    assert goals.base_progress(50, 49, 18, 16, None, 8).verdict == "週跑量已達標"
    building = goals.base_progress(50, 35, 12, 16, 0.95, 8)
    assert building.level == "success" and building.target == 50
    assert goals.base_progress(50, 35, 12, 16, 0.6, 8).level == "warning"
    assert any("加太快" in text for _, text in goals.base_progress(50, 35, 12, 16, 1.3, 8).factors)

    assert goals.health_progress(200, 4, 50, 51, -5).level == "success"
    low = goals.health_progress(90, 2, None, None, None)
    assert low.level == "warning" and "多一點" in low.verdict and low.metrics[2].value == "—"
    tired = goals.health_progress(200, 4, 58, 50, -35)
    assert tired.verdict == "留意恢復" and sum(not ok for ok, _ in tired.factors) == 2
