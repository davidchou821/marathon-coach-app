"""把原始活動資料整理成分析用的表格：跑步紀錄、週訓練量、最佳努力（含 VDOT）。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from collections.abc import Callable

import numpy as np
import pandas as pd

from .efforts import EFFORT_DISTANCES, best_segment, segment_avg_hr
from .vdot import vdot_from_heart_rate, vdot_from_performance

RUN_TYPES = {"Run", "TrailRun", "VirtualRun"}
# 跑步機距離不可靠，不拿來算最佳努力
EFFORT_RUN_TYPES = {"Run", "TrailRun"}
VDOT_SANE_RANGE = (20.0, 85.0)



ACTIVITY_LOG_COLUMNS = ["id", "date", "type", "name", "distance_km", "source", "included", "reason"]


def _distance_m(a: dict[str, Any]) -> float:
    return float(a.get("distance") or a.get("icu_distance") or 0)


def classify_activities(activities: list[dict[str, Any]]) -> pd.DataFrame:
    """列出 API 回傳的每筆活動，標註是否納入分析與原因（資料檢查用）。"""
    rows = []
    for a in activities:
        dist = _distance_m(a)
        if a.get("source") == "STRAVA" and not a.get("type"):
            included, reason = False, "Strava 匯入的活動，受 Strava 條款限制 API 無法取得內容"
        elif a.get("type") not in RUN_TYPES:
            included, reason = False, f"非跑步類型（{a.get('type') or '未知'}）"
        elif dist <= 0:
            included, reason = False, "沒有距離資料"
        else:
            included, reason = True, ""
        rows.append(
            {
                "id": str(a.get("id")),
                "date": pd.to_datetime(a.get("start_date_local")),
                "type": a.get("type") or "",
                "name": a.get("name") or "",
                "distance_km": dist / 1000,
                "source": a.get("source") or "",
                "included": included,
                "reason": reason,
            }
        )
    df = pd.DataFrame(rows, columns=ACTIVITY_LOG_COLUMNS)
    return df.sort_values("date", ascending=False).reset_index(drop=True)


# intervals.icu 跟 FIT 檔一樣，跑步步頻存的是「單腳」每分鐘落地次數（Garmin Connect 顯示前會乘以 2）。
# 單腳值不會超過這個數字；比它大的來源（例如手動上傳、其他平台）視為已經是每分鐘總步數，不再乘 2。
_SINGLE_LEG_CADENCE_MAX = 120


def running_cadence_spm(value: Any) -> float | None:
    """把 API 的平均步頻換成每分鐘總步數（spm），與 Garmin Connect 顯示的一致；沒有資料回傳 None。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if not v > 0:  # 0、負數、NaN 都當作沒有資料
        return None
    return v * 2 if v <= _SINGLE_LEG_CADENCE_MAX else v


def _numeric_fields(a: dict[str, Any], include: tuple[str, ...], exclude: tuple[str, ...] = ()) -> list[float]:
    """活動摘要裡名稱含 include 任一字、且不含 exclude 的正數欄位（依欄位名稱排序，結果固定）。

    intervals.icu 的跑步動態欄位名稱沒有寫死在程式裡：不同手錶／版本可能不同，用關鍵字找比較不會漏。
    """
    out = []
    for key in sorted(a):
        k = key.lower().replace("_", "")
        if any(w in k for w in include) and not any(w in k for w in exclude):
            try:
                v = float(a[key])
            except (TypeError, ValueError):
                continue
            if v > 0:
                out.append(v)
    return out


def stride_length_m(a: dict[str, Any], cadence_spm: float | None) -> float | None:
    """平均步幅（公尺／步）。有步頻時用「移動速度 ÷ 步頻」算，與 Garmin 的定義相同；否則用 API 提供的步幅欄位。"""
    distance, moving = _distance_m(a), float(a.get("moving_time") or 0)
    if cadence_spm and distance > 0 and moving > 0:
        return distance / (moving / 60) / cadence_spm
    for v in _numeric_fields(a, ("stride",), ("cadence", "count")):
        v = v / 100 if v > 10 else v  # 公分 → 公尺
        if 0.3 <= v <= 3:
            return v
    return None


@dataclass(frozen=True)
class DynamicMetric:
    """一種跑步動態指標：在活動摘要裡用關鍵字找欄位，換算成固定單位，超出合理範圍的值不採用。

    各品牌（Garmin、COROS、Polar、Suunto、Stryd…）經 intervals.icu 回傳的欄位不同，名稱也可能隨版本變動，
    所以不寫死欄位名稱；新的品牌或指標只要在 DYNAMIC_METRICS 加一列。
    """

    col: str
    name: str
    unit: str
    digits: int
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    lo: float
    hi: float
    small_unit_below: float | None = None  # 值小於這個數時視為較大的單位（例如秒），乘上 small_unit_factor
    small_unit_factor: float = 1.0
    large_unit_above: float | None = None  # 值大於這個數時視為較小的單位（例如公釐），除以 large_unit_factor
    large_unit_factor: float = 1.0

    def value(self, a: dict[str, Any]) -> float | None:
        for v in _numeric_fields(a, self.include, self.exclude):
            if self.small_unit_below is not None and v < self.small_unit_below:
                v *= self.small_unit_factor
            elif self.large_unit_above is not None and v > self.large_unit_above:
                v /= self.large_unit_factor
            if self.lo <= v <= self.hi:
                return v
        return None


_SIDES = ("balance", "percent", "pct", "left", "right")
DYNAMIC_METRICS = [
    DynamicMetric("gct_ms", "觸地時間", "ms", 0, ("groundcontact", "stancetime", "gct"), _SIDES, 100, 600,
                  small_unit_below=5, small_unit_factor=1000),  # 秒 → 毫秒
    DynamicMetric("gct_balance_pct", "觸地平衡（左）", "%", 1,
                  ("groundcontactbalance", "gctbalance", "stancebalance", "stancetimebalance"), ("right",), 40, 60),
    DynamicMetric("vo_cm", "垂直振幅", "cm", 1, ("verticaloscillation", "vertosc"), ("ratio",), 2, 20,
                  large_unit_above=30, large_unit_factor=10),  # 公釐 → 公分
    DynamicMetric("vr_pct", "垂直振幅比", "%", 1, ("verticalratio",), (), 2, 20),
    DynamicMetric("power_w", "跑步功率", "W", 0, ("averagewatts", "avgwatts", "averagepower", "avgpower"),
                  ("weighted", "normalized", "kg", "ftp", "max"), 50, 900),
]

RUN_COLUMNS = ["id", "date", "type", "name", "distance_km", "moving_time_s", "avg_hr", "max_hr", "elevation_m", "load", "elapsed_s", "device", "cadence_spm", "stride_m"] + [m.col for m in DYNAMIC_METRICS]


def runs_dataframe(activities: list[dict[str, Any]]) -> pd.DataFrame:
    rows = []
    for a in activities:
        if a.get("type") not in RUN_TYPES or _distance_m(a) <= 0:
            continue
        rows.append(
            {
                "id": str(a["id"]),
                "date": pd.to_datetime(a.get("start_date_local")),
                "type": a.get("type"),
                "name": a.get("name") or "",
                "distance_km": _distance_m(a) / 1000,
                "moving_time_s": float(a.get("moving_time") or a.get("elapsed_time") or 0),
                "avg_hr": a.get("average_heartrate"),
                "max_hr": a.get("max_heartrate"),
                "elevation_m": a.get("total_elevation_gain"),
                "load": a.get("icu_training_load"),
                "elapsed_s": float(a.get("elapsed_time") or 0) or None,
                "device": " ".join(str(a.get("device_name") or "").split())[:60],
                "cadence_spm": (spm := running_cadence_spm(a.get("average_cadence"))),
                "stride_m": stride_length_m(a, spm),
                **{m.col: m.value(a) for m in DYNAMIC_METRICS},
            }
        )
    df = pd.DataFrame(rows, columns=RUN_COLUMNS)
    return df.sort_values("date").reset_index(drop=True)


def run_usage(run_type: str, has_hr: bool) -> str:
    """一筆已納入的跑步被用在哪些計算（資料檢查用）。跑量與課表比對一律會用；VDOT 的兩種算法各有條件。"""
    if run_type in EFFORT_RUN_TYPES:
        effort = "全力區段 ✓" if has_hr else "全力區段 ✓（沒有心率，無法確認是否全力）"
    else:
        effort = "全力區段 ✗（跑步機／虛擬跑的距離不準）"
    if run_type not in HR_VDOT_RUN_TYPES:
        hr = "心率推估 ✗（只用一般戶外跑）"
    elif not has_hr:
        hr = "心率推估 ✗（沒有心率）"
    else:
        hr = "心率推估 ✓"
    return f"跑量與課表 ✓；{effort}；{hr}"


def garmin_devices(runs: pd.DataFrame, limit: int = 3) -> list[str]:
    """跑步紀錄中出現的 Garmin 裝置型號（由多到少，最多 limit 個）；沒有 Garmin 裝置的資料回傳空清單。

    intervals.icu API 條款 1.1：顯示 Garmin 裝置來源的資料時，必須依 Garmin API Brand Guidelines 標示
    「Garmin [裝置型號]」。依 intervals.icu 的說明，活動的 device_name 欄位含有 "garmin"（不分大小寫）即為 Garmin 裝置。
    """
    if runs.empty or "device" not in runs.columns:
        return []
    names = runs["device"].fillna("").astype(str)
    names = names[names.str.contains("garmin", case=False, regex=False)]
    out = []
    for name in names.value_counts().index[:limit]:
        out.append(name if name.lower().startswith("garmin") else f"Garmin（{name}）")
    return out


def weekly_summary(runs: pd.DataFrame, end: date, weeks: int) -> pd.DataFrame:
    """以週一為起點彙整每週跑量，包含沒有跑步的週（填 0）。"""
    end_week = pd.Timestamp(end) - pd.Timedelta(days=pd.Timestamp(end).weekday())
    starts = pd.date_range(end=end_week, periods=weeks, freq="7D")
    df = runs.copy()
    df["week"] = (df["date"] - pd.to_timedelta(df["date"].dt.weekday, unit="D")).dt.normalize()
    agg = df.groupby("week").agg(
        distance_km=("distance_km", "sum"),
        runs=("id", "count"),
        time_s=("moving_time_s", "sum"),
        longest_km=("distance_km", "max"),
    )
    out = agg.reindex(starts, fill_value=0)
    out.index.name = "week"
    return out.reset_index()


def training_stats(runs: pd.DataFrame, end: date, weeks: int = 8) -> dict[str, float]:
    """賽前 N 週統計：平均週跑量、平均訓練配速、最長跑。"""
    start = pd.Timestamp(end) - pd.Timedelta(weeks=weeks)
    window = runs[(runs["date"] > start) & (runs["date"] <= pd.Timestamp(end) + pd.Timedelta(days=1))]
    total_km = float(window["distance_km"].sum())
    total_s = float(window["moving_time_s"].sum())
    return {
        "weekly_km": total_km / weeks,
        "mean_pace_s_per_km": total_s / total_km if total_km else float("nan"),
        "longest_km": float(window["distance_km"].max()) if len(window) else 0.0,
        "runs": int(len(window)),
    }


def observed_max_hr(runs: pd.DataFrame) -> float | None:
    hr = pd.to_numeric(runs["max_hr"], errors="coerce").dropna()
    return float(hr.max()) if len(hr) else None


EFFORT_COLUMNS = ["activity_id", "date", "name", "label", "distance_m", "time_s", "avg_hr", "hr_frac", "vdot", "valid", "note"]


def compute_efforts(
    runs: pd.DataFrame,
    fetch_streams: Callable[[str], dict[str, list]],
    hr_max: float | None,
    min_hr_frac: float = 0.85,
    since: datetime | None = None,
) -> pd.DataFrame:
    """對每筆跑步找出各標準距離最佳區段並換算 VDOT。

    有效條件：VDOT 在合理範圍內，且（有心率時）區段平均心率 ≥ min_hr_frac × 最大心率，
    以排除非全力的區段。沒有心率資料時一律視為有效，但會加註。
    """
    rows = []
    candidates = runs[runs["type"].isin(EFFORT_RUN_TYPES)]
    if since is not None:
        candidates = candidates[candidates["date"] >= pd.Timestamp(since)]
    for run in candidates.itertuples():
        targets = {k: v for k, v in EFFORT_DISTANCES.items() if v <= run.distance_km * 1000}
        if not targets:
            continue
        streams = fetch_streams(run.id)
        t, d, hr = streams.get("time"), streams.get("distance"), streams.get("heartrate")
        if not t or not d:
            continue
        for label, dist in targets.items():
            seg = best_segment(t, d, dist)
            if seg is None:
                continue
            vdot = vdot_from_performance(dist, seg.time_s)
            avg_hr = segment_avg_hr(hr, seg)
            hr_frac = avg_hr / hr_max if (avg_hr and hr_max) else None
            valid, note = True, ""
            if not VDOT_SANE_RANGE[0] <= vdot <= VDOT_SANE_RANGE[1]:
                valid, note = False, "VDOT 超出合理範圍（可能是 GPS 異常）"
            elif hr_frac is None:
                note = "無心率資料，無法判斷是否全力"
            elif hr_frac < min_hr_frac:
                valid, note = False, f"平均心率 {hr_frac:.1%} 最大心率，未達全力門檻 {min_hr_frac:.0%}"
            rows.append(
                {
                    "activity_id": run.id,
                    "date": run.date,
                    "name": run.name,
                    "label": label,
                    "distance_m": dist,
                    "time_s": seg.time_s,
                    "avg_hr": avg_hr,
                    "hr_frac": hr_frac,
                    "vdot": vdot,
                    "valid": valid,
                    "note": note,
                }
            )
    return pd.DataFrame(rows, columns=EFFORT_COLUMNS)


def current_vdot(efforts: pd.DataFrame, as_of: date, lookback_weeks: int = 8) -> pd.Series | None:
    """回傳近 N 週 VDOT 最高的有效努力（整列），沒有則回傳 None。"""
    if efforts.empty:
        return None
    start = pd.Timestamp(as_of) - timedelta(weeks=lookback_weeks)
    window = efforts[efforts["valid"] & (efforts["date"] >= start) & (efforts["date"] <= pd.Timestamp(as_of) + timedelta(days=1))]
    if window.empty:
        return None
    return window.loc[window["vdot"].idxmax()]


def weekly_vdot_trend(efforts: pd.DataFrame) -> pd.DataFrame:
    valid = efforts[efforts["valid"]].copy()
    if valid.empty:
        return pd.DataFrame(columns=["week", "vdot"])
    valid["week"] = (valid["date"] - pd.to_timedelta(valid["date"].dt.weekday, unit="D")).dt.normalize()
    return valid.groupby("week", as_index=False)["vdot"].max()


# --- 心率推估 VDOT（每次跑步一個值） ---
HR_VDOT_RUN_TYPES = {"Run"}  # 越野跑爬升影響大，跑步機距離不準
MOVING_MIN_SPEED = 1.0  # m/s，低於此速度（約 16:40/km）視為停下，不計入移動時間
MAX_SAMPLE_GAP_S = 10  # 兩筆資料間隔超過此秒數（暫停計時），該段不計入
HR_VDOT_COLUMNS = ["activity_id", "date", "name", "distance_km", "pace_s_per_km", "avg_hr", "hrr", "vdot", "valid", "note"]


def resting_hr_from_wellness(wellness: list[dict[str, Any]], days: int = 30) -> float | None:
    values = [w.get("restingHR") for w in wellness[-days:] if w.get("restingHR")]
    return float(pd.Series(values).median()) if values else None


def vo2max_from_wellness(wellness: list[dict[str, Any]], as_of: date | None = None, trend_days: int = 28) -> dict[str, Any] | None:
    """手錶量到的最大攝氧量（intervals.icu wellness 的 vo2max）：最新一筆與 trend_days 天前的值。

    回傳 {"value", "date", "previous"}；previous 是 trend_days 天前（含）最近的一筆，沒有則為 None。
    手錶不是每天都更新，所以取「到那天為止最近的一筆」；as_of 之後的日期不納入。沒有任何資料時回傳 None。
    """
    rows = vo2max_series(wellness, as_of)
    if not rows:
        return None
    day, value = rows[-1]
    earlier = [v for d, v in rows if d <= day - timedelta(days=trend_days)]
    return {"value": value, "date": day, "previous": earlier[-1] if earlier else None}


def vo2max_series(wellness: list[dict[str, Any]], as_of: date | None = None) -> list[tuple[date, float]]:
    """手錶的 VO2max 紀錄 →（日期, 值），由舊到新；沒有值的日子略過，as_of 之後的日期不納入。"""
    rows = []
    for w in wellness:
        value = pd.to_numeric(w.get("vo2max"), errors="coerce")
        day = pd.to_datetime(w.get("id"), errors="coerce")
        if pd.notna(value) and value > 0 and pd.notna(day) and (as_of is None or day <= pd.Timestamp(as_of)):
            rows.append((day.date(), float(value)))
    return sorted(rows)


def resting_hr_trend(wellness: list[dict[str, Any]], as_of: date, recent_days: int = 7, base_days: int = 30) -> tuple[float, float] | None:
    """（近 recent_days 天平均, 近 base_days 天中位數）靜止心率；任一段沒有資料時回傳 None。"""
    rows = []
    for w in wellness:
        value = pd.to_numeric(w.get("restingHR"), errors="coerce")
        day = pd.to_datetime(w.get("id"), errors="coerce")
        if pd.notna(value) and value > 0 and pd.notna(day) and day <= pd.Timestamp(as_of):
            rows.append((day.date(), float(value)))
    recent = [v for d, v in rows if d > as_of - timedelta(days=recent_days)]
    base = [v for d, v in rows if d > as_of - timedelta(days=base_days)]
    if not recent or len(base) < 2:
        return None
    return sum(recent) / len(recent), float(pd.Series(base).median())


def _hr_vdot_row(run, v_m_per_min: float, avg_hr: float, hr_rest: float, hr_max: float, min_hrr: float) -> dict[str, Any]:
    """一次跑步的平均速度與平均心率 → 心率推估 VDOT 的一列（兩種資料來源共用同一套判定）。"""
    hrr = (avg_hr - hr_rest) / (hr_max - hr_rest)
    valid, note, vdot = True, "", float("nan")
    if hrr < min_hrr:
        valid, note = False, f"強度太低（儲備心率 {hrr:.0%}）"
    elif hrr > 1:
        valid, note = False, "平均心率高於最大心率，請確認心率設定"
    else:
        vdot = vdot_from_heart_rate(v_m_per_min, avg_hr, hr_rest, hr_max)
        if not VDOT_SANE_RANGE[0] <= vdot <= VDOT_SANE_RANGE[1]:
            valid, note = False, "VDOT 超出合理範圍"
    return {
        "activity_id": run.id, "date": run.date, "name": run.name, "distance_km": run.distance_km,
        "pace_s_per_km": 60_000 / v_m_per_min, "avg_hr": avg_hr, "hrr": hrr, "vdot": vdot, "valid": valid, "note": note,
    }


def compute_hr_vdot(
    runs: pd.DataFrame,
    fetch_streams: Callable[[str], dict[str, list]],
    hr_max: float,
    hr_rest: float,
    warmup_s: float = 600,
    min_duration_s: float = 900,
    min_hrr: float = 0.5,
) -> pd.DataFrame:
    """以每次跑步的平均移動配速與平均心率推估 VDOT。

    略過前 warmup_s 秒（心率尚未穩定），剩餘移動時間需 ≥ min_duration_s；
    儲備心率比例低於 min_hrr 時，心率與攝氧的線性關係較不可靠，標為無效。
    """
    if hr_max <= hr_rest:  # 心率設定不合理（最大心率不高於靜止心率）：沒辦法推估，由畫面提示使用者修正
        return pd.DataFrame(columns=HR_VDOT_COLUMNS)
    rows = []
    for run in runs[runs["type"].isin(HR_VDOT_RUN_TYPES)].itertuples():
        streams = fetch_streams(run.id)
        t, d, hr = streams.get("time"), streams.get("distance"), streams.get("heartrate")
        if not t or not d or not hr:
            continue
        t, d, hr = (np.asarray(x, dtype=float) for x in (t, d, hr))
        mask = t >= t[0] + warmup_s
        if mask.sum() < 2 or t[mask][-1] - t[mask][0] < min_duration_s:
            continue
        # 只計入「移動中」的時間與距離（排除紅綠燈、停下休息、暫停計時），與 Garmin／RQ 的平均配速一致
        dt, dd = np.diff(t), np.diff(d)
        speed = np.divide(dd, dt, out=np.zeros_like(dd), where=dt > 0)
        moving = mask[1:] & (dt > 0) & (dt <= MAX_SAMPLE_GAP_S) & (speed >= MOVING_MIN_SPEED)
        moving_time, moving_dist = float(dt[moving].sum()), float(dd[moving].sum())
        if moving_time < min_duration_s or moving_dist <= 0:
            continue
        hw = hr[1:][moving]
        hw = hw[hw > 0]
        if hw.size == 0:
            continue
        rows.append(_hr_vdot_row(run, moving_dist / moving_time * 60, float(hw.mean()), hr_rest, hr_max, min_hrr))
    return pd.DataFrame(rows, columns=HR_VDOT_COLUMNS)


def current_hr_vdot(hr_vdot: pd.DataFrame, as_of: date, lookback_weeks: int = 4) -> tuple[float, int] | None:
    """近 N 週有效心率推估 VDOT 的中位數與筆數（單次受天氣、疲勞影響大，取中位數較穩定）。"""
    if hr_vdot.empty:
        return None
    start = pd.Timestamp(as_of) - timedelta(weeks=lookback_weeks)
    end = pd.Timestamp(as_of) + timedelta(days=1)
    window = hr_vdot[hr_vdot["valid"] & (hr_vdot["date"] >= start) & (hr_vdot["date"] <= end)]
    if window.empty:
        return None
    return float(window["vdot"].median()), int(len(window))


def weekly_hr_vdot_trend(hr_vdot: pd.DataFrame) -> pd.DataFrame:
    valid = hr_vdot[hr_vdot["valid"]].copy()
    if valid.empty:
        return pd.DataFrame(columns=["week", "vdot"])
    valid["week"] = (valid["date"] - pd.to_timedelta(valid["date"].dt.weekday, unit="D")).dt.normalize()
    return valid.groupby("week", as_index=False)["vdot"].median()


# --- 個人訓練習慣（給訓練計劃用） ---
WEEKDAY_NAMES = "一二三四五六日"


def training_profile(runs: pd.DataFrame, today: date, weeks: int = 12) -> dict[str, Any]:
    """分析近期訓練習慣：跑量趨勢、起始跑量建議、每週跑幾天、常跑星期、長跑日、近期最長跑。

    只用「已完成」的週；今天不是週日時，本週尚未結束，不列入跑量統計。
    """
    end = pd.Timestamp(today)
    last_complete = end if end.weekday() == 6 else end - pd.Timedelta(days=end.weekday() + 1)
    weekly = weekly_summary(runs, last_complete.date(), weeks)
    active = weekly[weekly["distance_km"] > 0]
    if active.empty:
        return {"weekly": weekly, "has_data": False}
    since_first = weekly[weekly["week"] >= active["week"].iloc[0]]

    km = since_first["distance_km"].to_numpy(dtype=float)
    trend = float(np.polyfit(np.arange(len(km)), km, 1)[0]) if len(km) >= 3 else 0.0
    last2 = float(km[-2:].mean())
    last4 = float(km[-4:].mean())
    max6 = float(km[-6:].max())
    # 跑量持續增加時，從最近 2 週的水準接續，而不是被較早的低跑量拉低
    start_km = min(max(last4, last2), max6) if trend > 0 else last4

    recent_runs = runs[runs["date"] > end - pd.Timedelta(weeks=8)]
    counts = recent_runs["date"].dt.weekday.value_counts()
    runs_per_week = int(round(float(since_first["runs"].tail(4).median())))
    n_days = int(np.clip(runs_per_week, 3, 6))
    run_weekdays = sorted(counts.sort_values(ascending=False).index[:n_days].tolist())
    for d in (6, 5, 2, 4, 1, 3, 0):  # 習慣天數不足時補上常見的跑步日
        if len(run_weekdays) >= n_days:
            break
        if d not in run_weekdays:
            run_weekdays.append(d)
    run_weekdays = sorted(run_weekdays)
    mean_dist = recent_runs.groupby(recent_runs["date"].dt.weekday)["distance_km"].mean()
    long_candidates = mean_dist[mean_dist.index.isin(run_weekdays)]
    long_weekday = int(long_candidates.idxmax()) if len(long_candidates) else 6

    pace = (recent_runs["moving_time_s"] / recent_runs["distance_km"]).dropna()
    window4 = runs[runs["date"] > end - pd.Timedelta(weeks=4)]
    return {
        "has_data": True,
        "weekly": weekly,
        "first_week": active["week"].iloc[0],
        "trend_km_per_week": trend,
        "last2_km": last2,
        "last4_km": last4,
        "max6_km": max6,
        "start_km": start_km,
        "runs_per_week": runs_per_week,
        "run_weekdays": run_weekdays,
        "long_weekday": long_weekday,
        "longest_4w_km": float(window4["distance_km"].max()) if len(window4) else 0.0,
        "median_pace_s_per_km": float(pace.median()) if len(pace) else float("nan"),
    }


def pick_comparison_runs(hr_vdot: pd.DataFrame, today: date, weeks: int = 8) -> pd.DataFrame:
    """挑出幾筆代表性的跑步（最近、最長、最慢、最快、心率最高），用來和其他 App 的跑力逐筆對照。"""
    start = pd.Timestamp(today) - timedelta(weeks=weeks)
    v = hr_vdot[hr_vdot["valid"] & (hr_vdot["date"] >= start)]
    if v.empty:
        return v.assign(reason=pd.Series(dtype=str))
    picks: dict[int, list[str]] = {}
    for reason, idx in (
        ("最近一次", v["date"].idxmax()),
        ("距離最長", v["distance_km"].idxmax()),
        ("配速最慢", v["pace_s_per_km"].idxmax()),
        ("配速最快", v["pace_s_per_km"].idxmin()),
        ("心率最高", v["avg_hr"].idxmax()),
    ):
        picks.setdefault(idx, []).append(reason)
    out = v.loc[list(picks)].copy()
    out["reason"] = ["、".join(picks[i]) for i in out.index]
    return out.sort_values("date", ascending=False)


def stream_summary(streams: dict[str, list]) -> dict[str, float] | None:
    """從逐秒資料算出總距離、移動時間、平均心率，用來和 intervals.icu 的活動摘要互相核對。"""
    t, d, hr = streams.get("time"), streams.get("distance"), streams.get("heartrate")
    if not t or not d or len(t) != len(d) or len(t) < 2:
        return None
    t, d = np.asarray(t, dtype=float), np.asarray(d, dtype=float)
    dt, dd = np.diff(t), np.diff(d)
    speed = np.divide(dd, dt, out=np.zeros_like(dd), where=dt > 0)
    moving = (dt > 0) & (dt <= MAX_SAMPLE_GAP_S) & (speed >= MOVING_MIN_SPEED)
    h = np.asarray(hr, dtype=float) if hr else np.array([])
    h = h[h > 0]
    return {
        "distance_km": float(d[-1] - d[0]) / 1000,
        "elapsed_s": float(t[-1] - t[0]),
        "moving_s": float(dt[moving].sum()),
        "avg_hr": float(h.mean()) if h.size else float("nan"),
        "samples": int(len(t)),
    }


def verify_runs(runs: pd.DataFrame, fetch_streams: Callable[[str], dict[str, list]], since: datetime) -> pd.DataFrame:
    """逐筆比較 intervals.icu 摘要與逐秒資料計算結果；差異過大代表資料解析或計算有問題。"""
    rows = []
    for run in runs[runs["date"] >= pd.Timestamp(since)].itertuples():
        s = stream_summary(fetch_streams(run.id))
        row = {
            "activity_id": run.id, "date": run.date, "name": run.name,
            "dist_api": run.distance_km, "dist_stream": s and s["distance_km"],
            "moving_api": run.moving_time_s, "moving_stream": s and s["moving_s"],
            "hr_api": run.avg_hr, "hr_stream": s and s["avg_hr"],
        }
        issues = []
        if s is None:
            issues.append("沒有逐秒資料")
        else:
            if run.distance_km and abs(s["distance_km"] / run.distance_km - 1) > 0.03:
                issues.append("距離不一致")
            if run.moving_time_s and abs(s["moving_s"] / run.moving_time_s - 1) > 0.05:
                issues.append("移動時間不一致")
            if pd.notna(run.avg_hr) and run.avg_hr and pd.notna(s["avg_hr"]) and abs(s["avg_hr"] - run.avg_hr) > 3:
                issues.append("平均心率不一致")
        row["issues"] = "、".join(issues)
        rows.append(row)
    return pd.DataFrame(rows)


def compute_hr_vdot_summary(
    runs: pd.DataFrame, hr_max: float, hr_rest: float, min_duration_s: float = 900, min_hrr: float = 0.5
) -> pd.DataFrame:
    """用活動摘要（Garmin 的距離、移動時間、平均心率）推估每次跑步的 VDOT，不經過逐秒資料。

    與 Garmin Connect／RQ 看到的數字完全相同，方便對照；但無法排除熱身與停頓的影響。
    """
    if hr_max <= hr_rest:  # 心率設定不合理（最大心率不高於靜止心率）：沒辦法推估，由畫面提示使用者修正
        return pd.DataFrame(columns=HR_VDOT_COLUMNS)
    rows = []
    for run in runs[runs["type"].isin(HR_VDOT_RUN_TYPES)].itertuples():
        avg_hr = pd.to_numeric(run.avg_hr, errors="coerce")
        if pd.isna(avg_hr) or not run.moving_time_s or run.moving_time_s < min_duration_s or not run.distance_km:
            continue
        rows.append(_hr_vdot_row(run, run.distance_km * 1000 / run.moving_time_s * 60, float(avg_hr), hr_rest, hr_max, min_hrr))
    return pd.DataFrame(rows, columns=HR_VDOT_COLUMNS)


# ---------- 狀態（TSB / Form） ----------
# 狀態 = 體能 CTL − 疲勞 ATL。分區用絕對數值，與 intervals.icu 健康度圖表下方的分區相同
# （20 / 5 / −10 / −30）。
FORM_ZONES = [  # (下限, 名稱, 說明)
    (20, "過渡期", "休息偏多，體能正在流失；比賽後或休息週以外不宜太久"),
    (5, "精神飽滿", "疲勞已消，適合比賽或測驗"),
    (-10, "灰色地帶", "訓練刺激不大，體能大致維持"),
    (-30, "最佳訓練", "疲勞適中，正在累積體能"),
    (float("-inf"), "高風險", "疲勞遠高於體能，受傷與過度訓練風險上升，建議安排恢復"),
]


def form_table(wellness: list[dict[str, Any]], as_of: date | None = None) -> pd.DataFrame:
    """wellness → date、ctl、atl、tsb（= ctl − atl）、tsb_pct（佔 CTL %）。

    as_of 之後的日期不納入：intervals.icu 會把行事曆上排定的課表算成未來的預測值。
    """
    w = pd.DataFrame(wellness)
    if w.empty or not {"id", "ctl", "atl"} <= set(w.columns):
        return pd.DataFrame(columns=["date", "ctl", "atl", "tsb", "tsb_pct"])
    w = w.dropna(subset=["ctl", "atl"]).copy()
    w["date"] = pd.to_datetime(w["id"])
    if as_of is not None:
        w = w[w["date"] <= pd.Timestamp(as_of)]
    w["tsb"] = w["ctl"] - w["atl"]
    w["tsb_pct"] = (w["tsb"] / w["ctl"].where(w["ctl"] > 0) * 100).fillna(0.0)
    return w[["date", "ctl", "atl", "tsb", "tsb_pct"]].sort_values("date").reset_index(drop=True)


def form_zone(tsb: float) -> tuple[str, str]:
    for lower, name, desc in FORM_ZONES:
        if tsb >= lower:
            return name, desc
    return FORM_ZONES[-1][1:]


def top_max_hr(runs: pd.DataFrame, n: int = 10) -> pd.DataFrame:
    """心率最高的 n 筆跑步，協助判斷最大心率設定；最高心率遠高於平均心率的標記為可能異常。"""
    r = runs.copy()
    r["max_hr"] = pd.to_numeric(r["max_hr"], errors="coerce")
    r["avg_hr"] = pd.to_numeric(r["avg_hr"], errors="coerce")
    r = r.dropna(subset=["max_hr"]).sort_values("max_hr", ascending=False).head(n)
    gap = r["max_hr"] - r["avg_hr"]
    r["note"] = [
        "最高心率比平均高很多，可能是手錶瞬間誤判，請看心率圖確認" if pd.notna(g) and g >= 45 else ""
        for g in gap
    ]
    return r[["date", "name", "distance_km", "avg_hr", "max_hr", "note"]].reset_index(drop=True)


# ---------- 暫停與停等 ----------
PAUSE_GAP_S = 10.0  # 逐秒資料中斷超過 10 秒：計時暫停（手動或自動暫停）
STOP_SPEED = 0.5  # m/s 以下視為停下來
STOP_MIN_S = 10.0  # 連續停下 10 秒以上才算一次停等


def pause_summary(streams: dict[str, list] | None, elapsed_s: float | None = None,
                  moving_s: float | None = None) -> dict[str, Any] | None:
    """計時暫停（資料中斷）與停等（計時沒停、速度接近 0）的次數與時間。

    有逐秒資料時分開計算；沒有時只能用「總經過時間 − 移動時間」得到兩者合計。
    """
    t, d = (streams or {}).get("time"), (streams or {}).get("distance")
    if t and d and len(t) == len(d) and len(t) > 2:
        t, d = np.asarray(t, dtype=float), np.asarray(d, dtype=float)
        dt, dd = np.diff(t), np.diff(d)
        gap = dt > PAUSE_GAP_S
        speed = np.divide(dd, dt, out=np.zeros_like(dd), where=dt > 0)
        stopped_s, stopped_n, run = 0.0, 0, 0.0
        for is_stop, step in zip((~gap) & (speed < STOP_SPEED), dt):
            if is_stop:
                run += step
                continue
            if run >= STOP_MIN_S:
                stopped_s, stopped_n = stopped_s + run, stopped_n + 1
            run = 0.0
        if run >= STOP_MIN_S:
            stopped_s, stopped_n = stopped_s + run, stopped_n + 1
        return {"paused_n": int(gap.sum()), "paused_s": float(dt[gap].sum()),
                "stopped_n": stopped_n, "stopped_s": stopped_s, "source": "streams"}
    if elapsed_s and moving_s and elapsed_s > moving_s:
        return {"idle_s": float(elapsed_s - moving_s), "source": "summary"}
    return None


def running_dynamics(runs: pd.DataFrame) -> pd.DataFrame:
    """有步頻的戶外跑（跑步機配速不準），附配速，給步頻趨勢與配速對步頻的圖使用。"""
    metrics = ["cadence_spm", "stride_m"] + [m.col for m in DYNAMIC_METRICS]
    cols = ["date", "name", "distance_km", "pace_s_per_km"] + metrics
    r = runs[runs["type"].isin(EFFORT_RUN_TYPES)].copy()
    for c in metrics:
        r[c] = pd.to_numeric(r[c], errors="coerce")
    r = r.dropna(subset=["cadence_spm"])
    r = r[(r["distance_km"] > 0) & (r["moving_time_s"] > 0)]
    r["pace_s_per_km"] = r["moving_time_s"] / r["distance_km"]
    return r[cols].sort_values("date").reset_index(drop=True)


# ---------- 長跑的心率漂移（有氧脫鉤，Pa:HR decoupling） ----------

DECOUPLING_WARMUP_S = 600.0  # 前 10 分鐘心率還在爬升，不計入
DECOUPLING_MIN_S = 45 * 60.0  # 扣掉熱身後至少要有這麼長，前後半比較才有意義
DECOUPLING_RUN_MIN_S = 60 * 60.0  # 只看移動時間 60 分鐘以上的跑步
DECOUPLING_WEEKS = 8
DECOUPLING_RUNS = 3


def aerobic_decoupling(streams: dict[str, list] | None) -> float | None:
    """有氧脫鉤（%）：前半段與後半段「速度 ÷ 心率」的落差。

    同樣的配速，後半心率越飄越高（或同樣的心率後半越跑越慢），代表耐力還撐不住這個長度。
    一般以 5% 以內視為有氧耐力足夠（Friel）。只算移動中的資料，扣除前 10 分鐘熱身，以移動時間切成前後兩半。
    """
    if not streams:
        return None
    t, d, hr = streams.get("time"), streams.get("distance"), streams.get("heartrate")
    if not t or not d or not hr or not len(t) == len(d) == len(hr) or len(t) < 2:
        return None
    t, d, h = (np.asarray(x, dtype=float) for x in (t, d, hr))
    dt, dd, h = np.diff(t), np.diff(d), h[1:]
    speed = np.divide(dd, dt, out=np.zeros_like(dd), where=dt > 0)
    keep = (dt > 0) & (dt <= MAX_SAMPLE_GAP_S) & (speed >= MOVING_MIN_SPEED) & (h > 0)
    dt, dd, h = dt[keep], dd[keep], h[keep]
    moving = np.cumsum(dt)
    after = moving > DECOUPLING_WARMUP_S
    dt, dd, h, moving = dt[after], dd[after], h[after], moving[after]
    if dt.sum() < DECOUPLING_MIN_S:
        return None
    first = moving <= moving[0] + dt.sum() / 2

    def efficiency(mask) -> float:
        return (dd[mask].sum() / dt[mask].sum()) / (np.sum(h[mask] * dt[mask]) / dt[mask].sum())

    ef1, ef2 = efficiency(first), efficiency(~first)
    return float((ef1 - ef2) / ef1 * 100)


def decoupling_runs(runs: pd.DataFrame, today: date, weeks: int = DECOUPLING_WEEKS, n: int = DECOUPLING_RUNS) -> pd.DataFrame:
    """近 weeks 週內最長的 n 次戶外長跑（移動時間 60 分鐘以上），用來看心率漂移。"""
    since = pd.Timestamp(today) - pd.Timedelta(weeks=weeks)
    pick = runs[(runs["type"] == "Run") & (runs["date"] >= since) & (runs["moving_time_s"] >= DECOUPLING_RUN_MIN_S)]
    return pick.nlargest(n, "distance_km")
