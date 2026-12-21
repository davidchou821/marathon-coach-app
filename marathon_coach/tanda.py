"""Tanda (2011) 訓練量模型：只用訓練資料預測全馬配速。

Pm (s/km) = 17.1 + 140.0 · exp(-0.0053 · K) + 0.55 · P
  K：賽前 8 週平均週跑量（km/週）
  P：同期平均訓練配速（s/km）

原始研究：22 位跑者、46 場全馬，完賽 167–216 分鐘（約 2:47–3:36），估計標準誤約 4 分鐘；
僅適用於全馬，超出此成績範圍時誤差會變大。
Tanda G. J Hum Sport Exerc 2011;6(3):511–520. doi:10.4100/jhse.2011.63.05
"""

from __future__ import annotations

import math

from .vdot import MARATHON_M


def marathon_pace(weekly_km: float, mean_pace_s_per_km: float) -> float:
    return 17.1 + 140.0 * math.exp(-0.0053 * weekly_km) + 0.55 * mean_pace_s_per_km


def marathon_time(weekly_km: float, mean_pace_s_per_km: float) -> float:
    return marathon_pace(weekly_km, mean_pace_s_per_km) * MARATHON_M / 1000
