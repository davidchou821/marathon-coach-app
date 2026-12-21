"""從逐秒資料（時間、距離串流）找出各距離的最佳區段。"""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Sequence

import numpy as np

# 用來推算 VDOT 的標準距離（公尺）
EFFORT_DISTANCES = {
    "3K": 3000.0,
    "5K": 5000.0,
    "10K": 10000.0,
    "15K": 15000.0,
    "半馬": 21097.5,
}


@dataclass
class Segment:
    distance_m: float
    time_s: float
    start_idx: int
    end_idx: int


def best_segment(time_s: Sequence[float], distance_m: Sequence[float], target_m: float) -> Segment | None:
    """找出覆蓋至少 target_m 的最快連續區段，並以線性內插換算為剛好 target_m 的時間。"""
    t = np.asarray(time_s, dtype=float)
    d = np.asarray(distance_m, dtype=float)
    n = len(t)
    if n < 2 or len(d) != n or d[-1] - d[0] < target_m:
        return None

    best: Segment | None = None
    i = 0
    for j in range(1, n):
        # 讓 i 盡量往右，但區段 [i, j] 仍需 ≥ target_m
        while i + 1 < j and d[j] - d[i + 1] >= target_m:
            i += 1
        covered = d[j] - d[i]
        if covered < target_m or covered <= 0:
            continue
        # 等速假設下按比例換算為剛好 target_m
        elapsed = (t[j] - t[i]) * target_m / covered
        if elapsed > 0 and (best is None or elapsed < best.time_s):
            best = Segment(target_m, float(elapsed), i, j)
    return best


def segment_avg_hr(heartrate: Sequence[float] | None, seg: Segment) -> float | None:
    if heartrate is None or len(heartrate) == 0:
        return None
    hr = np.asarray(heartrate[seg.start_idx : seg.end_idx + 1], dtype=float)
    hr = hr[hr > 0]
    return float(hr.mean()) if hr.size else None
