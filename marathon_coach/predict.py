"""半馬／全馬完賽預測：VDOT 為核心，依訓練量做耐力修正。"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import tanda
from .vdot import HALF_MARATHON_M, MARATHON_M, format_duration, parse_duration, time_from_vdot

RACES = {"半馬": HALF_MARATHON_M, "全馬": MARATHON_M}

# --- 耐力修正參數（啟發式，之後以實際比賽成績回測校正） ---
# 全馬：Tanda 預測比 VDOT 慢超過此比例時，才視為耐力不足並往 Tanda 調整
TANDA_TOLERANCE = 0.03
TANDA_BLEND = 0.5
# 半馬：最長跑低於此距離時，每少 1 km 加 1% 時間，最多 5%
HM_LONG_RUN_TARGET_KM = 16.0
HM_PENALTY_PER_KM = 0.01
HM_MAX_PENALTY = 0.05
# 全馬耐力提醒門檻
FM_MIN_WEEKLY_KM = 40.0
FM_MIN_LONG_RUN_KM = 28.0


@dataclass
class Prediction:
    race: str
    distance_m: float
    vdot: float
    t_vdot: float
    t_pred: float
    low: float
    high: float
    t_tanda: float | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def pace_s_per_km(self) -> float:
        return self.t_pred / (self.distance_m / 1000)


def predict(race: str, vdot: float, weekly_km: float, mean_pace_s_per_km: float, longest_km: float) -> Prediction:
    distance = RACES[race]
    t_vdot = time_from_vdot(vdot, distance)
    notes: list[str] = []

    if race == "全馬":
        t_tanda = None
        if weekly_km > 0 and mean_pace_s_per_km == mean_pace_s_per_km:  # 排除 NaN
            t_tanda = tanda.marathon_time(weekly_km, mean_pace_s_per_km)
        if t_tanda and t_tanda > t_vdot * (1 + TANDA_TOLERANCE):
            t_pred = t_vdot + TANDA_BLEND * (t_tanda - t_vdot)
            low, high = t_vdot, t_tanda
            notes.append("訓練量模型（Tanda）比 VDOT 慢，代表耐力尚未跟上速度，預測已往保守方向調整。")
        else:
            t_pred = t_vdot
            low, high = t_vdot * 0.98, t_vdot * 1.03
        if weekly_km < FM_MIN_WEEKLY_KM:
            notes.append(f"近 8 週平均週跑量 {weekly_km:.0f} km，低於全馬建議的 {FM_MIN_WEEKLY_KM:.0f} km。")
        if longest_km < FM_MIN_LONG_RUN_KM:
            notes.append(f"近 8 週最長跑 {longest_km:.1f} km，建議賽前至少完成一次 {FM_MIN_LONG_RUN_KM:.0f} km 以上長跑。")
        return Prediction(race, distance, vdot, t_vdot, t_pred, low, high, t_tanda, notes)

    shortfall = max(0.0, HM_LONG_RUN_TARGET_KM - longest_km)
    penalty = min(HM_MAX_PENALTY, shortfall * HM_PENALTY_PER_KM)
    t_pred = t_vdot * (1 + penalty)
    if penalty > 0:
        notes.append(
            f"近 8 週最長跑 {longest_km:.1f} km，未達 {HM_LONG_RUN_TARGET_KM:.0f} km，預測加上 {penalty:.0%} 耐力修正。"
        )
    return Prediction(race, distance, vdot, t_vdot, t_pred, t_vdot * 0.98, t_pred * 1.03, None, notes)


# 目標時間合理範圍（秒）
GOAL_RANGE = {"半馬": (55 * 60, 4 * 3600), "全馬": (2 * 3600, 8 * 3600)}


def parse_goal_time(text: str, race: str) -> float:
    """解析目標完賽時間，容許常見輸入寫法：
    '2:00:00'、'2:00.00'、'2.00.00'、全形冒號 '2：00'；兩段且數值很小時（如 '2:00'）視為 h:mm。
    超出合理範圍時拋出 ValueError。
    """
    cleaned = text.strip().replace("：", ":").replace(".", ":")
    parts = cleaned.split(":")
    seconds = parse_duration(cleaned)
    if len(parts) == 2 and seconds < 30 * 60:  # '2:00' → 2 小時，而不是 2 分鐘
        seconds *= 60
    lo, hi = GOAL_RANGE[race]
    if not lo <= seconds <= hi:
        raise ValueError(f"{race}目標時間應介於 {format_duration(lo)} 與 {format_duration(hi)} 之間")
    return seconds
