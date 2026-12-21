"""Daniels VDOT 計算（Daniels & Gilbert, 1979 / Daniels' Running Formula）。

- VO2(v)：以速度 v（公尺/分鐘）跑步的攝氧需求（ml/kg/min）
- pct_max(t)：持續 t 分鐘全力可維持的 VO2max 比例
- VDOT = VO2(v) / pct_max(t)
"""

from __future__ import annotations

import math

HALF_MARATHON_M = 21097.5
MARATHON_M = 42195.0

# 訓練強度（相對 VDOT 的 VO2 比例）。以 Daniels 配速表校準的近似值。
EASY_RANGE = (0.62, 0.70)
THRESHOLD = 0.88
INTERVAL = 0.975
REPETITION = 1.04


def vo2_at_velocity(v_m_per_min: float) -> float:
    return -4.60 + 0.182258 * v_m_per_min + 0.000104 * v_m_per_min**2


def velocity_at_vo2(vo2: float) -> float:
    """vo2_at_velocity 的反函數（取正根），回傳公尺/分鐘。"""
    a, b, c = 0.000104, 0.182258, -4.60 - vo2
    return (-b + math.sqrt(b * b - 4 * a * c)) / (2 * a)


def pct_max(t_min: float) -> float:
    return 0.8 + 0.1894393 * math.exp(-0.012778 * t_min) + 0.2989558 * math.exp(-0.1932605 * t_min)


def vdot_from_performance(distance_m: float, time_s: float) -> float:
    if distance_m <= 0 or time_s <= 0:
        raise ValueError("distance and time must be positive")
    t_min = time_s / 60.0
    return vo2_at_velocity(distance_m / t_min) / pct_max(t_min)


def time_from_vdot(vdot: float, distance_m: float) -> float:
    """在給定 VDOT 下跑完 distance_m 的預測時間（秒）。以二分法求解。"""
    if vdot <= 0:
        raise ValueError("vdot must be positive")
    lo, hi = 1.0, 60.0 * 60 * 12  # 秒
    # vdot_from_performance 隨時間增加而單調遞減
    for _ in range(100):
        mid = (lo + hi) / 2
        if vdot_from_performance(distance_m, mid) > vdot:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def pace_s_per_km(velocity_m_per_min: float) -> float:
    return 60_000.0 / velocity_m_per_min


def training_paces(vdot: float) -> dict[str, tuple[float, float] | float]:
    """回傳各訓練區間配速（秒/公里）。E 為區間 (快, 慢)，其餘為單一值。"""
    def pace(frac: float) -> float:
        return pace_s_per_km(velocity_at_vo2(vdot * frac))

    return {
        "E": (pace(EASY_RANGE[1]), pace(EASY_RANGE[0])),
        "M": time_from_vdot(vdot, MARATHON_M) / (MARATHON_M / 1000),
        "T": pace(THRESHOLD),
        "I": pace(INTERVAL),
        "R": pace(REPETITION),
    }


def format_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_pace(s_per_km: float) -> str:
    return f"{format_duration(s_per_km)}/km"


def parse_duration(text: str) -> float:
    """解析 'h:mm:ss' 或 'mm:ss' 為秒。"""
    parts = [float(p) for p in text.strip().split(":")]
    if not 1 <= len(parts) <= 3:
        raise ValueError(f"invalid duration: {text!r}")
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return total


VO2_REST = 3.5  # ml/kg/min


def vdot_from_heart_rate(v_m_per_min: float, hr: float, hr_rest: float, hr_max: float) -> float:
    """由次最大強度的配速與心率推估 VDOT。

    假設儲備心率比例 ≈ 儲備攝氧比例（%HRR ≈ %VO2R，Swain & Leutholtz 1997 / ACSM）：
      VO2 = VO2rest + %HRR × (VO2max − VO2rest)  →  VO2max = VO2rest + (VO2 − VO2rest) / %HRR
    VO2 用 Daniels 的跑步攝氧需求公式計算，因此結果與 VDOT 同尺度（類似 RQ 跑力的做法）。
    """
    hrr = (hr - hr_rest) / (hr_max - hr_rest)
    if not 0 < hrr <= 1:
        raise ValueError("heart rate must be between resting and max")
    return VO2_REST + (vo2_at_velocity(v_m_per_min) - VO2_REST) / hrr
