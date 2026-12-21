import numpy as np
import pytest

from marathon_coach.efforts import best_segment, segment_avg_hr


def test_constant_pace():
    t = np.arange(0, 2001)
    d = t * 4.0  # 4 m/s，8 km
    seg = best_segment(t, d, 5000)
    assert seg.time_s == pytest.approx(1250, abs=1)


def test_finds_fast_section_in_the_middle():
    speed = np.r_[np.full(600, 3.0), np.full(1000, 5.0), np.full(600, 3.0)]
    d = np.r_[0, np.cumsum(speed)]
    t = np.arange(len(d))
    seg = best_segment(t, d, 5000)
    assert seg.time_s == pytest.approx(1000, abs=2)
    assert 590 <= seg.start_idx <= 610


def test_too_short_returns_none():
    t = np.arange(100)
    assert best_segment(t, t * 3.0, 5000) is None


def test_handles_gaps_in_samples():
    t = np.array([0, 10, 20, 1000, 1010])  # 停錶後恢復
    d = np.array([0, 40, 80, 4080, 5120])
    seg = best_segment(t, d, 1000)
    assert seg.time_s == pytest.approx(10 * 1000 / 1040, rel=1e-6)


def test_segment_avg_hr_ignores_zeros():
    t = np.arange(11)
    seg = best_segment(t, t * 100.0, 1000)
    hr = [0] * 11
    hr[3:6] = [150, 160, 170]
    assert segment_avg_hr(hr, seg) == pytest.approx(160)
    assert segment_avg_hr(None, seg) is None
