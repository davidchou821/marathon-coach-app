"""依實際執行狀況檢查計劃：自動調整之後的課表（auto_adjust），或只產生建議由使用者決定是否套用（suggest）。

規則參考常見的教練原則（經驗法則，非研究定論）：
- 少跑的量不補回來；跑量不足時先不加量，連續明顯不足就以實際量重新起算。
- 長跑沒跑完就維持原距離，不往上加。
- 疲勞（狀態 TSB）過低時，品質課先改成輕鬆跑。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd

from .efforts import best_segment
from .plan import RACE_FOCUS, Plan, Week, soften
from .vdot import format_duration

DONE, PARTIAL, MISSED, UPCOMING = "完成", "部分", "未跑", ""
QUALITY_KINDS = {"T", "I", "M", "Test", "Sharpen", "Race"}

SHORTFALL_HOLD = 0.80  # 低於計劃 80%：下週不加量
SHORTFALL_REBASE = 0.70  # 連續兩週低於 70%：以實際量重新起算
LONG_DONE = 0.85  # 長跑達計劃 85% 視為完成
TSB_HIGH_RISK = -30
RESTING_HR_HIGH = 5  # 靜止心率比近 30 天中位數高這麼多 bpm：視為恢復不足
WEEK_OFF = 0.40  # 單週低於計劃 40%（生病、出差）：下週先回到上週計劃量的 RETURN_FACTOR
RETURN_FACTOR = 0.85
AHEAD = 1.10  # 連續兩週都跑到計劃的 110% 以上：下週跟上實際跑量
AHEAD_STEP = 1.10  # 往上調時，單週最多比原計劃多 10%
EASE_DAYS = 2  # 疲勞偏高時，今天起幾天內的品質課改成輕鬆跑


@dataclass
class WeekReview:
    week: Week
    planned_km: float
    actual_km: float
    planned_long: float
    actual_long: float
    status: dict[date, tuple[str, float]] = field(default_factory=dict)  # 課表日期 → (狀態, 實際 km)
    complete: bool = False  # 這週是否已經結束

    @property
    def ratio(self) -> float:
        return self.actual_km / self.planned_km if self.planned_km else 1.0

    @property
    def quality_missed(self) -> int:
        return sum(
            1 for w in self.week.workouts
            if w.kind in QUALITY_KINDS and self.status.get(w.day, (UPCOMING,))[0] == MISSED
        )


@dataclass
class Suggestion:
    level: str  # "info" / "warning" / "success"
    title: str
    detail: str
    week_index: int | None = None  # 會調整課表時，作用的週
    override: dict[str, float] | None = None


def _week_runs(runs: pd.DataFrame, week: Week) -> pd.DataFrame:
    start = pd.Timestamp(week.start)
    dates = pd.to_datetime(runs["date"])
    r = runs[(dates >= start) & (dates < start + timedelta(days=7))].copy()
    r["day"] = pd.to_datetime(r["date"]).dt.date
    return r.sort_values("date")


def matched_runs(week: Week, runs: pd.DataFrame, today: date) -> dict[date, pd.Series]:
    """把實際跑步對到課表：先配同一天，再配前後一天（每筆跑步只算一次）；回傳 課表日期 → 那筆跑步。"""
    r = _week_runs(runs, week).reset_index(drop=True)
    used: set[int] = set()
    picked: dict[date, int] = {}
    due = [w for w in sorted(week.workouts, key=lambda x: x.day) if w.day <= today]
    for offsets in ((0,), (-1, 1)):
        for w in due:
            if w.day in picked:
                continue
            for off in offsets:
                cands = [i for i in r.index if i not in used and r.at[i, "day"] == w.day + timedelta(days=off)]
                if cands:
                    picked[w.day] = max(cands, key=lambda i: float(r.at[i, "distance_km"]))
                    used.add(picked[w.day])
                    break
    return {day: r.loc[i] for day, i in picked.items()}


def match_workouts(week: Week, runs: pd.DataFrame, today: date) -> dict[date, tuple[str, float]]:
    """每堂課的完成狀態與實際距離。"""
    picked = matched_runs(week, runs, today)
    result: dict[date, tuple[str, float]] = {}
    for w in week.workouts:
        if w.day > today:
            result[w.day] = (UPCOMING, 0.0)
        elif w.day not in picked:
            result[w.day] = (UPCOMING if w.day == today else MISSED, 0.0)
        else:
            km = float(picked[w.day]["distance_km"])
            ratio = km / w.distance_km if w.distance_km else 1.0
            result[w.day] = (DONE if ratio >= 0.8 else PARTIAL, km)
    return result


def review_week(week: Week, runs: pd.DataFrame, today: date) -> WeekReview:
    r = _week_runs(runs, week)
    long_planned = max((w.distance_km for w in week.workouts if w.kind == "L"), default=0.0)
    return WeekReview(
        week=week,
        planned_km=week.km,
        actual_km=float(r["distance_km"].sum()),
        planned_long=long_planned,
        actual_long=float(r["distance_km"].max()) if not r.empty else 0.0,
        status=match_workouts(week, runs, today),
        complete=today >= week.start + timedelta(days=7),
    )


def review_weeks(plan: Plan, runs: pd.DataFrame, today: date, data_since: date | None = None) -> dict[int, WeekReview]:
    """已開始的每一週 → 執行狀況（以週次為 key）。

    data_since：跑步資料從哪天開始抓；更早開始的週沒有完整資料，不檢查（否則會整週被標成「未跑」）。
    """
    return {
        w.index: review_week(w, runs, today)
        for w in plan.weeks
        if w.start <= today and not (data_since and w.start < data_since)
    }


def _is_training(week: Week) -> bool:
    return week.phase not in ("減量期", "比賽週")


def suggest(plan: Plan, runs: pd.DataFrame, today: date, tsb: float | None = None,
            resting_hr_delta: float | None = None) -> list[Suggestion]:
    """檢查最近完成的一週（必要時含前一週），對下週提出建議。"""
    weeks = plan.weeks
    cur_week = plan.week_of(today)
    cur = weeks.index(cur_week) if cur_week else None
    out: list[Suggestion] = []

    if tsb is not None and tsb < TSB_HIGH_RISK:
        out.append(Suggestion(
            "warning", "疲勞偏高",
            f"狀態 TSB {tsb:+.0f}，低於 {TSB_HIGH_RISK}（高風險區）。接下來 2–3 天的品質課先改成輕鬆跑或休息，等狀態回到 −30 以上再恢復。",
        ))
    if resting_hr_delta is not None and resting_hr_delta >= RESTING_HR_HIGH:
        out.append(Suggestion(
            "warning", "靜止心率偏高",
            f"今天靜止心率比近 30 天中位數高 {resting_hr_delta:.0f} bpm，可能是疲勞、睡眠不足或快生病。今天的課建議改成輕鬆跑或休息。",
        ))

    if cur is None or cur == 0:
        return out
    last = review_week(weeks[cur - 1], runs, today)
    nxt_i = cur + 1  # 下週的 index（0 起算）
    if nxt_i >= len(weeks) or not _is_training(weeks[nxt_i]):
        if last.ratio < SHORTFALL_HOLD and plan.focus == RACE_FOCUS:
            out.append(Suggestion("info", "接近比賽", "已進入減量期，少跑的量不需要補，照減量計劃執行即可。"))
        return out
    nxt = weeks[nxt_i]

    # 跑量與長跑要不要調整，和自動調整用同一套規則（_decide）；這裡只提出建議，由使用者決定是否套用
    prev = review_week(weeks[cur - 2], runs, today) if cur >= 2 else None
    override, why = _decide(plan, last, prev, nxt)
    for kind, title, reason in why:
        if kind == "long":
            part, effect = {"long": override["long"]}, f"長跑 {override['long']:.1f} km（原本 {nxt.long_km:.1f} km）"
        else:
            part, effect = {"km": override["km"]}, f"週跑量 {override['km']:.1f} km（原本 {nxt.km:.1f} km）"
        level = "warning" if kind in ("rebase", "return") else "info"
        out.append(Suggestion(level, title, f"{reason}建議下週（第 {nxt.index} 週）{effect}。", nxt.index, part))

    if last.quality_missed:
        out.append(Suggestion(
            "info", "品質課沒跑到",
            f"上週有 {last.quality_missed} 堂品質課（閾值／間歇／配速）沒跑。不用補，下週照排定的品質課跑就好；"
            "如果常常排不進去，可以把品質課換到比較有空的那天。",
        ))

    if not out and last.ratio >= 0.95 and not last.quality_missed:
        out.append(Suggestion("success", "上週執行得很好", f"上週完成 {last.actual_km:.1f} km（{last.ratio:.0%}），照計劃繼續。"))
    return out


# ---------- 自動調整 ----------
@dataclass
class Change:
    """一筆自動調整：哪一週、為什麼、調了什麼。"""
    week_index: int
    kind: str  # "rebase" / "return" / "hold" / "long" / "up" / "ease"
    title: str
    detail: str
    override: dict[str, float] | None = None


def _decide(plan: Plan, last: WeekReview, prev: WeekReview | None, nxt: Week) -> tuple[dict[str, float], list[tuple[str, str, str]]]:
    """看剛結束的一週（與前一週），決定下一週要不要調整。回傳 (override, [(kind, 標題, 原因)])。"""
    ov: dict[str, float] = {}
    why: list[tuple[str, str, str]] = []
    done = f"完成 {last.actual_km:.1f} / {last.planned_km:.1f} km（{last.ratio:.0%}）"

    if prev and last.ratio < SHORTFALL_REBASE and prev.ratio < SHORTFALL_REBASE:
        base = max(10.0, round((last.actual_km + prev.actual_km) / 2 * 1.1, 1))
        if base < nxt.km - 0.5:
            ov["km"] = base
            why.append(("rebase", "以實際跑量重新起算",
                        f"前兩週只完成計劃的 {prev.ratio:.0%}、{last.ratio:.0%}，改以實際平均量 +10% 重新起算，之後再逐週遞增。"))
    if not ov and last.ratio < WEEK_OFF:
        back = round(max(10.0, last.planned_km * RETURN_FACTOR), 1)
        if back < nxt.km - 0.5:
            ov["km"] = back
            why.append(("return", "中斷後先降量回歸", f"第 {last.week.index} 週幾乎沒跑（{done}），先以較低的量恢復，少跑的不補。"))
    if not ov and last.ratio < SHORTFALL_HOLD and not last.week.cutback:
        hold = round(min(nxt.km, last.planned_km), 1)
        if hold < nxt.km - 0.5:
            ov["km"] = hold
            why.append(("hold", "跑量不足，先不加量", f"第 {last.week.index} 週{done}。少跑的不用補，先維持同樣的量。"))
    if (not ov and prev and last.ratio >= AHEAD and prev.ratio >= AHEAD
            and not (last.week.cutback or prev.week.cutback or nxt.cutback)):
        up = round(min((last.actual_km + prev.actual_km) / 2, nxt.km * AHEAD_STEP, plan.peak_km_cap), 1)
        if up > nxt.km + 0.5:
            ov["km"] = up
            why.append(("up", "跑得比計劃多，跟上實際跑量",
                        f"前兩週都跑到計劃的 {prev.ratio:.0%}、{last.ratio:.0%}，跑量往上調（單週最多 +10%，不超過巔峰上限）。"))

    if last.planned_long and last.actual_long < last.planned_long * LONG_DONE and nxt.long_km > last.planned_long:
        keep = round(last.planned_long, 1)
        if "km" in ov:  # 同時降量時，長跑不超過週跑量的一半
            keep = round(min(keep, max(5.0, ov["km"] * 0.5)), 1)
        ov["long"] = keep
        why.append(("long", "長跑沒跑完，維持原距離",
                    f"第 {last.week.index} 週長跑計劃 {last.planned_long:.1f} km，最長只跑 {last.actual_long:.1f} km；完成後再往上加。"))
    return ov, why


def auto_adjust(
    build: Callable[[dict[int, dict[str, float]]], Plan],
    runs: pd.DataFrame,
    today: date,
    data_since: date | None = None,
    manual: dict[int, dict[str, float]] | None = None,
) -> tuple[Plan, list[Change]]:
    """依每一週的實際執行結果，自動調整下一週（之後各週從調整後的量繼續遞增）。

    build(overrides) 重新產生計劃。由第 1 週依序檢查每個已結束的週，所以某一週的課表只取決於它之前的資料：
    已經過去的週不會被改寫，同一週在週間也不會變動（每週一依上週結果更新一次）。
    manual：使用者手動指定的週（優先，不自動覆蓋）；data_since 以前的週沒有資料，不檢查。
    已凍結的週（Week.frozen，計劃已定案）不會再被調整；它們的執行結果仍用來決定之後的週。
    """
    manual = {int(k): dict(v) for k, v in (manual or {}).items()}
    overrides = {k: dict(v) for k, v in manual.items()}
    plan = build(overrides)
    changes: list[Change] = []
    for i in range(len(plan.weeks) - 1):
        week = plan.weeks[i]
        if today < week.start + timedelta(days=7):
            break
        nxt = plan.weeks[i + 1]
        if (data_since and week.start < data_since) or not _is_training(nxt) or nxt.index in manual or nxt.frozen:
            continue
        last = review_week(week, runs, today)
        prev_ok = i >= 1 and not (data_since and plan.weeks[i - 1].start < data_since)
        prev = review_week(plan.weeks[i - 1], runs, today) if prev_ok else None
        ov, why = _decide(plan, last, prev, nxt)
        if not ov:
            continue
        before_km, before_long = nxt.km, nxt.long_km
        overrides[nxt.index] = ov
        plan = build(overrides)
        after = plan.weeks[i + 1]
        for kind, title, reason in why:
            if kind == "long":
                effect = f"長跑 {before_long:.1f} → {after.long_km:.1f} km"
            else:
                effect = f"週跑量 {before_km:.1f} → {after.km:.1f} km"
            changes.append(Change(after.index, kind, title, f"{reason}（第 {after.index} 週{effect}）", ov))
    return plan, changes


def ease_for_readiness(plan: Plan, today: date, tsb: float | None = None,
                       resting_hr_delta: float | None = None) -> list[Change]:
    """疲勞（TSB）過低或靜止心率偏高時，把今天起 EASE_DAYS 天內的品質課改成輕鬆跑（直接修改 plan）。"""
    reasons = []
    if tsb is not None and tsb < TSB_HIGH_RISK:
        reasons.append(f"狀態 TSB {tsb:+.0f}（低於 {TSB_HIGH_RISK}）")
    if resting_hr_delta is not None and resting_hr_delta >= RESTING_HR_HIGH:
        reasons.append(f"靜止心率比平常高 {resting_hr_delta:.0f} bpm")
    if not reasons:
        return []
    out = []
    for old, new in soften(plan, today, today + timedelta(days=EASE_DAYS - 1)):
        week = plan.week_of(new.day)
        out.append(Change(
            week.index, "ease", "疲勞偏高，品質課改成輕鬆跑",
            f"{'、'.join(reasons)}：{new.day:%m/%d}「{old.title}」改成「{new.title}」，等恢復後再跑品質課。",
        ))
    return out


# ---------- 單堂課回饋 ----------
E_KINDS = {"E", "Strides", "L"}
# 品質課：用逐秒資料找出這段距離的最快區段，和目標配速比較（容許秒數）
QUALITY_SEGMENT = {"T": ("T", 2000.0, 8), "I": ("I", 1000.0, 8), "M": ("M", 3000.0, 10)}
E_HR_MAX_FRAC = 0.79  # Daniels：E 約 65–79% 最大心率
E_HR_WARN_FRAC = 0.84


def workout_feedback(w, run: pd.Series, streams: dict | None, paces: dict, hr_max: float | None,
                     pauses: dict | None = None) -> list[str]:
    """一堂課跑完後的回饋：配速、心率是否符合這堂課的目的，以及暫停／停等。"""
    out: list[str] = []
    km, moving = float(run.get("distance_km") or 0), float(run.get("moving_time_s") or 0)
    pace = moving / km if km and moving else None
    hr = run.get("avg_hr")
    hr = float(hr) if hr is not None and not pd.isna(hr) else None
    if pace:
        out.append(f"平均 {format_duration(pace)}/km" + (f"．心率 {hr:.0f}" if hr else ""))

    if w.kind in E_KINDS and pace:
        fast, slow = paces["E"]
        if pace < fast - 10:
            out.append(f"⚠️ 配速比 E（{format_duration(fast)}–{format_duration(slow)}）快，輕鬆跑可以再放慢")
        elif pace > slow + 20:
            out.append("✓ 比 E 配速慢，輕鬆跑慢一點沒關係")
        else:
            out.append("✓ 配速在 E 範圍")
        if hr and hr_max:
            frac = hr / hr_max
            if frac <= E_HR_MAX_FRAC:
                out.append(f"✓ 心率 {frac:.0%} 最大心率，強度正確")
            elif frac <= E_HR_WARN_FRAC:
                out.append(f"⚠️ 心率 {frac:.0%} 最大心率，略高於輕鬆跑（≤ 79%）")
            else:
                out.append(f"⚠️ 心率 {frac:.0%} 最大心率，偏高，下次放慢")
    elif w.kind in QUALITY_SEGMENT:
        key, dist, tol = QUALITY_SEGMENT[w.kind]
        target = paces[key]
        seg = best_segment(streams.get("time"), streams.get("distance"), dist) if streams and streams.get("time") else None
        if seg:
            p = seg.time_s / (dist / 1000)
            label = f"最快 {dist / 1000:g} km {format_duration(p)}/km（{key} 目標 {format_duration(target)}）"
            if p < target - tol:
                out.append(f"⚠️ {label}，偏快，{'容易跑成間歇' if key == 'T' else '小心太累'}")
            elif p > target + tol:
                out.append(f"⚠️ {label}，偏慢")
            else:
                out.append(f"✓ {label}")
    elif w.kind == "Test":
        seg = best_segment(streams.get("time"), streams.get("distance"), 5000.0) if streams and streams.get("time") else None
        if seg:
            out.append(f"5K 成績 {format_duration(seg.time_s)}（{format_duration(seg.time_s / 5)}/km）")

    if pauses:
        if pauses.get("source") == "streams":
            parts = []
            if pauses["paused_n"]:
                parts.append(f"計時暫停 {pauses['paused_n']} 次、共 {format_duration(pauses['paused_s'])}")
            if pauses["stopped_n"]:
                parts.append(f"停等（沒按暫停）{pauses['stopped_n']} 次、共 {format_duration(pauses['stopped_s'])}")
            out.append("⏸ " + "；".join(parts) if parts else "⏸ 全程沒有暫停或停等")
        elif pauses.get("idle_s", 0) >= 30:
            out.append(f"⏸ 暫停／停等共 {format_duration(pauses['idle_s'])}（不影響配速計算）")
    return out
