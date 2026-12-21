"""賽事配速規劃（marathon_coach.pacing）的單元測試。"""

import pytest

from marathon_coach import pacing
from marathon_coach.vdot import HALF_MARATHON_M, MARATHON_M


def test_even_pacing_splits_add_up_to_target():
    p = pacing.plan(MARATHON_M, 3 * 3600 + 30 * 60)
    splits = p.km_splits()
    assert len(splits) == 43 and splits[-1].label == "42.195"
    assert sum(s.time_s for s in splits) == pytest.approx(p.target_s)
    assert splits[-1].elapsed_s == pytest.approx(p.target_s)
    assert all(s.pace_s_per_km == pytest.approx(p.average_pace_s_per_km) for s in splits)
    first, second = p.halves
    assert first == pytest.approx(second)


def test_negative_split_makes_second_half_faster_by_given_share():
    p = pacing.plan(HALF_MARATHON_M, 2 * 3600, negative_split=0.02)
    first, second = p.halves
    assert first - second == pytest.approx(0.02 * p.target_s)
    assert first + second == pytest.approx(p.target_s)
    assert p.pace_at(1000) > p.pace_at(20000)


def test_conservative_start_is_paid_back_later():
    p = pacing.plan(MARATHON_M, 4 * 3600, start_km=3, start_s=10)
    splits = p.km_splits()
    assert splits[0].pace_s_per_km - splits[5].pace_s_per_km == pytest.approx(10)
    assert splits[5].pace_s_per_km < p.average_pace_s_per_km  # 後面要稍微快一點才補得回來
    assert p.elapsed_at(MARATHON_M) == pytest.approx(p.target_s)


def test_checkpoints_include_every_5k_half_and_finish():
    labels = [c.label for c in pacing.plan(MARATHON_M, 4 * 3600).checkpoints()]
    assert labels == ["5 km", "10 km", "15 km", "20 km", "半程", "25 km", "30 km", "35 km", "40 km", "終點"]
    labels = [c.label for c in pacing.plan(HALF_MARATHON_M, 2 * 3600).checkpoints()]
    assert labels == ["5 km", "10 km", "半程", "15 km", "20 km", "終點"]


def test_watch_pace_is_faster_when_gps_overmeasures():
    p = pacing.plan(MARATHON_M, 4 * 3600, gps_pct=1.0)
    assert p.watch_pace(300) == pytest.approx(300 / 1.01)
    assert pacing.plan(MARATHON_M, 4 * 3600).watch_pace(300) == 300


@pytest.mark.parametrize(
    "kwargs",
    [{"negative_split": 0.2}, {"start_km": 20, "start_s": 10}, {"start_s": 100, "start_km": 3}, {"gps_pct": 5}, {"target_s": 0}],
)
def test_invalid_inputs_are_rejected(kwargs):
    args = {"distance_m": MARATHON_M, "target_s": 4 * 3600, **kwargs}
    with pytest.raises(ValueError):
        pacing.plan(**args)


# ---------- 比賽日天氣 ----------

def test_dew_point_matches_known_values():
    assert pacing.dew_point_c(20, 100) == pytest.approx(20, abs=0.01)
    assert pacing.dew_point_c(25, 60) == pytest.approx(16.7, abs=0.2)


@pytest.mark.parametrize(
    ("temp", "rh", "lo", "hi"),
    [(10, 60, 0, 0), (12, 70, 0, 0), (20, 80, 0.015, 0.025), (28, 85, 0.05, 0.07), (35, 80, 0.10, 0.10)],
)
def test_heat_slowdown_grows_with_temperature_and_humidity(temp, rh, lo, hi):
    assert lo <= pacing.heat_adjustment(temp, rh).slowdown <= hi


def test_humidity_matters_at_the_same_temperature():
    assert pacing.heat_adjustment(24, 90).slowdown > pacing.heat_adjustment(24, 40).slowdown
    assert pacing.heat_adjustment(35, 80).not_advised and not pacing.heat_adjustment(20, 60).not_advised


# ---------- 依資料建議策略 ----------

FM = 4 * 3600


def test_well_prepared_runner_gets_negative_split():
    rec = pacing.recommend("全馬", FM * 1.03, FM, longest_km=33, weekly_km=65, decoupling_pct=3.0)
    assert rec.name == "負分段" and rec.negative_split > 0 and rec.start_s == 0 and rec.relax_to_s is None
    assert all(good for good, _ in rec.reasons)


def test_aggressive_goal_and_weak_endurance_get_conservative_start_and_relaxed_target():
    rec = pacing.recommend("全馬", FM * 0.95, FM, longest_km=24, weekly_km=35, tanda_s=FM * 1.1, vdot_s=FM,
                           decoupling_pct=9.0, heat=0.03)
    assert rec.name == "保守起跑" and rec.negative_split == 0 and rec.start_s >= 15 and rec.relax_to_s == FM
    assert not any(good for good, _ in rec.reasons)


def test_heat_and_decoupling_raise_the_risk():
    base = dict(longest_km=30, weekly_km=50)
    calm = pacing.recommend("全馬", FM, FM, **base, decoupling_pct=4.0)
    hot = pacing.recommend("全馬", FM, FM, **base, decoupling_pct=7.0, heat=0.05)
    assert hot.risk > calm.risk and hot.start_s >= calm.start_s


def test_missing_long_run_data_is_explained_not_penalised():
    with_data = pacing.recommend("半馬", 7200, 7200, longest_km=18, weekly_km=40, decoupling_pct=None)
    assert any("無法評估心率漂移" in text for _, text in with_data.reasons)
    assert with_data.risk == pacing.recommend("半馬", 7200, 7200, longest_km=18, weekly_km=40, decoupling_pct=5.5).risk - 1


def test_recommended_strategy_always_builds_a_valid_plan():
    for race, dist, t in (("全馬", 42195, FM), ("半馬", 21097.5, 7200)):
        for gap in (0.9, 1.0, 1.05):
            rec = pacing.recommend(race, t * gap, t, longest_km=10, weekly_km=10, decoupling_pct=12, heat=0.08)
            p = pacing.plan(dist, t, rec.negative_split, rec.start_km, rec.start_s)
            assert p.elapsed_at(dist) == pytest.approx(t)


# ---------- 賽道爬升 ----------

def test_rolling_course_costs_about_40_seconds_for_100m_up_and_down():
    c = pacing.course_adjustment(3 * 3600 + 45 * 60, MARATHON_M, 100, 100)  # 約 5:20/km
    assert c.extra_s == pytest.approx(40, abs=1)
    assert pacing.course_adjustment(FM, MARATHON_M, 0, 0).extra_s == 0


def test_climbing_costs_more_seconds_for_slower_runners_and_downhill_gives_back_half():
    fast = pacing.course_adjustment(3 * 3600, MARATHON_M, 200, 0).extra_s
    slow = pacing.course_adjustment(5 * 3600, MARATHON_M, 200, 0).extra_s
    assert slow > fast > 0
    assert pacing.course_adjustment(FM, MARATHON_M, 0, 200).extra_s == pytest.approx(-fast * 4 / 3 / 2)
    with pytest.raises(ValueError):
        pacing.course_adjustment(FM, MARATHON_M, -5, 0)


def test_hilly_course_raises_risk():
    base = dict(longest_km=33, weekly_km=60, decoupling_pct=3.0)
    flat = pacing.recommend("全馬", FM, FM, **base)
    hilly = pacing.recommend("全馬", FM, FM, **base, ascent_m=400)
    assert hilly.risk == flat.risk + 1 and any("賽道爬升" in t for _, t in hilly.reasons)
    assert pacing.recommend("全馬", FM, FM, **base, ascent_m=100).risk == flat.risk  # 台北馬這種小起伏不加分
