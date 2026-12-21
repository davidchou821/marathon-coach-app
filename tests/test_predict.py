import pytest

from marathon_coach import tanda
from marathon_coach.predict import predict
from marathon_coach.vdot import time_from_vdot


def test_tanda_formula():
    # K=80 km/週、P=300 s/km → 17.1 + 140·e^-0.424 + 165
    assert tanda.marathon_pace(80, 300) == pytest.approx(17.1 + 140 * 0.65446 + 165, abs=0.01)


def test_marathon_well_trained_uses_vdot():
    p = predict("全馬", 50, weekly_km=100, mean_pace_s_per_km=290, longest_km=32)
    assert p.t_pred == pytest.approx(time_from_vdot(50, 42195))
    assert p.notes == []
    assert p.low < p.t_pred < p.high


def test_marathon_low_volume_is_pulled_toward_tanda():
    p = predict("全馬", 50, weekly_km=30, mean_pace_s_per_km=330, longest_km=18)
    assert p.t_tanda > p.t_vdot
    assert p.t_vdot < p.t_pred < p.t_tanda
    assert len(p.notes) == 3


def test_half_marathon_long_run_penalty():
    ok = predict("半馬", 50, 50, 300, longest_km=18)
    short = predict("半馬", 50, 30, 300, longest_km=12)
    assert ok.t_pred == pytest.approx(ok.t_vdot)
    assert short.t_pred == pytest.approx(short.t_vdot * 1.04)
    assert short.t_tanda is None



@pytest.mark.parametrize(
    "text,race,expected",
    [
        ("2:00:00", "半馬", 7200),
        ("2:00.00", "半馬", 7200),
        ("2.00.00", "半馬", 7200),
        ("2:00", "半馬", 7200),
        ("1：59：30", "半馬", 7170),
        ("3:45:00", "全馬", 13500),
        ("3:45", "全馬", 13500),
    ],
)
def test_parse_goal_time(text, race, expected):
    from marathon_coach.predict import parse_goal_time

    assert parse_goal_time(text, race) == expected


@pytest.mark.parametrize("text,race", [("0:20:00", "半馬"), ("1:30:00", "全馬"), ("abc", "半馬")])
def test_parse_goal_time_rejects(text, race):
    from marathon_coach.predict import parse_goal_time

    with pytest.raises(ValueError):
        parse_goal_time(text, race)
