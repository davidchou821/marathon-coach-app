from datetime import date, timedelta

import pandas as pd

from marathon_coach import adapt
from marathon_coach.plan import generate_plan

START = date(2026, 10, 5)  # 週一


def make_plan(overrides=None):
    return generate_plan(
        "半馬", date(2026, 12, 27), 2 * 3600, 36.0, 20.0, 12.0,
        long_weekday=5, run_weekdays=[1, 3, 5], start=START, today=START, overrides=overrides,
    )


def runs_for(plan, week_idx, factor=1.0, skip_kinds=(), long_factor=None):
    """依課表產生實際跑步：factor 為距離比例，skip_kinds 的課不跑。"""
    rows = []
    for w in plan.weeks[week_idx].workouts:
        if w.kind in skip_kinds:
            continue
        f = long_factor if (long_factor is not None and w.kind == "L") else factor
        rows.append({"date": pd.Timestamp(w.day), "distance_km": round(w.distance_km * f, 1)})
    return rows


def df(rows):
    return pd.DataFrame(rows or [], columns=["date", "distance_km"])


def test_match_workouts_same_day_then_adjacent():
    pl = make_plan()
    wk = pl.weeks[0]
    days = [w.day for w in wk.workouts]
    # 第一堂晚一天跑、第二堂沒跑、第三堂（長跑）照跑
    rows = [
        {"date": pd.Timestamp(days[0] + timedelta(days=1)), "distance_km": wk.workouts[0].distance_km},
        {"date": pd.Timestamp(days[2]), "distance_km": wk.workouts[2].distance_km * 0.5},
    ]
    st = adapt.match_workouts(wk, df(rows), today=START + timedelta(days=7))
    assert st[days[0]][0] == adapt.DONE
    assert st[days[1]][0] == adapt.MISSED
    assert st[days[2]][0] == adapt.PARTIAL


def test_upcoming_not_marked_missed():
    pl = make_plan()
    wk = pl.weeks[0]
    st = adapt.match_workouts(wk, df([]), today=wk.start)
    assert all(v[0] == adapt.UPCOMING for v in st.values())


def test_shortfall_suggests_hold_and_override_applies():
    pl = make_plan()
    today = START + timedelta(days=8)  # 第 2 週的週二
    rows = runs_for(pl, 0, factor=0.75)
    sugs = adapt.suggest(pl, df(rows), today)
    hold = [s for s in sugs if s.title == "跑量不足，先不加量"]
    assert hold and hold[0].week_index == 3 and hold[0].override["km"] < pl.weeks[2].km
    pl2 = make_plan({3: hold[0].override})
    assert abs(pl2.weeks[2].target_km - hold[0].override["km"]) < 0.01
    assert pl2.weeks[1].target_km == pl.weeks[1].target_km  # 其他週不動
    assert pl2.weeks[3].target_km <= pl.weeks[3].target_km


def test_two_low_weeks_rebase():
    pl = make_plan()
    today = START + timedelta(days=15)  # 第 3 週
    rows = runs_for(pl, 0, factor=0.5) + runs_for(pl, 1, factor=0.5)
    sugs = adapt.suggest(pl, df(rows), today)
    assert any(s.title == "以實際跑量重新起算" and s.override for s in sugs)
    assert not any(s.title == "跑量不足，先不加量" for s in sugs)


def test_long_run_not_done_holds_distance():
    pl = make_plan()
    today = START + timedelta(days=8)
    rows = runs_for(pl, 0, long_factor=0.6)
    sugs = adapt.suggest(pl, df(rows), today)
    s = [x for x in sugs if x.title == "長跑沒跑完，維持原距離"]
    if pl.weeks[2].long_km > pl.weeks[0].long_km:
        assert s and s[0].override == {"long": round(pl.weeks[0].long_km, 1)}


def test_fatigue_and_good_week():
    pl = make_plan()
    today = START + timedelta(days=8)
    good = adapt.suggest(pl, df(runs_for(pl, 0)), today)
    assert [s.title for s in good] == ["上週執行得很好"]
    tired = adapt.suggest(pl, df(runs_for(pl, 0)), today, tsb=-35, resting_hr_delta=7)
    titles = [s.title for s in tired]
    assert "疲勞偏高" in titles and "靜止心率偏高" in titles


# ---------- 自動調整 ----------
def test_auto_adjust_no_change_when_plan_followed():
    base = make_plan()
    rows = runs_for(base, 0) + runs_for(base, 1) + runs_for(base, 2)
    pl, changes = adapt.auto_adjust(make_plan, df(rows), START + timedelta(days=22))
    assert changes == []
    assert [w.km for w in pl.weeks] == [w.km for w in base.weeks]


def test_auto_adjust_holds_after_short_week_and_keeps_past_weeks():
    base = make_plan()
    rows = runs_for(base, 0, factor=0.6)
    today = START + timedelta(days=8)  # 第 2 週
    pl, changes = adapt.auto_adjust(make_plan, df(rows), today)
    assert [c.kind for c in changes if c.kind != "long"] == ["hold"] and changes[0].week_index == 2
    assert pl.weeks[0].km == base.weeks[0].km  # 已過去的週不改寫
    assert pl.weeks[1].km <= base.weeks[0].km + 0.5 < base.weeks[1].km + 0.5
    assert pl.weeks[2].km <= base.weeks[2].km  # 之後從調整後的量繼續遞增
    # 同一週內多了新的跑步，本週課表不變
    more = rows + runs_for(pl, 1)[:1]
    pl_b, changes_b = adapt.auto_adjust(make_plan, df(more), today + timedelta(days=3))
    assert [w.km for w in pl_b.weeks] == [w.km for w in pl.weeks]
    assert [c.title for c in changes_b] == [c.title for c in changes]


def test_auto_adjust_rebases_after_two_low_weeks():
    base = make_plan()
    rows = runs_for(base, 0, factor=0.5) + runs_for(base, 1, factor=0.5)
    pl, changes = adapt.auto_adjust(make_plan, df(rows), START + timedelta(days=15))
    kinds = [c.kind for c in changes]
    assert "rebase" in kinds
    actual_avg = (sum(r["distance_km"] for r in rows)) / 2
    assert abs(pl.weeks[2].target_km - max(10.0, round(actual_avg * 1.1, 1))) < 0.11
    assert pl.weeks[2].km < base.weeks[2].km


def test_auto_adjust_returns_gently_after_week_off():
    base = make_plan()
    rows = runs_for(base, 0)  # 第 2 週完全沒跑
    pl, changes = adapt.auto_adjust(make_plan, df(rows), START + timedelta(days=15))
    assert [c.kind for c in changes if c.kind != "long"] == ["return"]
    assert abs(pl.weeks[2].target_km - round(base.weeks[1].km * adapt.RETURN_FACTOR, 1)) < 0.11


def test_auto_adjust_follows_runner_who_does_more():
    base = make_plan()
    rows = runs_for(base, 0, factor=1.3) + runs_for(base, 1, factor=1.3)
    pl, changes = adapt.auto_adjust(make_plan, df(rows), START + timedelta(days=15))
    assert [c.kind for c in changes] == ["up"]
    assert base.weeks[2].km < pl.weeks[2].target_km <= base.weeks[2].km * adapt.AHEAD_STEP + 0.1
    assert max(w.target_km for w in pl.weeks) <= pl.peak_km_cap + 0.1


def test_auto_adjust_respects_manual_and_missing_data():
    base = make_plan()
    rows = runs_for(base, 0, factor=0.6)
    today = START + timedelta(days=8)
    pl, changes = adapt.auto_adjust(make_plan, df(rows), today, manual={2: {"km": 25.0}})
    assert changes == [] and abs(pl.weeks[1].target_km - 25.0) < 0.01
    # 資料抓取範圍以前的週：不能當成沒跑
    pl, changes = adapt.auto_adjust(make_plan, df([]), START + timedelta(days=15), data_since=START + timedelta(days=14))
    assert changes == []


def test_ease_for_readiness_swaps_quality_sessions():
    pl = make_plan()
    q = next(w for wk in pl.weeks for w in wk.workouts if w.kind in ("T", "I", "M"))
    assert adapt.ease_for_readiness(pl, q.day, tsb=-10, resting_hr_delta=1) == []
    changes = adapt.ease_for_readiness(pl, q.day, tsb=-35)
    assert [c.kind for c in changes] == ["ease"]
    swapped = next(w for wk in pl.weeks for w in wk.workouts if w.day == q.day)
    assert swapped.kind == "E" and swapped.distance_km < q.distance_km
    assert sum(1 for wk in pl.weeks for w in wk.workouts if w.kind in ("T", "I", "M")) >= 1  # 之後的品質課不動


def test_pause_summary_separates_timer_pause_and_stops():
    from marathon_coach.analysis import pause_summary

    t, d = [], []
    dist = 0.0
    for s in range(0, 300):  # 跑 5 分鐘
        t.append(s); d.append(dist); dist += 3.0
    for s in range(300, 330):  # 停等 30 秒（計時沒停）
        t.append(s); d.append(dist)
    for s in range(450, 600):  # 中間按暫停 120 秒後繼續跑
        t.append(s); d.append(dist); dist += 3.0
    p = pause_summary({"time": t, "distance": d})
    assert p["paused_n"] == 1 and abs(p["paused_s"] - 121) < 2
    assert p["stopped_n"] == 1 and 25 <= p["stopped_s"] <= 31
    assert pause_summary({}, elapsed_s=3000, moving_s=2800) == {"idle_s": 200, "source": "summary"}
    assert pause_summary({}, 0, 0) is None


def test_workout_feedback_easy_and_threshold():
    from marathon_coach.plan import Workout
    from marathon_coach.vdot import training_paces

    paces = training_paces(34.7)  # E 約 6:50–7:30、T 約 5:42
    easy = Workout(START, "L", "長跑 13 km", 13.0, "")
    run = pd.Series({"distance_km": 13.0, "moving_time_s": 13 * 420, "avg_hr": 128.0})  # 7:00/km
    fb = adapt.workout_feedback(easy, run, None, paces, 165, {"idle_s": 95, "source": "summary"})
    assert fb[0].startswith("平均 7:00/km")
    assert any("配速在 E 範圍" in x for x in fb) and any("強度正確" in x for x in fb)
    assert any("暫停／停等共 1:35" in x for x in fb)

    fast = pd.Series({"distance_km": 8.0, "moving_time_s": 8 * 370, "avg_hr": 150.0})  # 6:10/km、91%
    fb = adapt.workout_feedback(Workout(START, "E", "輕鬆跑", 8.0, ""), fast, None, paces, 165)
    assert any("快" in x and "⚠️" in x for x in fb) and any("偏高" in x for x in fb)

    # 閾值課：用逐秒資料的最快 2 km 判斷
    t, d, dist = [], [], 0.0
    for s in range(0, 1200):
        t.append(s); d.append(dist); dist += 2.4  # 熱身 ~6:57/km
    for s in range(1200, 1200 + 690):
        t.append(s); d.append(dist); dist += 1000 / 342  # T 5:42/km
    thr = Workout(START, "T", "閾值跑", 8.0, "")
    r = pd.Series({"distance_km": dist / 1000, "moving_time_s": t[-1], "avg_hr": 140.0})
    fb = adapt.workout_feedback(thr, r, {"time": t, "distance": d}, paces, 165)
    assert any(x.startswith("✓ 最快 2 km") for x in fb)


def test_review_weeks_skips_weeks_before_fetched_data():
    """抓取範圍以前的週沒有跑步資料，不能整週標成「未跑」。"""
    plan = make_plan()
    today = plan.weeks[5].start + timedelta(days=2)
    since = plan.weeks[3].start
    runs = df(runs_for(plan, 3) + runs_for(plan, 4))
    reviews = adapt.review_weeks(plan, runs, today, data_since=since)
    assert sorted(reviews) == [4, 5, 6]  # 第 1–3 週早於資料範圍；第 7 週以後還沒開始
    assert reviews[4].ratio > 0.9 and adapt.MISSED not in {s for s, _ in reviews[4].status.values()}
    assert sorted(adapt.review_weeks(plan, runs, today)) == [1, 2, 3, 4, 5, 6]


def test_suggestions_follow_the_same_rules_as_auto_adjust():
    """只提建議的模式和自動調整用同一套規則（包含「中斷後先降量回歸」），差別只在建議作用於下一週、由使用者決定是否套用。"""
    base = make_plan()
    today = START + timedelta(days=8)  # 第 2 週；第 1 週完全沒跑
    runs = df([])
    _, changes = adapt.auto_adjust(make_plan, runs, today)
    assert [c.kind for c in changes if c.kind != "long"] == ["return"]
    sugs = [s for s in adapt.suggest(base, runs, today) if s.override]
    assert any(s.title == "中斷後先降量回歸" and s.level == "warning" for s in sugs)
    merged = {}
    for s in sugs:
        assert s.week_index == base.weeks[2].index  # 本週已經開始，建議作用在下一週
        merged.update(s.override)
    last = adapt.review_week(base.weeks[0], runs, today)
    assert merged == adapt._decide(base, last, None, base.weeks[2])[0]
    assert merged["km"] == round(base.weeks[0].km * adapt.RETURN_FACTOR, 1)


def test_plan_week_of():
    plan = make_plan()
    assert plan.week_of(START).index == 1 and plan.week_of(START + timedelta(days=13)).index == 2
    assert plan.week_of(START - timedelta(days=1)) is None
