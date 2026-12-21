"""產生模擬訓練資料（格式與 intervals.icu API 相同），用於沒有 API Key 時試用介面與測試。"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np

from .vdot import time_from_vdot, training_paces, vo2_at_velocity

HR_REST, HR_MAX = 50.0, 188.0


def _build_streams(segments: list[tuple[float, float]], vdot: float, rng: np.random.Generator) -> dict[str, list]:
    """segments：[(距離 m, 配速 s/km), ...] → 1 Hz 的 time / distance / heartrate 串流。"""
    speeds = []
    for dist, pace in segments:
        v = 1000.0 / pace
        n = int(round(dist / v))
        speeds.append(v * (1 + rng.normal(0, 0.03, n)))
    speed = np.clip(np.concatenate(speeds), 0.5, None)
    distance = np.cumsum(speed)
    time = np.arange(1, len(speed) + 1)

    frac = np.clip(np.array([vo2_at_velocity(s * 60) for s in speed]) / vdot, 0.3, 1.05)
    target = HR_REST + (HR_MAX - HR_REST) * frac
    hr = np.empty_like(target)
    hr[0] = HR_REST + 30
    for i in range(1, len(target)):  # 心率反應延遲（約 30 秒時間常數）
        hr[i] = hr[i - 1] + (target[i] - hr[i - 1]) / 30
    hr += np.linspace(0, 6, len(hr))  # 心率漂移
    hr += rng.normal(0, 1.5, len(hr))
    return {"time": time.tolist(), "distance": distance.round(1).tolist(), "heartrate": hr.round().tolist()}


def generate(today: date | None = None, weeks: int = 16, seed: int = 7) -> tuple[list[dict], dict[str, dict], list[dict]]:
    """回傳 (activities, streams_by_id, wellness)。模擬跑者 VDOT 由 46 進步到約 50。"""
    rng = np.random.default_rng(seed)
    today = today or date.today()
    start = today - timedelta(days=today.weekday()) - timedelta(weeks=weeks - 1)
    activities: list[dict] = []
    streams: dict[str, dict] = {}

    def add(day: date, name: str, segments: list[tuple[float, float]], vdot: float) -> None:
        s = _build_streams(segments, vdot, rng)
        aid = f"demo{len(activities) + 1}"
        streams[aid] = s
        hr = np.array(s["heartrate"])
        activities.append(
            {
                "id": aid,
                "start_date_local": datetime.combine(day, datetime.min.time()).replace(hour=6).isoformat(),
                "type": "Run",
                "name": name,
                "distance": s["distance"][-1],
                "moving_time": s["time"][-1],
                "average_heartrate": float(hr.mean()),
                "max_heartrate": float(hr.max()),
                "total_elevation_gain": float(rng.uniform(10, 80)),
                "average_cadence": (cad := float(rng.uniform(84, 90))),  # 單腳值，與 intervals.icu 相同
                "average_ground_contact_time": float(330 - 1.2 * cad + rng.normal(0, 6)),  # 毫秒；步頻高通常觸地短
                "average_vertical_oscillation": float(rng.normal(8.6, 0.4)),  # 公分
                # 模擬資料刻意不放垂直振幅比、觸地平衡、功率，展示「沒有的指標自動隱藏」
            }
        )

    for w in range(weeks):
        vdot = 46 + 4 * w / max(1, weeks - 1)
        p = training_paces(vdot)
        easy = (p["E"][0] + p["E"][1]) / 2
        monday = start + timedelta(weeks=w)
        if monday > today:
            break
        long_km = min(30, 14 + w * 1.2) if w % 4 != 3 else 14  # 每 4 週一次減量週
        plan = [
            (1, "間歇 5×1K", [(2000, easy)] + [(1000, p["I"]), (400, easy + 60)] * 5 + [(2000, easy)]),
            (2, "輕鬆跑", [(8000, easy)]),
            (3, "節奏跑", [(2000, easy), (6000, p["T"]), (2000, easy)]),
            (4, "恢復跑", [(6000, easy + 15)]),
            (6, "長跑", [(long_km * 1000, easy)]),
        ]
        if w == weeks - 4:  # 模擬一場 10K 比賽
            race_pace = time_from_vdot(vdot, 10000) / 10
            plan[2] = (5, "10K 比賽", [(2000, easy), (10000, race_pace), (1000, easy + 30)])
        for offset, name, segs in plan:
            day = monday + timedelta(days=offset)
            if day <= today:
                add(day, name, segs, vdot)

    wellness = []
    day = start
    ctl = atl = 30.0
    while day <= today:
        load = sum(a["moving_time"] / 3600 * 70 for a in activities if a["start_date_local"][:10] == day.isoformat())
        ctl += (load - ctl) / 42
        atl += (load - atl) / 7
        wellness.append({"id": day.isoformat(), "ctl": round(ctl, 1), "atl": round(atl, 1), "restingHR": int(rng.normal(50, 2)),
                         "vo2max": round(46 + 4 * (day - start).days / max(1, (today - start).days))})
        day += timedelta(days=1)
    return activities, streams, wellness
