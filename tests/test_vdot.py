import pytest

from marathon_coach.vdot import (
    HALF_MARATHON_M,
    MARATHON_M,
    format_duration,
    parse_duration,
    time_from_vdot,
    training_paces,
    vdot_from_performance,
)


@pytest.mark.parametrize(
    "distance,time_text,expected",
    [  # Daniels VDOT 對照表
        (5000, "19:57", 50),
        (10000, "41:21", 50),
        (HALF_MARATHON_M, "1:31:35", 50),
        (MARATHON_M, "3:10:49", 50),
        (5000, "30:40", 30),
        (MARATHON_M, "2:43:25", 60),
    ],
)
def test_vdot_matches_daniels_table(distance, time_text, expected):
    assert vdot_from_performance(distance, parse_duration(time_text)) == pytest.approx(expected, abs=0.3)


@pytest.mark.parametrize("vdot", [35, 50, 65])
@pytest.mark.parametrize("distance", [5000, HALF_MARATHON_M, MARATHON_M])
def test_time_from_vdot_is_inverse(vdot, distance):
    assert vdot_from_performance(distance, time_from_vdot(vdot, distance)) == pytest.approx(vdot, abs=1e-6)


def test_training_paces_vdot_50():
    p = training_paces(50)
    assert p["T"] == pytest.approx(255, abs=3)  # 4:15/km
    assert p["I"] == pytest.approx(235, abs=3)  # 3:55/km
    assert p["M"] == pytest.approx(271, abs=3)  # 4:31/km
    assert p["E"][0] < p["E"][1]
    assert p["R"] < p["I"] < p["T"] < p["M"] < p["E"][0]


def test_duration_helpers():
    assert parse_duration("3:45:00") == 13500
    assert parse_duration("19:57") == 1197
    assert format_duration(13500) == "3:45:00"
    assert format_duration(1197) == "19:57"
    with pytest.raises(ValueError):
        parse_duration("1:2:3:4")


def test_vdot_from_heart_rate():
    from marathon_coach.vdot import VO2_REST, velocity_at_vo2, vdot_from_heart_rate

    # VDOT 50 跑者以 70% 儲備攝氧強度跑步 → 應推回 VDOT 50
    vo2 = VO2_REST + 0.7 * (50 - VO2_REST)
    v = velocity_at_vo2(vo2)
    hr = 50 + 0.7 * (190 - 50)
    assert vdot_from_heart_rate(v, hr, 50, 190) == pytest.approx(50, abs=1e-6)
    with pytest.raises(ValueError):
        vdot_from_heart_rate(v, 45, 50, 190)
