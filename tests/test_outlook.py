from datetime import date, timedelta

import pytest

from marathon_coach import outlook
from marathon_coach.vdot import HALF_MARATHON_M, MARATHON_M, time_from_vdot

TODAY = date(2026, 11, 14)
STATS = dict(weekly_km=45.0, mean_pace_s_per_km=360.0, longest_km=20.0)


def history(start_vdot, per_week, weeks=8):
    return [(TODAY - timedelta(weeks=weeks - i), start_vdot + per_week * i) for i in range(weeks + 1)]


def test_observed_rate():
    assert outlook.observed_rate(history(45, 0.2)) == pytest.approx((0.2, 8.0))
    assert outlook.observed_rate(history(45, 0.2, weeks=2)) is None  # 太短
    assert outlook.observed_rate([]) is None


def test_adherence_uses_recent_weeks_and_caps():
    assert outlook.adherence([]) is None
    assert outlook.adherence([(30, 0), (30, 30), (30, 30), (30, 30), (30, 30)]) == pytest.approx(1.0)
    assert outlook.adherence([(30, 15), (30, 15)]) == pytest.approx(0.5)
    assert outlook.adherence([(30, 60)]) == pytest.approx(1.1)


def test_race_day_training_mixes_actual_plan_and_current():
    km, longest = outlook.race_day_training([(30, 14)] * 4, [(40, 18)] * 4, 1.0, 20, 12)
    assert km == pytest.approx(35) and longest == 18
    km_low, long_low = outlook.race_day_training([(30, 14)] * 4, [(40, 18)] * 4, 0.6, 20, 12)
    assert km_low == pytest.approx((120 + 4 * 24) / 8) and long_low == 14  # 未來的週依執行率打折
    km_short, long_short = outlook.race_day_training([], [(40, 18)] * 2, 1.0, 20, 22)
    assert km_short == pytest.approx((80 + 6 * 20) / 8) and long_short == 22  # 不足 8 週以現況補


def test_ready_runner_is_likely_and_gets_stretch_goal():
    goal = time_from_vdot(48, HALF_MARATHON_M)
    o = outlook.forecast("半馬", goal, 51, 8, history=history(49.4, 0.2), **STATS)
    assert o.verdict == "很有機會" and o.level == "success" and o.probability > 0.9
    assert o.t_proj < goal and o.t_fast < o.t_proj < o.t_slow
    assert o.suggested_goal_s and o.suggested_goal_s < goal
    assert o.factors[0][0]


def test_far_goal_is_unlikely_and_suggests_realistic_goal():
    goal = time_from_vdot(55, HALF_MARATHON_M)
    o = outlook.forecast("半馬", goal, 45, 8, history=history(44.2, 0.1), **STATS)
    assert o.level == "error" and o.probability < 0.1
    assert o.suggested_goal_s > goal and o.suggested_goal_s % 60 == 0
    assert o.required_rate > outlook.RATE_MAX
    assert any("調整目標" in a for a in o.actions)


def test_probability_rises_with_trend_time_and_adherence():
    goal = time_from_vdot(50, HALF_MARATHON_M)
    kw = dict(STATS, start_vdot=46, plan_weeks=16)
    flat = outlook.forecast("半馬", goal, 48, 8, history=history(48, 0.0), **kw)
    rising = outlook.forecast("半馬", goal, 48, 8, history=history(46.4, 0.2), **kw)
    assert rising.probability > flat.probability
    assert rising.projected_vdot > flat.projected_vdot
    more_time = outlook.forecast("半馬", goal, 48, 14, history=history(46.4, 0.2), **kw)
    assert more_time.probability > rising.probability
    lazy = outlook.forecast("半馬", goal, 48, 8, adh=0.5, **kw)
    keen = outlook.forecast("半馬", goal, 48, 8, adh=1.0, **kw)
    assert keen.probability > lazy.probability
    assert any("執行率" in a for a in lazy.actions)


def test_track_status_against_linear_path():
    goal = time_from_vdot(50, HALF_MARATHON_M)
    # 16 週計劃、起始 46 → 目標 50，過了一半（剩 8.5 週）此刻應約 48
    assert outlook.forecast("半馬", goal, 49.0, 8.5, start_vdot=46, plan_weeks=16, **STATS).track == "進度超前"
    assert outlook.forecast("半馬", goal, 48.0, 8.5, start_vdot=46, plan_weeks=16, **STATS).track == "符合進度"
    assert outlook.forecast("半馬", goal, 46.5, 8.5, start_vdot=46, plan_weeks=16, **STATS).track == "進度落後"
    assert outlook.forecast("半馬", goal, 48.0, 8.5, **STATS).track == ""


def test_marathon_endurance_limits_outlook():
    goal = time_from_vdot(50, MARATHON_M)
    strong = outlook.forecast("全馬", goal, 51, 6, weekly_km=70, mean_pace_s_per_km=330, longest_km=32)
    weak = outlook.forecast("全馬", goal, 51, 6, weekly_km=25, mean_pace_s_per_km=400, longest_km=16)
    assert weak.penalty > strong.penalty and weak.required_vdot > strong.required_vdot
    assert weak.probability < strong.probability
    assert any("耐力" in a for a in weak.actions)
    # 計劃把賽前跑量拉上來 → 機率比維持現狀高
    planned = outlook.forecast("全馬", goal, 51, 6, weekly_km=25, mean_pace_s_per_km=400, longest_km=16,
                               race_weekly_km=65, race_longest_km=30)
    assert planned.probability > weak.probability


def test_probability_text_is_rounded_and_bounded():
    goal = time_from_vdot(48, HALF_MARATHON_M)
    assert outlook.forecast("半馬", goal, 56, 4, **STATS).probability_text == "高於 95%"
    assert outlook.forecast("半馬", goal, 40, 4, **STATS).probability_text == "低於 5%"
