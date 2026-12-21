"""訓練計劃產生器：Daniels VDOT 配速 + 週期化（基礎 → 強化 → 巔峰 → 減量）。

所有數字門檻集中在本檔上方，屬於經驗法則，之後依實際執行狀況校正。
計劃以「目前 VDOT」安排配速（Daniels 原則：依現有能力訓練，進步後再更新），
因此建議每週重新產生一次。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from .predict import RACES
from .workouts import (
    CUE_COOLDOWN, CUE_EASY, CUE_I, CUE_JOG, CUE_LONG, CUE_M, CUE_RACE, CUE_RECOVER, CUE_STRIDE, CUE_T, CUE_WARMUP,
    five_k_test_icu, five_k_test_id,
    icu_band as _icu_band, icu_range as _icu_range,
)
from .vdot import format_pace, time_from_vdot, training_paces

WEEKLY_INCREASE = 0.10  # 每週跑量增幅上限（比例）
WEEKLY_INCREASE_MIN_KM = 2.5  # 低跑量時每週至少可增加的公里數
CUTBACK_EVERY = 4  # 每 N 週一次減量週
CUTBACK_FACTOR = 0.80
LONG_CUTBACK_FACTOR = 0.75
LONG_STEP_KM = {"半馬": 1.5, "全馬": 2.0}
LONG_MAX_MIN = 180  # 長跑時間上限（分鐘）
LONG_MAX_SHARE = 0.5  # 長跑佔週跑量上限
LONG_START_KEEP = 0.85  # 起始長跑至少保留近期最長跑的比例（避免已經跑得到的距離大幅倒退）
MIN_RUN_KM = 3.0
MAX_PLAN_WEEKS = 104  # 計劃最長兩年；更長多半是日期填錯，也避免異常設定讓程式空轉
WARMUP_KM, COOLDOWN_KM = 2.0, 1.5

# Daniels 品質課量上限（佔週跑量比例）與最小值
T_FRAC, T_MIN, T_MAX = 0.10, 3.0, 10.0
I_FRAC, I_MIN, I_MAX = 0.08, 3.0, 8.0
M_FRAC, M_MIN, M_MAX = 0.15, 5.0, 16.0

TAPER = {  # 依減量週數：各週相對巔峰跑量的比例（最後一週為比賽週，不含比賽本身）
    "半馬": {1: [0.55], 2: [0.75, 0.50]},
    "全馬": {2: [0.70, 0.45], 3: [0.80, 0.65, 0.45]},
}
TAPER_LONG = {"半馬": {1: [], 2: [0.70]}, "全馬": {2: [0.65], 3: [0.75, 0.55]}}

# 每週訓練日（0=週一）。Q1/Q2 為品質課，L 為長跑，E 為輕鬆跑。以週日長跑為基準。
DAY_TEMPLATES = {
    3: [(1, "Q1"), (3, "E"), (6, "L")],
    4: [(1, "Q1"), (2, "E"), (4, "Q2"), (6, "L")],
    5: [(1, "Q1"), (2, "E"), (3, "Q2"), (5, "E"), (6, "L")],
    6: [(0, "E"), (1, "Q1"), (2, "E"), (3, "Q2"), (5, "E"), (6, "L")],
}
WEEKDAYS = "一二三四五六日"

# 訓練目標（focus）：「比賽」是原本以比賽日為終點的週期化計劃；其餘沒有比賽，計劃排到「結束日」為止，沒有減量與比賽週。
RACE_FOCUS = "比賽"
FOCUS_VO2MAX, FOCUS_SPEED, FOCUS_BASE, FOCUS_HEALTH = "提高 VO2max", "5K／10K 成績", "基礎耐力", "維持健康"
FOCUSES = [FOCUS_VO2MAX, FOCUS_SPEED, FOCUS_BASE, FOCUS_HEALTH]
FOCUS_RACE = "半馬"  # 非比賽目標借用半馬的排課規則（每天跑量上限）
HEALTH_PHASE = "維持期"
FOCUS_DAY_KM = 13  # 非比賽目標：每個跑步日平均最多安排的公里數
SPEED_PEAK_KM = {5000: 40.0, 10000: 50.0}  # 5K／10K 目標建議的巔峰週跑量
SPEED_LONG_KM = {5000: 12.0, 10000: 16.0}
I_VARIANTS = [(1.0, "1 km", "1km", "400 m", "400mtr"), (0.8, "800 m", "800mtr", "400 m", "400mtr"),
              (1.2, "1.2 km", "1.2km", "600 m", "600mtr")]  # (每趟 km, 顯示, icu 寫法, 組間慢跑顯示, icu 寫法)


FOCUS_LONG_SHARE = {3: 0.42, 4: 0.35, 5: 0.30, 6: 0.28}  # 長跑佔週跑量：跑步天數少時比例高，長跑才會是當週最長的一次


def focus_targets(focus: str, start_km: float, focus_km: float | None = None, focus_dist: int = 5000,
                  days_per_week: int = 4) -> tuple[float, float, float]:
    """非比賽目標的（建議最高週跑量, 長跑目標, 長跑每週增加）。focus_km：使用者指定的目標週跑量（基礎耐力、維持健康）。"""
    share = FOCUS_LONG_SHARE.get(days_per_week, 0.35)
    if focus == FOCUS_VO2MAX:  # 進步來自強度，跑量只小幅增加
        peak = max(start_km * 1.2, 25.0)
        return peak, _clamp(_round_half(peak * share), 8.0, 18.0), 1.0
    if focus == FOCUS_SPEED:
        dist = focus_dist if focus_dist in SPEED_PEAK_KM else 5000
        return SPEED_PEAK_KM[dist], SPEED_LONG_KM[dist], 1.0
    if focus == FOCUS_BASE:
        peak = focus_km or max(start_km * 1.5, 30.0)
        return peak, _clamp(_round_half(peak * max(share, 0.33)), 10.0, 28.0), 1.5
    if focus == FOCUS_HEALTH:  # 維持：跑量不遞增
        peak = focus_km or start_km
        return peak, _clamp(_round_half(peak * share), 5.0, 15.0), 1.0
    raise ValueError(f"不支援的訓練目標：{focus}")


def _focus_phases(focus: str, n: int) -> list[str]:
    if focus == FOCUS_HEALTH:
        return [HEALTH_PHASE] * n
    if focus == FOCUS_BASE:
        return ["基礎期"] * n
    if focus == FOCUS_VO2MAX:  # 先 1–2 週輕鬆跑＋加速跑打底，再進入每週間歇
        base = min(2, n // 4)
        return ["基礎期"] * base + ["強化期"] * (n - base)
    return _phase_names(n)


def recommended_peak_km(race: str, goal_s: float) -> float:
    """依目標成績建議的巔峰週跑量（經驗法則）。"""
    tiers = {
        "半馬": [(90 * 60, 70), (105 * 60, 55), (120 * 60, 45)],
        "全馬": [(180 * 60, 100), (210 * 60, 80), (240 * 60, 65)],
    }[race]
    for limit, km in tiers:
        if goal_s <= limit:
            return km
    return 35 if race == "半馬" else 55


def target_long_km(race: str, goal_s: float) -> float:
    if race == "半馬":
        return 20.0 if goal_s <= 105 * 60 else 18.0
    return 32.0


@dataclass
class Workout:
    day: date
    kind: str  # E / Strides / L / T / I / M / Sharpen / Race
    title: str
    distance_km: float
    description: str
    icu: str = ""  # intervals.icu Workout Builder 步驟，推到行事曆後可同步到 Garmin
    moved_from: date | None = None  # 使用者把這堂課從哪天挪過來（見 apply_moves）；None 代表在原本排定的那天


@dataclass
class Week:
    index: int
    start: date
    phase: str
    target_km: float
    cutback: bool = False
    workouts: list[Workout] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    long_target: float = 0.0  # 這週排定的長跑距離（排進測驗之前）；凍結後用來接續之後各週的遞增
    frozen: bool = False  # 這週已經結束、計劃已定案（之後改設定不會再變）

    @property
    def km(self) -> float:
        return sum(w.distance_km for w in self.workouts if w.kind != "Race")

    @property
    def long_km(self) -> float:
        return max((w.distance_km for w in self.workouts if w.kind == "L"), default=0.0)


@dataclass
class Plan:
    race: str
    race_date: date
    goal_s: float
    vdot: float
    days_per_week: int
    weeks: list[Week]
    peak_km_recommended: float
    peak_km_cap: float
    long_target_km: float
    notes: list[str] = field(default_factory=list)
    current_long_km: float = 0.0
    focus: str = RACE_FOCUS  # 訓練目標；不是「比賽」時 race_date 是計劃結束日，沒有減量與比賽週

    def week_of(self, day: date) -> Week | None:
        """day 所在的那一週；不在計劃範圍內回傳 None。"""
        return next((w for w in self.weeks if w.start <= day < w.start + timedelta(days=7)), None)


@dataclass
class Check:
    ok: bool
    title: str
    detail: str


def _round_half(x: float) -> float:
    return round(x * 2) / 2


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


AUTO_TEST_GAP_DAYS = 28  # 自動測驗之間至少 4 週
AUTO_TEST_MIN_BEFORE_RACE_DAYS = 14  # 比賽前 2 週內不測驗


def plan_start(today: date) -> date:
    """計劃從本週一開始，讓本週剩下的課（例如週末長跑）也排得到。"""
    return today - timedelta(days=today.weekday())


def _phase_names(n: int) -> list[str]:
    if n <= 0:
        return []
    if n < 3:
        return ["強化期"] * n
    base = min(6, max(1, round(n * 0.35)))  # Daniels 第一階段約 6 週
    peak = max(1, round(n * 0.30))
    build = max(1, n - base - peak)
    base = n - build - peak
    return ["基礎期"] * base + ["強化期"] * build + ["巔峰期"] * peak


def _schedule(days_per_week: int, long_weekday: int) -> list[tuple[int, str]]:
    shift = long_weekday - 6
    return sorted(((d + shift) % 7, slot) for d, slot in DAY_TEMPLATES[days_per_week])


def _gap(a: int, b: int) -> int:
    d = abs(a - b) % 7
    return min(d, 7 - d)


def custom_schedule(run_weekdays: list[int], long_weekday: int) -> list[tuple[int, str]]:
    """依使用者自選的跑步日排課：長跑放在長跑日，品質課放在離長跑最遠的日子，其餘輕鬆跑。"""
    days = sorted(set(run_weekdays) | {long_weekday})
    if not 3 <= len(days) <= 6:
        raise ValueError("每週跑步日需為 3–6 天")
    others = [d for d in days if d != long_weekday]
    q1 = max(others, key=lambda d: (_gap(d, long_weekday), -abs(d - 2)))  # 同距離時偏好週三附近
    rest = [d for d in others if d != q1]
    q2 = max(rest, key=lambda d: (min(_gap(d, long_weekday), _gap(d, q1)), -d))
    slots = {long_weekday: "L", q1: "Q1", q2: "Q2"}
    return sorted((d, slots.get(d, "E")) for d in days)


class _Builder:
    def __init__(self, race: str, vdot: float):
        self.race = race
        self.vdot = vdot
        self.p = training_paces(vdot)
        self.e_pace = (self.p["E"][0] + self.p["E"][1]) / 2
        self.e_text = f"{format_pace(self.p['E'][0])}–{format_pace(self.p['E'][1])}"
        self.race_pace = time_from_vdot(vdot, RACES[race]) / (RACES[race] / 1000)
        self.e_icu = _icu_range(self.p["E"][1], self.p["E"][0])
        self.rec_icu = _icu_range(self.p["E"][1] + 100, self.p["E"][1])  # 恢復慢跑，可以走路

    def _wu_cd(self, main: str, warmup_km: float = WARMUP_KM, cooldown_km: float = COOLDOWN_KM) -> str:
        return f"Warmup\n- {CUE_WARMUP} {warmup_km:g}km {self.e_icu}\n\n{main}\n\nCooldown\n- {CUE_COOLDOWN} {cooldown_km:g}km {self.rec_icu}"

    def easy(self, day, km, strides=False):
        km = _round_half(km)
        if strides:
            icu = (f"Easy\n- {CUE_EASY} {km:g}km {self.e_icu}\n\nStrides 6x\n- {CUE_STRIDE} 20s {_icu_band(self.p['R'], 10)}\n- {CUE_RECOVER} 40s {self.rec_icu}")
            return Workout(day, "Strides", f"輕鬆跑 {km:g} km + 加速跑", km, f"E 配速 {self.e_text}；最後做 6 × 20 秒加速跑（R 配速 {format_pace(self.p['R'])}），間走路恢復", icu)
        return Workout(day, "E", f"輕鬆跑 {km:g} km", km, f"E 配速 {self.e_text}，能輕鬆對話的強度", f"Easy\n- {CUE_EASY} {km:g}km {self.e_icu}")

    def threshold(self, day, week_km, scale=1.0):
        t = _round_half(_clamp(week_km * T_FRAC * scale, T_MIN, T_MAX))
        t_icu = _icu_band(self.p["T"])
        if t <= 4:
            main = f"連續 {t:g} km T 配速"
            main_icu = f"Threshold\n- {CUE_T} {t:g}km {t_icu}"
        else:
            n = max(2, int(t // 1.6))  # 無條件捨去，避免超過 T 上限
            t = round(n * 1.6, 1)
            main = f"{n} × 1.6 km T 配速，組間慢跑 1 分鐘"
            main_icu = f"Threshold {n}x\n- {CUE_T} 1.6km {t_icu}\n- {CUE_JOG} 1m {self.rec_icu}"
        total = WARMUP_KM + t + COOLDOWN_KM
        return Workout(day, "T", f"閾值跑 {t:g} km", total, f"熱身 {WARMUP_KM:g} km 輕鬆跑 → {main}（{format_pace(self.p['T'])}）→ 緩和 {COOLDOWN_KM:g} km 輕鬆跑；輕鬆跑配速 {self.e_text}", self._wu_cd(main_icu))

    def interval(self, day, week_km, variant=0):
        """variant：每趟的距離（見 I_VARIANTS），I 配速的總量相同；比賽計劃固定用 1 km。"""
        variant %= len(I_VARIANTS)
        rep_km, rep, rep_icu, jog, jog_icu = I_VARIANTS[variant]
        n = max(2, int(round(_clamp(week_km * I_FRAC, I_MIN, I_MAX) / rep_km)))
        total = _round_half(WARMUP_KM + n * (rep_km + float(jog.split()[0]) / 1000) + COOLDOWN_KM) if variant else WARMUP_KM + n * 1.4 + COOLDOWN_KM
        icu = self._wu_cd(f"Intervals {n}x\n- {CUE_I} {rep_icu} {_icu_band(self.p['I'])}\n- {CUE_JOG} {jog_icu} {self.rec_icu}")
        return Workout(day, "I", f"間歇 {n} × {rep}", total, f"熱身 {WARMUP_KM:g} km 輕鬆跑 → {n} × {rep} I 配速（{format_pace(self.p['I'])}），組間慢跑 {jog} → 緩和 {COOLDOWN_KM:g} km 輕鬆跑；輕鬆跑配速 {self.e_text}", icu)

    def marathon_pace(self, day, week_km):
        m = _round_half(_clamp(week_km * M_FRAC, M_MIN, M_MAX))
        icu = self._wu_cd(f"Marathon Pace\n- {CUE_M} {m:g}km {_icu_band(self.p['M'])}", cooldown_km=1)
        return Workout(day, "M", f"馬拉松配速 {m:g} km", WARMUP_KM + m + 1, f"熱身 {WARMUP_KM:g} km 輕鬆跑 → {m:g} km M 配速（{format_pace(self.p['M'])}）→ 緩和 1 km 輕鬆跑；輕鬆跑配速 {self.e_text}", icu)

    def long(self, day, km, finish_km=0.0):
        km = _round_half(km)
        if finish_km:
            label = "M 配速" if self.race == "全馬" else "半馬配速"
            pace = self.p["M"] if self.race == "全馬" else self.race_pace
            finish_cue = CUE_M if self.race == "全馬" else CUE_RACE
            icu = f"Long Run\n- {CUE_LONG} {km - finish_km:g}km {self.e_icu}\n- {finish_cue} {finish_km:g}km {_icu_band(pace)}"
            return Workout(day, "L", f"長跑 {km:g} km（後 {finish_km:g} km {label}）", km, f"前 {km - finish_km:g} km E 配速 {self.e_text}，最後 {finish_km:g} km {label}（{format_pace(pace)}）", icu)
        return Workout(day, "L", f"長跑 {km:g} km", km, f"E 配速 {self.e_text}，補充水分與能量，練習比賽補給", f"Long Run\n- {CUE_LONG} {km:g}km {self.e_icu}")

    def time_trial(self, day):
        km = 2 + 0.5 + 5 + 1.5
        return Workout(
            day, "Test", "5K 全力測驗", km,
            f"熱身 2 km 輕鬆跑（{self.e_text}）＋ 4 × 20 秒加速跑 → 5 km 全力：第 1 km 保守、中段穩定、有餘力再加速、"
            "最後 1 km 盡全力 → 緩和 1.5 km（可比輕鬆跑慢或走路）。測完按「重新抓取資料」更新 VDOT",
            five_k_test_icu(self.vdot),
        )

    def sharpen(self, day):
        km = 1.5 + 3 + 1.5
        icu = self._wu_cd(f"Race Pace 3x\n- {CUE_RACE} 1km {_icu_band(self.race_pace)}\n- {CUE_JOG} 2m {self.rec_icu}", 1.5, 1.5)
        return Workout(day, "Sharpen", "賽前刺激 3 × 1 km", km, f"熱身 1.5 km 輕鬆跑 → 3 × 1 km 比賽配速（{format_pace(self.race_pace)}），組間慢跑 2 分鐘 → 緩和 1.5 km 輕鬆跑；輕鬆跑配速 {self.e_text}", icu)


def generate_plan(
    race: str,
    race_date: date,
    goal_s: float,
    vdot: float,
    current_weekly_km: float,
    current_long_km: float,
    days_per_week: int = 4,
    long_weekday: int = 6,
    max_weekly_km: float | None = None,
    start: date | None = None,
    today: date | None = None,
    run_weekdays: list[int] | None = None,
    test_day: date | None = None,
    overrides: dict[int, dict[str, float]] | None = None,
    schedule_changes: list[tuple[date, list[int], int]] | None = None,
    auto_tests: bool = False,
    frozen: list[dict] | None = None,
    moves: list[tuple[date, date]] | None = None,
    focus: str = RACE_FOCUS,
    focus_km: float | None = None,
    focus_dist: int = 5000,
) -> Plan:
    """run_weekdays 指定每週跑步的星期（0=週一）；給定時會覆蓋 days_per_week。

    overrides：{第幾週: {"km": 週跑量, "long": 長跑}}，依執行狀況調整某一週；之後各週從調整後的量繼續遞增
    （只作用於訓練週，減量期依巔峰量計算）。
    moves：[(原本的日期, 挪到的日期)]，使用者手動挪課（同一週內），依序套用，見 apply_moves。
    focus：訓練目標。不是「比賽」時（見 FOCUSES）race_date 是計劃結束日：排到那一週為止，沒有減量與比賽週，
    race 與 goal_s 不使用；focus_km 是目標週跑量（基礎耐力、維持健康），focus_dist 是 5K／10K 目標的距離（公尺）。
    """
    racing = focus == RACE_FOCUS
    if not racing:
        if focus not in FOCUSES:
            raise ValueError(f"不支援的訓練目標：{focus}")
        race = FOCUS_RACE
    # frozen：已結束的週當時的計劃（freeze_week 的結果）。這些週直接沿用存下來的課表，
    # 並把當時的週跑量與長跑當成起點接續之後各週；之後才改的設定（跑量上限、目標、跑步天數…）不會回頭改到它們。
    frozen_by_start = {f["start"]: f for f in (frozen or [])}
    overrides = dict(overrides or {})
    # schedule_changes：[(從哪天起, 跑步日, 長跑日)]，該日所在週（含）之後改用新的排法，之前的週不變
    if run_weekdays:
        schedule = custom_schedule(run_weekdays, long_weekday)
        days_per_week = len(schedule)
    elif days_per_week in DAY_TEMPLATES:
        schedule = _schedule(days_per_week, long_weekday)
    else:
        raise ValueError("days_per_week must be 3–6")
    changes = sorted(
        ((plan_start(frm), custom_schedule(rd, ld)) for frm, rd, ld in (schedule_changes or [])),
        key=lambda c: c[0],
    )

    def schedule_for(week_start: date) -> tuple[list[tuple[int, str]], int]:
        sch = schedule
        for frm, s2 in changes:
            if week_start >= frm:
                sch = s2
        return sch, len(sch)

    if changes:
        changes.insert(0, (date.min, schedule))  # 原本的排法
        # 巔峰跑量上限、Plan.days_per_week 依最新（未來）的跑步天數
        schedule, days_per_week = changes[-1][1], len(changes[-1][1])
    today = today or date.today()
    if race_date < today:
        raise ValueError("比賽日期已過，請設定未來的比賽" if racing else "計劃結束日已過，請設定新的結束日")
    start = start or plan_start(today)
    race_week_start = race_date - timedelta(days=race_date.weekday())
    if race_week_start < start:
        raise ValueError("比賽日期太近，至少需要一週" if racing else "計劃結束日太近，至少需要一週")
    n_weeks = (race_week_start - start).days // 7 + 1
    if n_weeks > MAX_PLAN_WEEKS:
        raise ValueError(f"計劃長度 {n_weeks} 週超過上限（{MAX_PLAN_WEEKS} 週），請確認{'比賽日期' if racing else '結束日'}與計劃起點")

    b = _Builder(race, vdot)
    notes: list[str] = []
    start_km = max(current_weekly_km, 10.0)
    if focus == FOCUS_HEALTH and focus_km:
        start_km = max(10.0, min(start_km, focus_km))  # 想維持的量比現在少：直接從那個量開始
    if racing:
        rec_peak, long_target, long_step = recommended_peak_km(race, goal_s), target_long_km(race, goal_s), LONG_STEP_KM[race]
        day_cap = days_per_week * (13 if race == "半馬" else 17)
    else:
        rec_peak, long_target, long_step = focus_targets(focus, start_km, focus_km, focus_dist, days_per_week)
        day_cap = days_per_week * FOCUS_DAY_KM
    peak_cap = min(rec_peak, day_cap, max_weekly_km or float("inf"))
    if day_cap < rec_peak and max(day_cap, current_weekly_km) < rec_peak:
        notes.append(f"每週 {days_per_week} 天最多安排約 {day_cap:.0f} km，低於建議巔峰跑量 {rec_peak:.0f} km；增加訓練天數會更有利。")
    long_time_cap = LONG_MAX_MIN * 60 / b.e_pace
    if long_time_cap < long_target:
        notes.append(f"長跑以 {LONG_MAX_MIN // 60} 小時為上限，依你的 E 配速約 {long_time_cap:.0f} km。")
        long_target = _round_half(long_time_cap)

    taper_n = (2 if n_weeks >= 10 else 1) if race == "半馬" else (3 if n_weeks >= 14 else 2)
    taper_n = min(taper_n, n_weeks)
    if race == "全馬" and n_weeks < 2:
        taper_n = 1
    if not racing:
        taper_n = 0
    train_n = n_weeks - taper_n
    phases = _phase_names(train_n) if racing else _focus_phases(focus, train_n)
    if racing and n_weeks < 6:
        notes.append(f"距離比賽只剩 {n_weeks} 週，計劃以維持體能與減量為主，進步空間有限。")

    weeks: list[Week] = []
    level = start_km
    # 起始長跑：近期最長跑，但不超過起始週跑量的一半
    long_level = _clamp(current_long_km, 5.0, max(5.0, start_km * LONG_MAX_SHARE, current_long_km * LONG_START_KEEP))
    peak_level, peak_long = start_km, long_level

    for i in range(train_n):
        week_start = start + timedelta(weeks=i)
        phase = phases[i]
        cutback = (i + 1) % CUTBACK_EVERY == 0 and i < train_n - 1 and focus != FOCUS_HEALTH  # 維持健康：跑量固定，不需要減量週
        if cutback:
            target = level * CUTBACK_FACTOR
            long_km = long_level * LONG_CUTBACK_FACTOR
        else:
            if i:
                level = min(max(peak_cap, start_km), level + max(level * WEEKLY_INCREASE, WEEKLY_INCREASE_MIN_KM))
            target = level
            # 長跑不超過週跑量的 LONG_MAX_SHARE，且距離不倒退
            long_level = min(long_target, long_level + long_step, max(LONG_MAX_SHARE * target, long_level))
            long_km = long_level
        ov = overrides.get(i + 1, {})
        if (pinned := frozen_by_start.get(week_start)) is not None:
            ov = {"km": pinned["target"], "long": pinned["long"]}
        if "km" in ov:
            target = float(ov["km"])
            level = min(level, target / CUTBACK_FACTOR) if cutback else target
        if "long" in ov:
            long_km = float(ov["long"])
            if not cutback:
                long_level = long_km
        elif "km" in ov:
            # 只調跑量時，長跑同樣不超過週跑量的 LONG_MAX_SHARE，避免一堂長跑吃掉整週
            long_km = min(long_km, max(5.0, LONG_MAX_SHARE * target))
            if not cutback:
                long_level = min(long_level, long_km)
        if not cutback:
            peak_level, peak_long = max(peak_level, level), max(peak_long, long_level)
        week = Week(i + 1, week_start, phase, target, cutback, long_target=long_km)
        if ov:
            week.notes.append("本週跑量依執行狀況調整過")
        sch, days = schedule_for(week_start)
        week.workouts = _fill_week(b, week, sch, long_km, race, days, peak_phase_index=_peak_index(phases, i), focus=focus)
        weeks.append(week)

    # 減量以「訓練期結束時」的跑量為基準，而不是整份計劃出現過的最高值：
    # 中途降過量（依執行狀況重新起算、調低跑量上限）之後，減量週不應該反而比最後幾週還多
    taper_base, taper_long = min(peak_level, level), min(peak_long, long_level)
    for j in range(taper_n):
        i = train_n + j
        week_start = start + timedelta(weeks=i)
        is_race_week = j == taper_n - 1
        factors = TAPER[race].get(taper_n, [0.45])
        target = taper_base * factors[j]
        week = Week(i + 1, week_start, "比賽週" if is_race_week else "減量期", target)
        if is_race_week:
            week.workouts = _race_week(b, week, schedule_for(week_start)[0], race, race_date)
        else:
            long_km = taper_long * TAPER_LONG[race][taper_n][j]
            week.long_target = long_km
            sch, days = schedule_for(week_start)
            week.workouts = _fill_week(b, week, sch, long_km, race, days, taper=True)
        weeks.append(week)

    tests = [test_day] if test_day else []
    if test_day:
        _insert_test(b, weeks, test_day)
    if auto_tests:
        # 減量週的品質課改成 5K 測驗：與其他測驗相隔 ≥ 4 週、比賽前 2 週內不排
        for w in weeks:
            if not w.cutback or w.phase in ("減量期", "比賽週"):
                continue
            q1 = next((d for d, slot in schedule_for(w.start)[0] if slot == "Q1"), None)
            if q1 is None:
                continue
            day = w.start + timedelta(days=q1)
            if racing and (race_date - day).days < AUTO_TEST_MIN_BEFORE_RACE_DAYS:
                continue
            if any(abs((day - t).days) < AUTO_TEST_GAP_DAYS for t in tests):
                continue
            _insert_test(b, weeks, day)
            tests.append(day)

    apply_moves(weeks, moves or [])
    if peak_level < peak_cap - 0.5 and focus not in (FOCUS_VO2MAX, FOCUS_HEALTH):
        notes.append(f"受每週增幅 {WEEKLY_INCREASE:.0%} 限制，{'巔峰' if racing else '最高'}週跑量約 {peak_level:.0f} km，未達{'建議' if racing else '目標'}的 {peak_cap:.0f} km。")
    for week in weeks:
        if week.start in frozen_by_start:
            _restore_frozen(week, frozen_by_start[week.start])
    return Plan(race, race_date, goal_s, vdot, days_per_week, weeks, rec_peak, peak_cap, long_target, notes, current_long_km, focus)


# ---------- 手動挪課 ----------
MAX_MOVES = 200
HARD_KINDS = {"L", "T", "I", "M", "Test", "Sharpen", "Race"}


def _week_containing(weeks: list[Week], day: date) -> Week | None:
    return next((w for w in weeks if w.start <= day < w.start + timedelta(days=7)), None)


def apply_moves(weeks: list[Week], moves: list[tuple[date, date]]) -> None:
    """把某天的課挪到同一週的另一天（直接修改 weeks）。目標那天已有課就兩堂互換；沒有就單純挪過去。

    依序套用，所以「週二→週三」之後再「週三→週四」會把同一堂課一路挪到週四。
    跨週、比賽、原本那天已經沒有課（例如之後改了跑步日）的挪動直接略過；週跑量不變。
    """
    for frm, to in moves:
        week = _week_containing(weeks, frm)
        if frm == to or week is None or not week.start <= to < week.start + timedelta(days=7):
            continue
        a = next((w for w in week.workouts if w.day == frm), None)
        b = next((w for w in week.workouts if w.day == to), None)
        if a is None or a.kind == "Race" or (b is not None and b.kind == "Race"):
            continue
        for w, day in ((a, to), (b, frm)):
            if w is not None:
                origin = w.moved_from or w.day
                w.day, w.moved_from = day, (None if origin == day else origin)
        week.workouts.sort(key=lambda w: w.day)


def move_warnings(week: Week, frm: date, to: date) -> list[str]:
    """挪動後，高強度的課（長跑、品質課）會不會排在相鄰兩天。回傳提醒文字（沒有就是空清單）。"""
    days = {w.day: w for w in week.workouts}
    a, b = days.get(frm), days.get(to)
    after = {d: w for d, w in days.items() if d not in (frm, to)}
    if a:
        after[to] = a
    if b:
        after[frm] = b
    out = []
    for d in sorted(after):
        d2 = d + timedelta(days=1)
        nxt = after.get(d2)
        if nxt and after[d].kind in HARD_KINDS and nxt.kind in HARD_KINDS and {d, d2} & {frm, to}:
            out.append(
                f"{d:%m/%d}「{after[d].title}」和 {d2:%m/%d}「{nxt.title}」會排在連續兩天，"
                "都是比較吃力的課；可以的話中間隔一天輕鬆跑或休息。"
            )
    return out


# ---------- 凍結已結束的週 ----------
FROZEN_NOTES_MAX = 4


def freeze_week(week: Week) -> dict:
    """把一週的計劃存成精簡的資料（放進使用者設定）：之後重排計劃時，這週照這份顯示與比對。

    不存每堂課的說明文字（很長，而且只是配速的敘述）：還原時若課表沒變，沿用重新產生的說明。
    """
    return {
        "start": week.start, "phase": week.phase, "cutback": week.cutback,
        "target": round(week.target_km, 2), "long": round(week.long_target, 2),
        "w": [[(w.day - week.start).days, w.kind, round(w.distance_km, 2), w.title] for w in week.workouts],
        "n": list(week.notes[:FROZEN_NOTES_MAX]),
    }


def _restore_frozen(week: Week, rec: dict) -> None:
    fresh = {(w.day, w.kind, round(w.distance_km, 2)): w for w in week.workouts}
    workouts = []
    for offset, kind, km, title in rec["w"]:
        day = week.start + timedelta(days=int(offset))
        same = fresh.get((day, kind, round(float(km), 2)))
        workouts.append(Workout(day, kind, title, float(km), same.description if same else "", same.icu if same else ""))
    week.phase, week.cutback = rec["phase"], bool(rec["cutback"])
    week.target_km, week.long_target = float(rec["target"]), float(rec["long"])
    week.workouts, week.notes, week.frozen = workouts, list(rec.get("n") or []), True


def newly_ended_weeks(plan: Plan, today: date) -> list[dict]:
    """已經結束、但還沒凍結的週 → 要存下來的資料（由舊到新）。"""
    return [freeze_week(w) for w in plan.weeks if not w.frozen and today >= w.start + timedelta(days=7)]


def _insert_test(b: _Builder, weeks: list[Week], test_day: date) -> None:
    """把指定日期的課換成 5K 全力測驗；當天沒排課就直接加入。比賽週不排測驗。"""
    for week in weeks:
        if not week.start <= test_day < week.start + timedelta(days=7) or week.phase == "比賽週":
            continue
        week.workouts = [w for w in week.workouts if w.day != test_day] + [b.time_trial(test_day)]
        week.workouts.sort(key=lambda w: w.day)
        week.notes.append("本週含 5K 全力測驗（取代當天原本的課），週跑量因此略高；測驗前一天請輕鬆跑或休息")
        return


SOFTEN_KINDS = {"T", "I", "M"}
SOFTEN_FACTOR = 0.8  # 改成輕鬆跑時的距離比例


def soften(plan: Plan, first: date, last: date) -> list[tuple[Workout, Workout]]:
    """把 first–last（含）之間的品質課（T／I／M）換成較短的輕鬆跑；回傳 [(原本的課, 換成的課)]。測驗與比賽不動。"""
    b = _Builder(plan.race, plan.vdot)
    swapped: list[tuple[Workout, Workout]] = []
    for week in plan.weeks:
        for i, w in enumerate(week.workouts):
            if first <= w.day <= last and w.kind in SOFTEN_KINDS:
                easy = b.easy(w.day, max(MIN_RUN_KM, w.distance_km * SOFTEN_FACTOR))
                easy.moved_from = w.moved_from
                week.workouts[i] = easy
                swapped.append((w, easy))
        if any(o.day >= week.start and o.day < week.start + timedelta(days=7) for o, _ in swapped) and \
                "疲勞偏高，品質課已改成輕鬆跑" not in week.notes:
            week.notes.append("疲勞偏高，品質課已改成輕鬆跑")
    return swapped


def _peak_index(phases: list[str], i: int) -> int | None:
    if phases[i] != "巔峰期":
        return None
    return i - phases.index("巔峰期")


def _focus_quality(b: _Builder, week: Week, km: float, day_of, two: bool, focus: str) -> tuple[Workout | None, Workout | None]:
    """非比賽目標的品質課（Q1, Q2）。基礎期、維持期與減量週只做加速跑；two：這週排得下兩堂品質課。"""
    if week.cutback or week.phase in ("基礎期", HEALTH_PHASE):
        return None, None
    i = week.index
    if focus == FOCUS_VO2MAX:  # 每週一堂 I 配速間歇（每趟距離輪替），跑步天數夠再加一堂較短的閾值跑
        return b.interval(day_of("Q1"), km, variant=i), (b.threshold(day_of("Q2"), km, scale=0.8) if two else None)
    # 5K／10K：強化期以閾值為主、巔峰期以間歇為主；只排得下一堂時隔週輪替
    peak = week.phase == "巔峰期"
    if two:
        t, iv = b.threshold(day_of("Q2" if peak else "Q1"), km), b.interval(day_of("Q1" if peak else "Q2"), km, variant=i)
        return (iv, t) if peak else (t, iv)
    use_interval = i % 3 != 0 if peak else i % 2 == 0
    return (b.interval(day_of("Q1"), km, variant=i) if use_interval else b.threshold(day_of("Q1"), km)), None


def _fill_week(b: _Builder, week: Week, schedule, long_km: float, race: str, days: int, peak_phase_index=None, taper=False,
               focus: str = RACE_FOCUS) -> list[Workout]:
    km = week.target_km
    day_of = lambda slot: week.start + timedelta(days=next(d for d, s in schedule if s == slot))  # noqa: E731
    workouts: list[Workout] = []

    # 長跑：巔峰期隔週加入比賽配速段；全馬減量期第一週也保留
    finish = 0.0
    race_specific_long = focus == RACE_FOCUS and peak_phase_index is not None and not week.cutback and peak_phase_index % 2 == 1
    if race_specific_long or (taper and race == "全馬" and long_km >= 16):
        lo, hi, frac = (6, 16, 0.4) if race == "全馬" else (3, 6, 0.25)
        finish = _round_half(_clamp(long_km * frac, lo, hi))
    # 品質課：基礎期與減量週只做加速跑
    q1 = q2 = None
    has_q2 = any(s == "Q2" for _, s in schedule) and days >= 5
    if focus != RACE_FOCUS:
        q1, q2 = _focus_quality(b, week, km, day_of, has_q2, focus)
    elif not week.cutback and week.phase != "基礎期":
        q1 = b.threshold(day_of("Q1"), km, scale=0.7 if taper else 1.0)
    if focus == RACE_FOCUS and has_q2 and not week.cutback and not taper:
        if week.phase == "強化期":
            q2 = b.interval(day_of("Q2"), km)
        elif week.phase == "巔峰期":
            q2 = b.marathon_pace(day_of("Q2"), km) if race == "全馬" else b.interval(day_of("Q2"), km)
    workouts += [w for w in (q1, q2) if w]

    easy_days = sorted(
        week.start + timedelta(days=d)
        for d, s in schedule
        if s == "E" or (s == "Q1" and q1 is None) or (s == "Q2" and q2 is None)
    )
    if focus != RACE_FOCUS and easy_days:
        # 非比賽目標的長跑目標較短：跑量高、跑步天數少時把長跑拉長，長跑才會是當週最長的一次
        long_km = max(long_km, (km - sum(w.distance_km for w in workouts)) / (len(easy_days) + 1))
    workouts.append(b.long(day_of("L"), long_km, finish))

    # 輕鬆跑分配剩餘跑量
    planned = len(easy_days)
    remaining = km - sum(w.distance_km for w in workouts)
    while easy_days and remaining / len(easy_days) < MIN_RUN_KM:
        easy_days.pop()  # 跑量不足時減少跑步天數，避免排出過短的跑步
    if len(easy_days) < planned:
        week.notes.append(f"本週跑量較低，少排 {planned - len(easy_days)} 天輕鬆跑")
    strides_day = day_of("Q1") if q1 is None else None
    for d in easy_days:
        workouts.append(b.easy(d, remaining / len(easy_days), strides=(d == strides_day)))
    return sorted(workouts, key=lambda w: w.day)


def _race_week(b: _Builder, week: Week, schedule, race: str, race_date: date) -> list[Workout]:
    run_days = [week.start + timedelta(days=d) for d, _ in schedule]
    run_days = [d for d in run_days if d < race_date - timedelta(days=1)]
    workouts: list[Workout] = []
    if run_days:
        # 賽前刺激安排在比賽前 3–4 天最接近的跑步日
        sharpen_day = min(run_days, key=lambda d: (abs((race_date - d).days - 3.5), -d.toordinal()))
        workouts.append(b.sharpen(sharpen_day))
        rest = [d for d in run_days if d != sharpen_day]
        remaining = max(0.0, week.target_km - workouts[0].distance_km)
        for d in rest:
            workouts.append(b.easy(d, _clamp(remaining / len(rest), MIN_RUN_KM, 8)))
    dist = RACES[race] / 1000
    workouts.append(Workout(race_date, "Race", f"🏁 {race}比賽", dist, f"預估配速 {format_pace(b.race_pace)}；前 5 km 不要比目標配速快"))
    return sorted(workouts, key=lambda w: w.day)


def evaluate_plan(plan: Plan, current_weekly_km: float) -> list[Check]:
    """依訓練計劃評估方法檢查：增幅、長跑佔比、品質課量、巔峰跑量、減量。"""
    checks: list[Check] = []
    train = [w for w in plan.weeks if w.phase not in ("減量期", "比賽週")]

    prev, violations, worst = current_weekly_km, [], 0.0
    for w in train:
        if w.cutback:  # 減量週（含排在減量週的測驗）不當成下一週的比較基準
            continue
        if any(x.kind == "Test" for x in w.workouts):
            prev = w.target_km  # 測驗週多出的跑量來自測驗本身，以原計劃跑量作為下一週的比較基準
            continue
        # 容許排課取整誤差（每次跑步取 0.5 km）
        allowed = max(prev * WEEKLY_INCREASE, WEEKLY_INCREASE_MIN_KM) + max(1.0, prev * 0.03)
        if prev > 0:
            worst = max(worst, w.km / prev - 1)
        if w.km - prev > allowed:
            violations.append(w.index)
        prev = w.km
    checks.append(
        Check(
            not violations,
            "每週跑量增幅",
            f"最大增幅 {worst:.0%}；原則每週 ≤ {WEEKLY_INCREASE:.0%}（低跑量時 ≤ {WEEKLY_INCREASE_MIN_KM:g} km），每 {CUTBACK_EVERY} 週一次減量週"
            + (f"；第 {', '.join(map(str, violations))} 週超過" if violations else ""),
        )
    )

    # 沿用近期已跑過的長跑距離不算超標（低跑量跑者常見）
    share = max((w.long_km / w.km for w in train if w.km and w.long_km > plan.current_long_km + 0.01), default=0)
    checks.append(
        Check(
            share <= LONG_MAX_SHARE + 0.03,
            "長跑佔週跑量",
            f"新增距離的長跑最高佔 {share:.0%}（上限 {LONG_MAX_SHARE:.0%}；跑量高時一般 25–35%）；初期可沿用你已跑過的 {plan.current_long_km:.1f} km",
        )
    )

    over = [w.index for w in train for x in w.workouts if x.kind == "T" and (x.distance_km - WARMUP_KM - COOLDOWN_KM) > max(T_MIN, w.km * T_FRAC) + 0.5]
    checks.append(Check(not over, "品質課量（T ≤ 10%、I ≤ 8%）", "符合 Daniels 上限" if not over else f"第 {', '.join(map(str, over))} 週超過上限"))

    peak = max((w.km for w in train), default=0)
    peak_goal = plan.peak_km_recommended if plan.focus == RACE_FOCUS else plan.peak_km_cap  # 非比賽目標：以這份計劃打算到達的量為準
    checks.append(Check(peak >= peak_goal * 0.85, "巔峰週跑量" if plan.focus == RACE_FOCUS else "最高週跑量", f"計劃最高 {peak:.0f} km，建議 {peak_goal:.0f} km"))

    long_peak = max((w.long_km for w in train), default=0)
    checks.append(Check(long_peak >= plan.long_target_km * 0.9, "最長跑", f"計劃最長 {long_peak:.1f} km，建議 {plan.long_target_km:.0f} km"))

    if plan.focus == RACE_FOCUS:
        taper = [w for w in plan.weeks if w.phase in ("減量期", "比賽週")]
        checks.append(Check(bool(taper), "賽前減量", f"{len(taper)} 週，跑量逐週降低、保留強度"))
    return checks


# ---------- 匯出 ----------


def _ics_escape(text: str) -> str:
    """跳脫 .ics 的文字欄位。\\r 直接拿掉：行事曆程式會把它當成換行，文字就能冒充成另一個欄位。"""
    text = text.replace("\r\n", "\n").replace("\r", " ")
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _csv_safe(text: str) -> str:
    """CSV 儲存格以 = + - @（或 tab、換行）開頭時，試算表會當成公式執行：前面加一個單引號，讓它只是文字。"""
    text = str(text)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r", "\n") else text


def to_ics(plan: Plan, source_note: str = "") -> str:
    """source_note：資料來源標示（例如 Garmin 裝置），會附在每個事件的說明最後。"""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//marathon-coach//plan//ZH", "CALSCALE:GREGORIAN"]
    for week in plan.weeks:
        for w in week.workouts:
            desc = f"第 {week.index} 週・{week.phase}" + "\n" + w.description + (f"\n{source_note}" if source_note else "")
            lines += [
                "BEGIN:VEVENT",
                f"UID:{w.day:%Y%m%d}-{w.kind}-{plan.race_date:%Y%m%d}@marathon-coach",
                f"DTSTAMP:{stamp}",
                f"DTSTART;VALUE=DATE:{w.day:%Y%m%d}",
                f"DTEND;VALUE=DATE:{w.day + timedelta(days=1):%Y%m%d}",
                f"SUMMARY:{_ics_escape(w.title)}",
                f"DESCRIPTION:{_ics_escape(desc)}",
                "END:VEVENT",
            ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


PLAN_EVENT_PREFIX = "marathon-coach-"


def event_id(w: Workout) -> str:
    """每天最多一堂課，以日期當作 external_id；5K 測驗與單獨推送的測驗共用同一個 id，不會重複。

    挪過的課在 id 後面加上原本的日期：推送時原本那天的舊課會被當成過時的課刪掉、這堂以新的 id 新建。
    intervals.icu 只在新建時把課表傳到 Garmin，這樣手錶才會收到挪動後的課（單純更新日期不會重傳）。
    """
    if w.kind == "Test":
        return five_k_test_id(w.day)
    base = f"{PLAN_EVENT_PREFIX}plan-{w.day.isoformat()}"
    return f"{base}-from-{w.moved_from.isoformat()}" if w.moved_from else base


def to_events(plan: Plan, since: date) -> list[dict]:
    """把 since 之後（含）的課表轉成 intervals.icu 行事曆事件；比賽本身不推送。"""
    return [
        {
            "category": "WORKOUT",
            "type": "Run",
            "start_date_local": f"{w.day.isoformat()}T00:00:00",
            "name": w.title,
            "description": f"{w.description}\n\n{w.icu}",
            "external_id": event_id(w),
        }
        for week in plan.weeks
        for w in week.workouts
        if w.kind != "Race" and w.day >= since and w.icu
    ]


def to_rows(plan: Plan) -> list[dict]:
    return [
        {
            "週": week.index,
            "階段": week.phase,
            "日期": w.day.isoformat(),
            "星期": WEEKDAYS[w.day.weekday()],
            "課表": _csv_safe(w.title),
            "距離 km": round(w.distance_km, 1),
            "說明": _csv_safe(w.description),
        }
        for week in plan.weeks
        for w in week.workouts
    ]
