"""非比賽目標（提高 VO2max、5K／10K 成績、基礎耐力、維持健康）的進度評估。

課表本身由 plan.generate_plan(focus=…) 產生；這裡只回答「現在離目標多遠、照目前的趨勢到結束日會在哪裡」。
數字門檻都是經驗法則，屬於估計而不是保證。不依賴 Streamlit。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .outlook import observed_rate
from .plan import FOCUS_BASE, FOCUS_HEALTH, FOCUS_SPEED, FOCUS_VO2MAX, FOCUSES, RACE_FOCUS
from .vdot import format_duration, parse_duration, time_from_vdot, vdot_from_performance

GOAL_TYPES = [RACE_FOCUS, *FOCUSES]
SPEED_DISTS = {"5K": 5000, "10K": 10000}
SPEED_GOAL_RANGE = {"5K": (12 * 60, 60 * 60), "10K": (25 * 60, 2 * 3600)}
SPEED_GOAL_DEFAULT = {"5K": "25:00", "10K": "52:00"}

VO2_DEFAULT_GAIN = 2.0  # 沒有填目標時：目前值 + 2（訓練有素的跑者 8–12 週常見的進步幅度）
VO2_TARGET_RANGE = (20, 90)
VO2_MAX_RATE = 0.5  # 每週最多以這個速度外推；手錶估計值偶爾會跳動，不能把短期跳動當成長期趨勢
HEALTH_MIN_PER_WEEK = 150  # WHO：成人每週至少 150 分鐘中等強度（或 75 分鐘高強度）有氧活動
HEALTH_RUNS_PER_WEEK = 3
RESTING_HR_RISE = 5  # 近 7 天靜止心率比近 30 天高這麼多 bpm：提醒留意恢復
TSB_HIGH_RISK = -30


@dataclass
class Metric:
    label: str
    value: str
    delta: str | None = None
    help: str | None = None
    good: bool | None = None  # delta 的顏色：True 綠、False 紅、None 灰


@dataclass
class Progress:
    level: str  # success / warning / error（對應畫面上的 ✅ ⚠️ ❌）
    verdict: str
    metrics: list[Metric] = field(default_factory=list)
    factors: list[tuple[bool, str]] = field(default_factory=list)  # (是否正面, 說明)
    actions: list[str] = field(default_factory=list)
    target: float | None = None  # 圖上的目標線（VO2max／VDOT／週跑量）


def parse_time_goal(text: str, dist: str) -> float:
    """解析 5K／10K 目標時間（mm:ss 或 h:mm:ss，容許全形冒號）；超出合理範圍時拋出 ValueError。"""
    cleaned = text.strip().replace("：", ":")
    seconds = parse_duration(cleaned)
    if ":" not in cleaned:  # 只打一個數字：當成分鐘
        seconds *= 60
    lo, hi = SPEED_GOAL_RANGE[dist]
    if not lo <= seconds <= hi:
        raise ValueError(f"{dist} 目標時間應介於 {format_duration(lo)} 與 {format_duration(hi)} 之間")
    return seconds


def _weeks_text(weeks_left: float) -> str:
    return f"{max(0, weeks_left):.0f} 週"


def vo2max_progress(current: float, target: float, history: list[tuple[date, float]], weeks_left: float,
                    from_watch: bool) -> Progress:
    """current：目前的 VO2max（手錶值；沒有時用 VDOT 當估計）。history：同一個來源的（日期, 值）。"""
    source = "手錶" if from_watch else "VDOT 估計"
    fit = observed_rate(history)
    rate = max(-VO2_MAX_RATE, min(VO2_MAX_RATE, fit[0])) if fit else None
    projected = current + rate * max(0.0, weeks_left) if rate is not None else None
    gap = target - current
    metrics = [
        Metric(f"目前 VO2max（{source}）", f"{current:.0f}" if from_watch else f"{current:.1f}",
               help="手錶估計的最大攝氧量" if from_watch else "intervals.icu 沒有手錶的 VO2max，改用 VDOT 當作估計值"),
        Metric("目標", f"{target:.0f}", delta="已達標" if gap <= 0 else f"還差 {gap:.1f}", good=True if gap <= 0 else None),
        Metric("結束日預估", f"{projected:.1f}" if projected is not None else "—",
               delta=f"每週 {rate:+.2f}" if rate is not None else None, good=(rate > 0) if rate else None,
               help=f"依近期趨勢推估，還有 {_weeks_text(weeks_left)}" if rate is not None else "資料還不夠看出趨勢（至少要幾週的紀錄）"),
    ]
    factors: list[tuple[bool, str]] = []
    actions = [
        "每週照表完成那堂 I 配速間歇（3–5 分鐘一趟）：這是提高 VO2max 最直接的刺激。",
        "間歇以外的日子確實跑在 E 配速；輕鬆日跑太快，間歇日就跑不出該有的強度。",
        "減量週的 5K 測驗要盡全力，VDOT 才會更新、配速才會跟著調快。",
    ]
    if gap <= 0:
        level, verdict = "success", "已達標"
        factors.append((True, f"目前 {current:.1f} 已達到目標 {target:.0f}；可以把目標再調高，或改成維持。"))
    elif projected is None:
        level, verdict = "warning", "資料還不夠判斷"
        factors.append((False, "趨勢需要至少幾週的紀錄；先照表練 3–4 週再回來看。"))
    elif projected >= target:
        level, verdict = "success", "照目前趨勢可以達標"
        factors.append((True, f"近期每週 {rate:+.2f}，到結束日約 {projected:.1f}，達到目標 {target:.0f}。"))
    elif rate > 0:
        level, verdict = "warning", "有進步，但期限內可能差一點"
        factors.append((False, f"近期每週 {rate:+.2f}，到結束日約 {projected:.1f}，離目標 {target:.0f} 還差 {target - projected:.1f}。"))
        actions.append("把結束日往後延，或把目標調到比較接近預估值。")
    else:
        level, verdict = "error", "近期沒有進步"
        factors.append((False, f"近期每週 {rate:+.2f}。先確認間歇有沒有照表完成、輕鬆日是否真的輕鬆、睡眠與恢復是否足夠。"))
    if gap > 0 and weeks_left > 0 and gap / weeks_left > 0.35:
        factors.append((False, f"{_weeks_text(weeks_left)}內要進步 {gap:.1f} 偏快；有訓練基礎的跑者 8–12 週常見的幅度約 1–3。"))
    if from_watch:
        factors.append((True, "手錶的 VO2max 會受氣溫、坡度、心率量測影響，單次跳動 ±1 很常見，請看幾週的趨勢。"))
    return Progress(level, verdict, metrics, factors, actions, target)


def speed_progress(dist: str, goal_s: float, vdot: float, history: list[tuple[date, float]], weeks_left: float) -> Progress:
    """5K／10K 目標：目前 VDOT 對應的成績、目標所需 VDOT、依趨勢推估到結束日。"""
    metres = SPEED_DISTS[dist]
    now_s = time_from_vdot(vdot, metres)
    need = vdot_from_performance(metres, goal_s)
    fit = observed_rate(history)
    rate = max(-0.3, min(0.3, fit[0])) if fit else None
    proj_vdot = vdot + rate * max(0.0, weeks_left) if rate is not None else None
    proj_s = time_from_vdot(proj_vdot, metres) if proj_vdot is not None else None
    ahead = now_s <= goal_s
    metrics = [
        Metric(f"目前 {dist} 預估", format_duration(now_s),
               delta=f"{'快' if ahead else '慢'}於目標 {format_duration(abs(now_s - goal_s))}", good=ahead,
               help=f"依目前 VDOT {vdot:.1f} 換算；目標 {format_duration(goal_s)}"),
        Metric("目標所需 VDOT", f"{need:.1f}", delta=f"目前 {vdot - need:+.1f}", good=vdot >= need),
        Metric("結束日預估", format_duration(proj_s) if proj_s is not None else "—",
               delta=f"每週 {rate:+.2f} VDOT" if rate is not None else None, good=(rate > 0) if rate else None,
               help=f"依近期 VDOT 趨勢推估，還有 {_weeks_text(weeks_left)}" if rate is not None else "資料還不夠看出趨勢"),
    ]
    factors: list[tuple[bool, str]] = []
    actions = [
        "強化期每週的閾值跑、巔峰期的間歇是進步的主要來源，優先完成這兩堂。",
        "減量週的 5K 測驗就是驗收：盡全力跑，VDOT 與配速才會更新。",
    ]
    if ahead:
        level, verdict = "success", "目前的實力已經達標"
        factors.append((True, f"目前 VDOT {vdot:.1f} 換算 {dist} 約 {format_duration(now_s)}，已快於目標；找一場比賽或測驗把它跑出來。"))
    elif proj_vdot is None:
        level, verdict = "warning", "資料還不夠判斷"
        factors.append((False, f"目標需要 VDOT {need:.1f}，目前 {vdot:.1f}；趨勢需要至少幾週的紀錄。"))
    elif proj_vdot >= need:
        level, verdict = "success", "照目前趨勢可以達標"
        factors.append((True, f"VDOT 近期每週 {rate:+.2f}，到結束日約 {proj_vdot:.1f}，達到目標所需的 {need:.1f}。"))
    elif rate > 0:
        level, verdict = "warning", "有進步，但期限內可能差一點"
        factors.append((False, f"VDOT 近期每週 {rate:+.2f}，到結束日約 {proj_vdot:.1f}，目標需要 {need:.1f}。"))
        actions.append(f"比較實際的目標：{format_duration(proj_s)} 左右；或把結束日往後延。")
    else:
        level, verdict = "error", "近期沒有進步"
        factors.append((False, f"VDOT 近期每週 {rate:+.2f}，目標需要 {need:.1f}（目前 {vdot:.1f}）。"))
        actions.append("近期沒有全力跑時 VDOT 會偏保守：安排一次 5K 測驗確認實際狀況。")
    if not ahead and weeks_left > 0 and (need - vdot) / weeks_left > 0.25:
        factors.append((False, f"{_weeks_text(weeks_left)}內 VDOT 要進步 {need - vdot:.1f} 偏快；一般每 4–6 週進步約 1。"))
    return Progress(level, verdict, metrics, factors, actions, need)


def base_progress(target_km: float, recent_km: float, longest_km: float, long_target_km: float,
                  adherence: float | None, weeks_left: float) -> Progress:
    """基礎耐力：近 4 週平均週跑量與最長跑，對照目標。"""
    reached = recent_km >= target_km * 0.95
    metrics = [
        Metric("近 4 週平均週跑量", f"{recent_km:.1f} km",
               delta="已達標" if reached else f"目標 {target_km:.0f} km，還差 {target_km - recent_km:.0f}", good=True if reached else None),
        Metric("近 8 週最長跑", f"{longest_km:.1f} km",
               delta=f"計劃目標 {long_target_km:.0f} km", good=longest_km >= long_target_km * 0.9),
        Metric("計劃執行率", f"{adherence:.0%}" if adherence is not None else "—",
               help="已結束的週：實際跑量 ÷ 計劃跑量（固定計劃後才會計算）", good=None),
    ]
    factors: list[tuple[bool, str]] = []
    actions = [
        "幾乎全部用 E 配速跑：基礎期的重點是累積時間，不是速度。",
        "每 4 週的減量週照表少跑，身體是在減量時吸收訓練。",
    ]
    if reached:
        level, verdict = "success", "週跑量已達標"
        factors.append((True, f"近 4 週平均 {recent_km:.1f} km，已達目標 {target_km:.0f} km；可以維持幾週再考慮加量或加入品質課。"))
    elif adherence is not None and adherence < 0.8:
        level, verdict = "warning", "計劃執行率偏低"
        factors.append((False, f"已結束的週只完成計劃的 {adherence:.0%}；跑量要靠每週穩定累積，少跑的不用補，但之後盡量照表。"))
    else:
        level, verdict = "success" if weeks_left > 0 else "warning", "照計劃逐週加量中"
        factors.append((True, f"目前 {recent_km:.1f} km，計劃每週最多加 10%，逐步到 {target_km:.0f} km。"))
    if adherence is not None and adherence > 1.15:
        factors.append((False, f"實際跑量是計劃的 {adherence:.0%}：加太快容易受傷，照表的增幅就好。"))
    return Progress(level, verdict, metrics, factors, actions, target_km)


def health_progress(weekly_min: float, runs_per_week: float, resting_now: float | None, resting_base: float | None,
                    tsb: float | None) -> Progress:
    """維持健康：每週運動時間、頻率、靜止心率趨勢、疲勞狀態。只是訓練上的參考，不是醫療評估。"""
    enough_time, enough_freq = weekly_min >= HEALTH_MIN_PER_WEEK, runs_per_week >= HEALTH_RUNS_PER_WEEK
    hr_delta = resting_now - resting_base if resting_now is not None and resting_base is not None else None
    metrics = [
        Metric("近 4 週每週跑步時間", f"{weekly_min:.0f} 分鐘", delta=f"建議 ≥ {HEALTH_MIN_PER_WEEK} 分鐘", good=enough_time,
               help="WHO 建議成人每週至少 150 分鐘中等強度（或 75 分鐘高強度）有氧活動；這裡只算跑步，其他運動也算數"),
        Metric("每週跑步次數", f"{runs_per_week:.1f} 次", delta=f"建議 ≥ {HEALTH_RUNS_PER_WEEK} 次", good=enough_freq, help="近 4 週平均"),
        Metric("靜止心率（近 7 天）", f"{resting_now:.0f} bpm" if resting_now is not None else "—",
               delta=f"{hr_delta:+.0f}（對比近 30 天）" if hr_delta is not None else None,
               good=(hr_delta < RESTING_HR_RISE) if hr_delta is not None else None,
               help="靜止心率長期持平或下降是體能維持住的訊號；突然升高常見於疲勞、睡眠不足或快生病"),
    ]
    factors = [
        (enough_time, f"每週跑步 {weekly_min:.0f} 分鐘" + ("，達到建議量。" if enough_time else f"，低於建議的 {HEALTH_MIN_PER_WEEK} 分鐘（有其他運動也算數）。")),
        (enough_freq, f"每週 {runs_per_week:.1f} 次" + ("，頻率足夠。" if enough_freq else "；分散成每週 3 次以上，比集中在一兩天好。")),
    ]
    warn = False
    if hr_delta is not None:
        rising = hr_delta >= RESTING_HR_RISE
        warn |= rising
        factors.append((not rising, f"靜止心率近 7 天 {resting_now:.0f} bpm，比近 30 天{'高' if hr_delta >= 0 else '低'} {abs(hr_delta):.0f} bpm"
                        + ("：留意睡眠與恢復，這幾天先放輕鬆。" if rising else "，穩定。")))
    if tsb is not None:
        tired = tsb < TSB_HIGH_RISK
        warn |= tired
        factors.append((not tired, f"狀態 TSB {tsb:+.0f}" + ("：疲勞偏高，先休息或只做輕鬆跑。" if tired else "，在可以長期維持的範圍。")))
    actions = [
        "課表都是能對話的輕鬆強度，每週一次短加速跑保持腿的速度。",
        "少跑一兩次不用補；長期每週都有動，比單週跑很多重要。",
    ]
    if warn:
        level, verdict = "warning", "留意恢復"
    elif enough_time and enough_freq:
        level, verdict = "success", "維持得很好"
    else:
        level, verdict = "warning", "運動量還可以再多一點"
        actions.insert(0, "照課表跑就會達到建議量；時間不夠時，寧可每次短一點也不要整次跳過。")
    return Progress(level, verdict, metrics, factors, actions)


__all__ = [
    "FOCUS_BASE", "FOCUS_HEALTH", "FOCUS_SPEED", "FOCUS_VO2MAX", "GOAL_TYPES", "Metric", "Progress", "SPEED_DISTS",
    "SPEED_GOAL_DEFAULT", "base_progress", "health_progress", "parse_time_goal", "speed_progress", "vo2max_progress",
]
