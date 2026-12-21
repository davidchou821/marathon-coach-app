"""這次重跑的共用資料（Ctx）：使用者的選擇、載入的跑步資料與算出的 VDOT，明確傳給各個畫面函式。"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
from datetime import date, timedelta
from typing import Any

import pandas as pd

from marathon_coach import analysis, goals, predict

from . import prefs
from .auth import Auth


@dataclass
class Ctx:
    auth: Auth
    today: date
    # 使用者在側邊欄的選擇
    source: str
    api_key: str = field(repr=False)  # 不出現在錯誤訊息或 log 裡
    athlete_id: str
    history_weeks: int
    oldest: date  # 資料抓取範圍的第一天
    race: str
    race_date: date
    goal_text: str
    lookback: int
    min_hr_frac: float
    hr_method: str
    # 載入的資料
    runs: pd.DataFrame
    activity_log: pd.DataFrame
    wellness: list
    efforts: pd.DataFrame
    hr_vdot: pd.DataFrame
    hr_max: float
    hr_rest: float
    # 目前的 VDOT 與預測
    best: Any  # 近期 VDOT 最高的全力區段（pd.Series）或 None
    effort_vdot: float | None
    hr_current: tuple[float, int] | None
    hr_vdot_value: float | None
    vdot: float
    vdot_used: str
    stats: dict
    predictions: dict
    garmin_note: str  # 資料來源標示（沒有 Garmin 裝置的資料時為空字串）
    race_over: bool
    # 訓練目標：「比賽」或非比賽的目標（見 goals.GOAL_TYPES）；非比賽時 race_date 是計劃結束日
    goal_type: str = goals.RACE_FOCUS
    vo2_target: float = 0
    speed_dist: str = "5K"
    speed_goal_text: str = ""
    base_km: float = 0
    health_km: float = 0

    @property
    def racing(self) -> bool:
        return self.goal_type == goals.RACE_FOCUS

    @property
    def plan_key(self) -> str:
        """這份計劃屬於哪個目標：比賽距離，或非比賽的訓練目標（固定計劃時記下來，換目標就不沿用）。"""
        return self.race if self.racing else self.goal_type

    @property
    def plan_title(self) -> str:
        return f"{self.race}訓練計劃" if self.racing else f"訓練計劃：{self.goal_type}"

    @property
    def plan_slug(self) -> str:
        """下載檔名用。"""
        return self.plan_key.replace(" ", "").replace("／", "-")

    def plan_goal_s(self) -> float:
        """計劃用的目標時間（秒）；沒有時間目標的訓練目標回傳 0。格式不對時拋出 ValueError。"""
        if self.racing:
            return predict.parse_goal_time(self.goal_text, self.race)
        if self.goal_type == goals.FOCUS_SPEED:
            return goals.parse_time_goal(self.speed_goal_text, self.speed_dist)
        return 0.0

    def focus_kwargs(self) -> dict:
        """傳給 plan.generate_plan 的訓練目標參數（比賽時為空）。"""
        if self.racing:
            return {}
        km = self.base_km if self.goal_type == goals.FOCUS_BASE else self.health_km if self.goal_type == goals.FOCUS_HEALTH else 0
        return {"focus": self.goal_type, "focus_km": float(km) or None, "focus_dist": goals.SPEED_DISTS[self.speed_dist]}

    @cached_property
    def form(self) -> pd.DataFrame:
        """體能／疲勞／狀態（CTL／ATL／TSB）到今天為止的每日數值。"""
        return analysis.form_table(self.wellness or [], as_of=self.today)

    @cached_property
    def vo2max(self) -> dict | None:
        """手錶量到的最大攝氧量（最新值、日期、4 週前的值）；沒有資料時為 None。"""
        return analysis.vo2max_from_wellness(self.wellness or [], as_of=self.today)

    @property
    def tsb(self) -> float | None:
        return float(self.form["tsb"].iloc[-1]) if not self.form.empty else None

    def persist(self) -> None:
        prefs.persist_settings(self.auth, self.today)

def vdot_as_of(ctx: Ctx, day: date) -> float | None:
    """某天當時的 VDOT（與目前相同的來源選擇，只看那天以前的資料）；資料不足時回傳 None。"""
    if day >= ctx.today:
        return ctx.vdot
    b = analysis.current_vdot(ctx.efforts, day, ctx.lookback)
    e = float(b["vdot"]) if b is not None else None
    h = analysis.current_hr_vdot(ctx.hr_vdot, day, 4)
    h = h[0] if h else None
    if ctx.vdot_used == "兩者平均" and e is not None and h is not None:
        return (e + h) / 2
    if ctx.vdot_used == "心率推估":
        return h if h is not None else e
    return e if e is not None else h


def vdot_history(ctx: Ctx, since: date) -> list[tuple[date, float]]:
    """since 起每週一個點的 VDOT（與目前相同的來源選擇），最後一點是今天。"""
    days, d = [], ctx.today
    while d >= since and len(days) < 26:
        days.append(d)
        d -= timedelta(weeks=1)
    return [(d, v) for d in reversed(days) if (v := vdot_as_of(ctx, d)) is not None]


OUTLOOK_ICONS = {"success": "✅", "warning": "⚠️", "error": "❌"}
