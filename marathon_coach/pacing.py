"""賽事配速規劃：把目標完賽時間分配到每一公里與檢查點。

配速模型（不依賴 Streamlit，可單獨測試）：
- 每一段路的配速 = 基準配速 × 權重。權重由兩個策略疊加：
  - 負分段：前半程權重 1 + s、後半程 1 − s，於是「前半時間 − 後半時間 = s × 總時間」。
  - 保守起跑：前 start_km 公里每公里多花 start_s 秒（以基準配速換算成權重），之後的路段自動補回來。
- 基準配速由權重積分反推，保證各段相加剛好等於目標時間。
- 手錶距離誤差：比賽沒辦法每個彎都切內線，GPS 量到的距離通常比官方多 0.5–1%，
  所以手錶上看到的配速會比實際需要的「快」；gps_pct > 0 時另外算出手錶上應該看到的配速。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# 半程與全程以外，每 5 公里一個檢查點（大會計時地墊的常見位置）
CHECKPOINT_STEP_M = 5000.0
MAX_NEGATIVE_SPLIT = 0.05  # 後半比前半快超過總時間 5% 已不實際
MAX_START_KM = 10.0
MAX_START_S = 30.0
MAX_GPS_PCT = 3.0


@dataclass(frozen=True)
class Split:
    label: str
    start_m: float
    end_m: float
    time_s: float  # 這一段花的時間
    elapsed_s: float  # 跑到這一段終點的累計時間

    @property
    def distance_m(self) -> float:
        return self.end_m - self.start_m

    @property
    def pace_s_per_km(self) -> float:
        return self.time_s / (self.distance_m / 1000)


@dataclass(frozen=True)
class PacingPlan:
    distance_m: float
    target_s: float
    negative_split: float  # 前半時間 − 後半時間，佔總時間的比例
    start_km: float
    start_s: float
    gps_pct: float  # 手錶距離比官方多的百分比
    base_pace_s_per_km: float

    def _weight(self, x_m: float) -> float:
        half = 1 + self.negative_split if x_m < self.distance_m / 2 else 1 - self.negative_split
        return half + (self.start_s / self.base_pace_s_per_km if x_m < self.start_km * 1000 else 0.0)

    def elapsed_at(self, x_m: float) -> float:
        """跑到 x_m 公尺處的累計時間（秒）。"""
        x_m = min(max(x_m, 0.0), self.distance_m)
        # 權重只在半程與起跑段終點改變，分段積分即可得到精確值
        edges = sorted({0.0, x_m, *(e for e in (self.distance_m / 2, self.start_km * 1000) if 0 < e < x_m)})
        return sum(
            self._weight((a + b) / 2) * (b - a) / 1000 * self.base_pace_s_per_km for a, b in zip(edges, edges[1:])
        )

    def pace_at(self, x_m: float) -> float:
        """x_m 公尺處的配速（秒/公里）。"""
        return self._weight(x_m) * self.base_pace_s_per_km

    def watch_pace(self, pace_s_per_km: float) -> float:
        """手錶上應該看到的配速：手錶量到的距離較長，顯示的配速會比實際快。"""
        return pace_s_per_km / (1 + self.gps_pct / 100)

    @property
    def average_pace_s_per_km(self) -> float:
        return self.target_s / (self.distance_m / 1000)

    @property
    def halves(self) -> tuple[float, float]:
        first = self.elapsed_at(self.distance_m / 2)
        return first, self.target_s - first

    def _splits(self, marks: list[tuple[str, float]]) -> list[Split]:
        out, prev_m, prev_t = [], 0.0, 0.0
        for label, m in marks:
            t = self.elapsed_at(m)
            out.append(Split(label, prev_m, m, t - prev_t, t))
            prev_m, prev_t = m, t
        return out

    def km_splits(self) -> list[Split]:
        """每公里一段，最後一段是剩下的零頭（例如全馬的最後 0.195 公里）。"""
        whole = int(self.distance_m // 1000)
        marks = [(f"{k}", k * 1000.0) for k in range(1, whole + 1)]
        if self.distance_m - whole * 1000 > 1:
            marks.append((f"{self.distance_m / 1000:.3f}".rstrip("0"), self.distance_m))
        return self._splits(marks)

    def checkpoints(self) -> list[Split]:
        """每 5 公里、半程與終點的累計時間。"""
        marks: dict[float, str] = {}
        m = CHECKPOINT_STEP_M
        while m < self.distance_m - 1:
            marks[m] = f"{m / 1000:.0f} km"
            m += CHECKPOINT_STEP_M
        marks[self.distance_m / 2] = "半程"
        marks[self.distance_m] = "終點"
        return self._splits(sorted(((label, at) for at, label in marks.items()), key=lambda p: p[1]))


def plan(distance_m: float, target_s: float, negative_split: float = 0.0, start_km: float = 0.0,
         start_s: float = 0.0, gps_pct: float = 0.0) -> PacingPlan:
    """依目標時間與策略算出配速計畫。

    negative_split：後半程比前半程快多少（佔總時間的比例，例如 0.01 = 1%）。
    start_km / start_s：前 start_km 公里每公里放慢 start_s 秒。
    gps_pct：手錶距離比官方距離多的百分比（只影響「手錶配速」）。
    """
    if distance_m <= 0 or target_s <= 0:
        raise ValueError("距離與目標時間必須大於 0")
    if not 0 <= negative_split <= MAX_NEGATIVE_SPLIT:
        raise ValueError(f"負分段應介於 0 與 {MAX_NEGATIVE_SPLIT:.0%} 之間")
    if not (0 <= start_km <= MAX_START_KM and 0 <= start_s <= MAX_START_S):
        raise ValueError(f"起跑放慢應在前 {MAX_START_KM:.0f} 公里內、每公里 {MAX_START_S:.0f} 秒以內")
    if not 0 <= gps_pct <= MAX_GPS_PCT:
        raise ValueError(f"手錶距離誤差應介於 0 與 {MAX_GPS_PCT:.0f}% 之間")
    start_km = min(start_km, distance_m / 1000)
    if start_s == 0:
        start_km = 0.0
    km = distance_m / 1000
    # 總時間 = base × [(1+s)·km/2 + (1−s)·km/2] + start_s × start_km = base × km + start_s × start_km
    # （兩半長度相同，負分段不影響總時間；起跑段多花的秒數由全程的基準配速分攤補回）
    base = (target_s - start_s * start_km) / km
    if base <= 0:
        raise ValueError("起跑放慢的秒數太多，超過目標時間")
    return PacingPlan(distance_m, target_s, negative_split, start_km, start_s, gps_pct, base)


# ---------- 比賽日天氣 ----------

# 氣溫＋露點（°F）與配速放慢比例（%）的對照，取自跑者常用的 Hadley 表（取每一級的上限，中間線性內插）。
# 露點比相對濕度更能反映流汗散熱的困難程度；台灣的比賽常常氣溫不高但很悶，所以兩者都要看。
HEAT_TABLE = [(100, 0.0), (110, 0.5), (120, 1.0), (130, 2.0), (140, 3.0), (150, 4.5), (160, 6.0), (170, 8.0), (180, 10.0)]
HEAT_NOT_ADVISED_F = 180  # 超過這個值不建議追求成績


def dew_point_c(temp_c: float, rh_pct: float) -> float:
    """露點（°C），Magnus 公式。"""
    if not 0 < rh_pct <= 100:
        raise ValueError("相對濕度應介於 1 與 100% 之間")
    a, b = 17.62, 243.12
    gamma = math.log(rh_pct / 100) + a * temp_c / (b + temp_c)
    return b * gamma / (a - gamma)


@dataclass(frozen=True)
class Heat:
    temp_c: float
    rh_pct: float
    dew_point_c: float
    index_f: float  # 氣溫＋露點（°F）
    slowdown: float  # 完賽時間要放慢的比例，例如 0.02 = 2%

    @property
    def not_advised(self) -> bool:
        return self.index_f > HEAT_NOT_ADVISED_F

    @property
    def label(self) -> str:
        if self.slowdown <= 0:
            return "涼爽，不需要調整"
        if self.slowdown < 0.01:
            return "稍熱，影響很小"
        if self.slowdown < 0.03:
            return "偏熱，要放慢"
        if self.slowdown < 0.06:
            return "炎熱，明顯放慢"
        return "酷熱，不建議追求成績" if self.not_advised else "非常熱，大幅放慢"


def heat_adjustment(temp_c: float, rh_pct: float) -> Heat:
    """依比賽日氣溫與濕度，估計完賽時間要放慢多少。"""
    dp = dew_point_c(temp_c, rh_pct)
    index_f = (temp_c * 9 / 5 + 32) + (dp * 9 / 5 + 32)
    pct = 0.0
    if index_f > HEAT_TABLE[0][0]:
        pct = HEAT_TABLE[-1][1]
        for (x0, y0), (x1, y1) in zip(HEAT_TABLE, HEAT_TABLE[1:]):
            if index_f <= x1:
                pct = y0 + (y1 - y0) * (index_f - x0) / (x1 - x0)
                break
    return Heat(temp_c, rh_pct, dp, index_f, pct / 100)


# ---------- 賽道爬升 ----------

# 坡度每 1%，配速約慢 2.5%（Daniels：每英里 12–15 秒，以 5:20/km 換算約每公里 8 秒）。
# 換成每公尺：爬升 1 公尺 ≈ 多花平地配速（秒/公里）的 0.25%；緩下坡大約只能賺回一半。
CLIMB_COST_PER_M = 0.0025
DESCENT_RETURN = 0.5
MAX_COURSE_M = 3000
HILLY_M_PER_KM = 7.0  # 平均每公里爬升超過這麼多公尺，算起伏明顯的賽道


@dataclass(frozen=True)
class Course:
    ascent_m: float
    descent_m: float
    extra_s: float  # 相對平坦賽道多花（負數為省下）的秒數

    @property
    def label(self) -> str:
        if self.ascent_m == 0 and self.descent_m == 0:
            return "平坦賽道"
        return f"爬升 {self.ascent_m:.0f} m／下降 {self.descent_m:.0f} m"


def course_adjustment(flat_s: float, distance_m: float, ascent_m: float, descent_m: float) -> Course:
    """依總爬升與總下降，估計比平坦賽道多花的時間（秒）。

    flat_s 是平坦賽道上的完賽時間，用來換算平均配速；坡度造成的時間差與配速成正比，跑得越慢每公尺損失越多秒。
    不知道坡在哪裡時，這段時間平均分攤到全程；大坡集中在某一段時，那幾公里的實際配速會比表上慢。
    """
    if not (0 <= ascent_m <= MAX_COURSE_M and 0 <= descent_m <= MAX_COURSE_M):
        raise ValueError(f"爬升與下降應介於 0 與 {MAX_COURSE_M} 公尺之間")
    pace = flat_s / (distance_m / 1000)
    extra = CLIMB_COST_PER_M * pace * (ascent_m - DESCENT_RETURN * descent_m)
    return Course(ascent_m, descent_m, extra)


# ---------- 依訓練資料建議配速策略 ----------

@dataclass(frozen=True)
class Recommendation:
    name: str
    negative_split: float
    start_km: float
    start_s: float
    risk: int  # 越高代表後段掉速的風險越大
    reasons: list[tuple[bool, str]]  # (是否為有利因素, 說明)
    relax_to_s: float | None = None  # 風險很高時，建議改用的完賽時間


# 耐力門檻：(最長跑「足夠」, 最長跑「勉強」, 週跑量下限)
RACE_KM = {"全馬": 42.195, "半馬": 21.0975}
ENDURANCE = {"全馬": (32.0, 28.0, 40.0), "半馬": (18.0, 16.0, 25.0)}


def recommend(race: str, target_s: float, predicted_s: float, *, longest_km: float, weekly_km: float,
              tanda_s: float | None = None, vdot_s: float | None = None, decoupling_pct: float | None = None,
              heat: float = 0.0, ascent_m: float = 0.0) -> Recommendation:
    """依目標的積極程度、耐力指標、長跑心率漂移與天氣，挑出後段最不容易崩的配速策略。

    每個不利因素加風險分數，有利因素減分；分數決定起跑要放多慢、後半要不要加速。
    target_s 與 predicted_s 都是未經天氣調整的時間（天氣另外由 heat 計入）。
    """
    risk, reasons = 0, []

    def add(points: int, text: str) -> None:
        nonlocal risk
        risk += points
        reasons.append((points <= 0, text))

    gap = target_s / predicted_s - 1
    if gap < -0.03:
        add(2, f"目標比目前預測快 {-gap:.1%}，前段很容易跑太快")
    elif gap < -0.01:
        add(1, f"目標比目前預測快 {-gap:.1%}，有一點挑戰")
    elif gap > 0.02:
        add(-1, f"目標比目前預測慢 {gap:.1%}，有餘裕")
    else:
        add(0, "目標與目前預測相近")

    enough, minimum, weekly_min = ENDURANCE[race]
    if longest_km >= enough:
        add(-1, f"近 8 週最長跑 {longest_km:.1f} km，耐力足夠")
    elif longest_km >= minimum:
        add(1, f"近 8 週最長跑 {longest_km:.1f} km，未達 {enough:.0f} km")
    else:
        add(2, f"近 8 週最長跑 {longest_km:.1f} km，明顯不足（建議 {minimum:.0f} km 以上）")
    if weekly_km < weekly_min:
        add(1, f"平均週跑量 {weekly_km:.0f} km，低於 {weekly_min:.0f} km")
    if race == "全馬" and tanda_s and vdot_s and tanda_s > vdot_s * 1.03:
        add(1, "訓練量模型（Tanda）比 VDOT 慢，耐力還沒跟上速度")

    if decoupling_pct is None:
        reasons.append((True, "近期沒有 60 分鐘以上、有心率的長跑，無法評估心率漂移"))
    elif decoupling_pct < 5:
        add(-1, f"長跑心率漂移 {decoupling_pct:.1f}%（5% 以內），後段維持得住")
    elif decoupling_pct < 8:
        add(1, f"長跑心率漂移 {decoupling_pct:.1f}%，後段效率開始下降")
    else:
        add(2, f"長跑心率漂移 {decoupling_pct:.1f}%，後段明顯撐不住")

    if heat >= 0.045:
        add(2, f"比賽日炎熱（預估放慢 {heat:.1%}），心率會比平常飄得更快")
    elif heat >= 0.02:
        add(1, f"比賽日偏熱（預估放慢 {heat:.1%}）")

    per_km = ascent_m / (RACE_KM[race])
    if per_km >= HILLY_M_PER_KM:
        add(1, f"賽道爬升 {ascent_m:.0f} m（每公里約 {per_km:.0f} m），上坡容易提早耗盡體力")

    half = race == "半馬"
    if risk <= -1:
        rec = ("負分段", 0.01, 0.0, 0.0)
    elif risk <= 1:
        rec = ("保守起跑＋負分段", 0.01, 2.0 if half else 3.0, 8.0 if half else 10.0)
    elif risk <= 3:
        rec = ("保守起跑", 0.0, 3.0 if half else 5.0, 10.0)
    else:
        rec = ("保守起跑", 0.0, 3.0 if half else 5.0, 15.0)
    relax = predicted_s if risk >= 4 and gap < -0.01 else None
    return Recommendation(*rec, risk=risk, reasons=reasons, relax_to_s=relax)
