"""目標達成預測：依 VDOT 趨勢、計劃執行率與賽前訓練量，推估比賽日的成績與達標機率。

做法（啟發式，非研究定論）：
- 進步速度 = 「完整執行訓練約每 5 週進步 1 VDOT」的經驗值（依執行率打折）與實際觀察到的 VDOT 趨勢加權平均；
  觀察期越長，越相信實際趨勢。
- 比賽日 VDOT = 目前 VDOT + 進步速度 × 剩餘可進步的週數（最後一週減量不計；超過 12 週的部分以一半計）。
- 耐力：以比賽前 8 週的（預計）週跑量與最長跑，套用與成績預測相同的耐力修正。
- 達標機率：把比賽日 VDOT 視為常態分布（不確定性隨剩餘週數變大），計算高於目標所需 VDOT 的機率。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

from . import predict
from .vdot import format_duration, time_from_vdot, vdot_from_performance

IMPROVE_PRIOR = 0.20  # VDOT／週：完整執行訓練時的典型進步（約每 5 週 1 VDOT）
RATE_MIN, RATE_MAX = -0.10, 0.30  # 觀察到的趨勢超出這個範圍多半是量測雜訊
OBSERVED_MIN_POINTS = 4
OBSERVED_MIN_SPAN_WEEKS = 3.0
OBSERVED_FULL_TRUST_WEEKS = 10.0  # 觀察滿這麼多週時，實際趨勢的權重達到上限
OBSERVED_MAX_WEIGHT = 0.7
NO_GAIN_WEEKS = 1.0  # 比賽前最後一週的訓練來不及轉成體能
FULL_RATE_WEEKS = 12.0  # 超過這麼多週之後的進步以一半計（進步會趨緩，不能一直線外推）
SD_BASE = 0.7  # VDOT 估計本身的不確定性
SD_PER_WEEK = 0.07  # 每多一週，預估的不確定性增加
DEFAULT_ADHERENCE = 0.9
ON_TRACK_TOLERANCE = 0.5  # VDOT

VERDICTS = [  # (機率下限, 判定, 等級)
    (0.80, "很有機會", "success"),
    (0.55, "有機會", "success"),
    (0.30, "有挑戰", "warning"),
    (0.10, "機會不大", "warning"),
    (0.00, "目前看來難以達成", "error"),
]


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _phi(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def observed_rate(history: list[tuple[date, float]]) -> tuple[float, float] | None:
    """VDOT 歷史（日期, VDOT）的線性趨勢 →（每週變化, 觀察週數）；資料太少回傳 None。"""
    pts = sorted((d, v) for d, v in history if v is not None and v == v)
    if len(pts) < OBSERVED_MIN_POINTS:
        return None
    xs = [(d - pts[0][0]).days / 7 for d, _ in pts]
    span = xs[-1]
    if span < OBSERVED_MIN_SPAN_WEEKS:
        return None
    ys = [v for _, v in pts]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return slope, span


def adherence(done: list[tuple[float, float]], recent: int = 4) -> float | None:
    """計劃執行率：最近幾個已完成週的 實際／計劃 跑量（上限 110%）。done：[(計劃 km, 實際 km)]，由舊到新。"""
    last = [(p, a) for p, a in done if p > 0][-recent:]
    if not last:
        return None
    return min(1.1, sum(a for _, a in last) / sum(p for p, _ in last))


def race_day_training(
    done: list[tuple[float, float]],
    future: list[tuple[float, float]],
    adh: float | None,
    weekly_km_now: float,
    longest_now: float,
    window: int = 8,
) -> tuple[float, float]:
    """比賽前 window 週的（預計）平均週跑量與最長跑。

    done：已完成週的（實際 km, 實際最長跑）；future：還沒跑完的週的（計劃 km, 計劃長跑），皆由舊到新。
    未來的週依執行率打折；計劃不足 window 週時，以目前的近期統計補足。
    """
    a = _clamp(adh if adh is not None else DEFAULT_ADHERENCE, 0.5, 1.0)
    long_factor = 1.0 if a >= 0.8 else a
    seq = list(done) + [(km * a, lg * long_factor) for km, lg in future]
    seq = seq[-window:]
    missing = window - len(seq)
    km = (sum(k for k, _ in seq) + weekly_km_now * missing) / window
    longest = max([lg for _, lg in seq] + ([longest_now] if missing or not seq else []))
    return km, longest


@dataclass
class Outlook:
    race: str
    goal_s: float
    goal_vdot: float  # 目標成績對應的 VDOT（不含耐力修正）
    required_vdot: float  # 含比賽日耐力修正後，實際需要的 VDOT
    current_vdot: float
    projected_vdot: float
    sd: float
    rate: float  # 採用的每週進步
    observed: tuple[float, float] | None  # (觀察到的每週變化, 觀察週數)
    adherence: float | None
    weeks_left: float
    t_proj: float  # 比賽日預估完賽時間
    t_fast: float
    t_slow: float
    penalty: float  # 比賽日的耐力修正比例
    probability: float
    verdict: str
    level: str
    track_gap: float | None = None  # 目前 VDOT − 依計劃進度此刻應有的 VDOT
    required_rate: float | None = None  # 要達標每週需進步多少
    suggested_goal_s: float | None = None
    suggestion: str = ""
    factors: list[tuple[bool, str]] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)

    @property
    def track(self) -> str:
        if self.track_gap is None:
            return ""
        if self.track_gap > ON_TRACK_TOLERANCE:
            return "進度超前"
        if self.track_gap < -ON_TRACK_TOLERANCE:
            return "進度落後"
        return "符合進度"

    @property
    def probability_text(self) -> str:
        p = _clamp(round(self.probability * 20) / 20, 0.05, 0.95)
        prefix = "低於 " if self.probability < 0.05 else "高於 " if self.probability > 0.95 else "約 "
        return f"{prefix}{p:.0%}"


def _round_goal(seconds: float, race: str, up: bool) -> float:
    step = 60 if race == "半馬" else 300
    return (math.ceil if up else math.floor)(seconds / step) * step


def forecast(
    race: str,
    goal_s: float,
    current_vdot: float,
    weeks_left: float,
    *,
    weekly_km: float,
    mean_pace_s_per_km: float,
    longest_km: float,
    history: list[tuple[date, float]] | None = None,
    start_vdot: float | None = None,
    plan_weeks: float | None = None,
    adh: float | None = None,
    race_weekly_km: float | None = None,
    race_longest_km: float | None = None,
) -> Outlook:
    """weekly_km／mean_pace／longest_km：目前近 8 週的訓練統計；race_weekly_km／race_longest_km：比賽前 8 週的預計值
    （沒給就假設維持現狀）。start_vdot＋plan_weeks（整份計劃長度）給定時，會算出目前是否符合進度。"""
    distance = predict.RACES[race]
    goal_vdot = vdot_from_performance(distance, goal_s)
    eff_weeks = max(0.0, weeks_left - NO_GAIN_WEEKS)

    prior = IMPROVE_PRIOR * _clamp(adh if adh is not None else DEFAULT_ADHERENCE, 0.3, 1.0)
    obs = observed_rate(history or [])
    if obs:
        w = min(OBSERVED_MAX_WEIGHT, obs[1] / OBSERVED_FULL_TRUST_WEEKS)
        rate = (1 - w) * prior + w * _clamp(obs[0], RATE_MIN, RATE_MAX)
    else:
        rate = prior
    gain_weeks = min(eff_weeks, FULL_RATE_WEEKS) + 0.5 * max(0.0, eff_weeks - FULL_RATE_WEEKS)
    projected = current_vdot + rate * gain_weeks
    sd = SD_BASE + SD_PER_WEEK * eff_weeks

    km = race_weekly_km if race_weekly_km is not None else weekly_km
    longest = race_longest_km if race_longest_km is not None else longest_km
    pace = mean_pace_s_per_km
    if pace == pace:  # 訓練配速隨體能進步等比例變快
        pace *= time_from_vdot(projected, 10000) / time_from_vdot(current_vdot, 10000)
    pr = predict.predict(race, projected, km, pace, longest)
    penalty = pr.t_pred / pr.t_vdot - 1
    required = vdot_from_performance(distance, goal_s / (1 + penalty))
    probability = _phi((projected - required) / sd)
    verdict, level = next((v, lv) for lo, v, lv in VERDICTS if probability >= lo)

    out = Outlook(
        race=race, goal_s=goal_s, goal_vdot=goal_vdot, required_vdot=required, current_vdot=current_vdot,
        projected_vdot=projected, sd=sd, rate=rate, observed=obs, adherence=adh, weeks_left=weeks_left,
        t_proj=pr.t_pred,
        t_fast=time_from_vdot(projected + sd, distance) * (1 + penalty),
        t_slow=time_from_vdot(projected - sd, distance) * (1 + penalty),
        penalty=penalty, probability=probability, verdict=verdict, level=level,
    )
    if eff_weeks > 0:
        out.required_rate = (required - current_vdot) / eff_weeks
    if start_vdot is not None and plan_weeks and plan_weeks > NO_GAIN_WEEKS:
        done_frac = _clamp((plan_weeks - weeks_left) / (plan_weeks - NO_GAIN_WEEKS), 0.0, 1.0)
        out.track_gap = current_vdot - (start_vdot + (goal_vdot - start_vdot) * done_frac)

    # 建議的目標
    if probability < 0.30:
        out.suggested_goal_s = _round_goal(time_from_vdot(projected - 0.25 * sd, distance) * (1 + penalty), race, up=True)
        out.suggestion = f"依目前趨勢，比較實際的目標約 {format_duration(out.suggested_goal_s)}；之後進步加快，預估會自動更新。"
    elif probability > 0.90 and pr.t_pred < goal_s * 0.97:
        out.suggested_goal_s = _round_goal(time_from_vdot(projected - 0.25 * sd, distance) * (1 + penalty), race, up=True)
        if out.suggested_goal_s < goal_s:
            out.suggestion = f"實力明顯超過目標，可以考慮更積極的目標，例如 {format_duration(out.suggested_goal_s)}。"
        else:
            out.suggested_goal_s = None

    # 影響因素
    gap = required - current_vdot
    if gap <= 0:
        out.factors.append((True, f"目前 VDOT {current_vdot:.1f}，已達目標所需的 {required:.1f}。"))
    else:
        out.factors.append((projected >= required,
                            f"目前 VDOT {current_vdot:.1f}，目標需要 {required:.1f}（還差 {gap:.1f}）；依趨勢比賽日約 {projected:.1f}。"))
    if obs:
        out.factors.append((obs[0] >= 0.05 or gap <= 0,
                            f"近 {obs[1]:.0f} 週 VDOT 趨勢：每週 {obs[0]:+.2f}（預估採用每週 {rate:+.2f}）。"))
    else:
        out.factors.append((True, f"VDOT 紀錄還不夠長，先以一般進步幅度估計（每週 {rate:+.2f}）；累積幾週資料後會改用你的實際趨勢。"))
    if adh is not None:
        out.factors.append((adh >= 0.85, f"計劃執行率 {adh:.0%}（最近幾週實際／計劃跑量）。"))
    if penalty > 0.005:
        out.factors.append((False, f"耐力：依賽前預計週跑量 {km:.0f} km、最長跑 {longest:.0f} km，完賽時間約多 {penalty:.0%}。"))
    else:
        out.factors.append((True, f"耐力：賽前預計週跑量 {km:.0f} km、最長跑 {longest:.0f} km，足以支撐 VDOT 對應的成績。"))

    # 可以做什麼
    if adh is not None and adh < 0.85:
        out.actions.append(f"把每週課表跑滿（目前執行率 {adh:.0%}）是提高機率最直接的方法。")
    if penalty > 0.005:
        out.actions.append("耐力是目前的限制：優先完成長跑、把週跑量照計劃加上去。")
    if gap > 0 and out.required_rate is not None and out.required_rate > RATE_MAX:
        out.actions.append(f"要達標每週得進步 {out.required_rate:.2f} VDOT，超過一般可達的幅度；建議調整目標或把這場當作過程賽。")
    elif gap > 0 and out.required_rate is not None and out.required_rate > rate:
        out.actions.append("品質課（閾值／間歇）照目標配速完成、每 4 週做一次 5K 測驗，確認 VDOT 有跟上。")
    if gap <= 0 and penalty <= 0.005:
        out.actions.append("實力已到位：照計劃維持即可，不需要再加強度，避免受傷比多練重要。")
    return out
