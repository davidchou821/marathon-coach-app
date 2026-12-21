"""產生 intervals.icu 課表（Workout Builder 文字格式），推到行事曆後可同步到 Garmin 手錶。

格式：段落標題一行、每個步驟以「- 」開頭，例如 `- 熱身 輕鬆跑 2km 7:10-6:40/km Pace`（m = 分鐘、km = 公里）。
時間／距離前面的文字是該步驟的提示，同步到手錶後會顯示在步驟上，讓跑者知道現在要做什麼。
提示裡不要放數字，以免被當成時間或距離解析。
"""

from __future__ import annotations

from datetime import date

from .vdot import format_pace, time_from_vdot, training_paces


CUE_WARMUP = "熱身 輕鬆跑"
CUE_COOLDOWN = "緩和 慢跑或走路"
CUE_EASY = "輕鬆跑 能對話的強度"
CUE_STRIDE = "加速跑 快但放鬆"
CUE_RECOVER = "恢復 走路或慢跑"
CUE_JOG = "恢復 慢跑"
CUE_T = "閾值跑 舒服的辛苦"
CUE_I = "間歇 用力但可控制"
CUE_M = "馬拉松配速"
CUE_RACE = "比賽配速"
CUE_LONG = "長跑 輕鬆跑"
CUE_TEST = "全力測驗 前段保守 最後盡全力"


def _mmss(sec: float) -> str:
    m, s = divmod(int(round(sec)), 60)
    return f"{m}:{s:02d}"


def icu_range(slow: float, fast: float) -> str:
    """配速範圍（秒/公里，慢到快）→ intervals.icu 的寫法，例如 `7:10-6:40/km Pace`。"""
    return f"{_mmss(slow)}-{_mmss(fast)}/km Pace"


def icu_band(center: float, band: float = 5) -> str:
    return icu_range(center + band, center - band)


# 5K 全力測驗：手錶目標配速設得較寬（預估 5K 配速慢 15 秒到快 20 秒），只作參考
TEST_SLOWER_S, TEST_FASTER_S = 15, 20


def five_k_pace(vdot: float) -> float:
    """目前 VDOT 對應的 5K 比賽配速（秒/公里）。"""
    return time_from_vdot(vdot, 5000) / 5


def five_k_test_icu(vdot: float) -> str:
    """5K 全力測驗的課表步驟；所有配速都依跑者目前的 VDOT 換算。"""
    p = training_paces(vdot)
    easy_fast, easy_slow = p["E"]
    recover = icu_range(easy_slow + 100, easy_slow)  # 恢復慢跑，可以走路
    race = five_k_pace(vdot)
    return "\n".join(
        [
            "Warmup",
            f"- {CUE_WARMUP} 2km {icu_range(easy_slow, easy_fast)}",
            "",
            "Strides 4x",
            f"- {CUE_STRIDE} 20s {icu_band(p['R'], 10)}",
            f"- {CUE_RECOVER} 40s {recover}",
            "",
            "5K Test",
            f"- {CUE_TEST} 5km {icu_range(race + TEST_SLOWER_S, race - TEST_FASTER_S)}",
            "",
            "Cooldown",
            f"- {CUE_COOLDOWN} 1.5km {recover}",
        ]
    )


def five_k_test_id(day: date) -> str:
    return f"marathon-coach-5k-test-{day.isoformat()}"


def five_k_test(day: date, vdot: float) -> dict:
    race = five_k_pace(vdot)
    description = (
        f"5K 全力測驗：第 1 km 約 {_mmss(race + 10)}，第 2–3 km {_mmss(race)}–{_mmss(race + 5)}，有餘力再加速，最後 1 km 盡全力。\n"
        f"配速依目前 VDOT {vdot:.1f} 估計（5K 約 {format_pace(race)}）。"
        "手錶目標配速設得較寬，只作參考；跑完在 Marathon Coach 按「重新抓取資料」。\n\n" + five_k_test_icu(vdot)
    )
    return {
        "category": "WORKOUT",
        "type": "Run",
        "start_date_local": f"{day.isoformat()}T00:00:00",
        "name": "5K 全力測驗",
        "description": description,
        "external_id": five_k_test_id(day),
    }
