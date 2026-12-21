from datetime import date, timedelta

import pytest

from marathon_coach import plan as P

TODAY = date(2026, 10, 3)  # 週六


def make(race="半馬", race_date=date(2026, 12, 27), goal=7200, vdot=40, weekly=30, long=12, days=4, **kw):
    return P.generate_plan(race, race_date, goal, vdot, weekly, long, days_per_week=days, today=TODAY, **kw)


def test_plan_starts_this_monday_and_ends_with_race():
    pl = make()
    assert pl.weeks[0].start == date(2026, 9, 28)  # TODAY 是週六，從本週一開始
    assert pl.weeks[-1].phase == "比賽週"
    race = pl.weeks[-1].workouts[-1]
    assert race.kind == "Race" and race.day == date(2026, 12, 27)
    assert len(pl.weeks) == 13  # 9/28 那週到 12/21 那週（比賽週）


@pytest.mark.parametrize("days", [3, 4, 5, 6])
@pytest.mark.parametrize("race,race_date,goal", [("半馬", date(2026, 12, 27), 7200), ("全馬", date(2027, 3, 7), 4 * 3600)])
def test_workouts_are_unique_days_within_week(days, race, race_date, goal):
    pl = make(race=race, race_date=race_date, goal=goal, days=days, weekly=40, long=16)
    for w in pl.weeks:
        dates = [x.day for x in w.workouts]
        assert len(dates) == len(set(dates)), f"week {w.index} has two workouts on one day"
        assert all(w.start <= d < w.start + timedelta(days=7) for d in dates)
        assert len(dates) <= days + (1 if w.phase == "比賽週" else 0)
        assert all(x.distance_km >= P.MIN_RUN_KM - 0.01 for x in w.workouts)


def test_volume_progression_and_cutbacks():
    pl = make(weekly=20, long=8, days=5)
    train = [w for w in pl.weeks if w.phase not in ("減量期", "比賽週")]
    assert any(w.cutback for w in train)
    for prev, cur in zip(train, train[1:]):
        if not cur.cutback and not prev.cutback:
            assert cur.target_km - prev.target_km <= max(prev.target_km * 0.1, P.WEEKLY_INCREASE_MIN_KM) + 1e-6
    assert all(w.long_km <= P.LONG_MAX_SHARE * w.target_km + 0.6 for w in train if not w.cutback)


def test_taper_reduces_volume():
    pl = make(race="全馬", race_date=date(2027, 3, 7), goal=4 * 3600, weekly=50, long=24, days=5)
    taper = [w for w in pl.weeks if w.phase in ("減量期", "比賽週")]
    assert len(taper) == 3
    assert taper[0].target_km > taper[1].target_km > taper[2].target_km


def test_long_run_never_regresses_outside_cutbacks():
    pl = make(race="全馬", race_date=date(2027, 3, 7), goal=4 * 3600, weekly=50, long=24, days=5)
    train = [w for w in pl.weeks if w.phase not in ("減量期", "比賽週") and not w.cutback]
    longs = [w.long_km for w in train]
    assert longs == sorted(longs)
    assert max(longs) <= P.target_long_km("全馬", 4 * 3600)


def test_quality_by_phase():
    pl = make(days=5, weekly=40, long=14)
    kinds = {w.phase: {x.kind for x in w.workouts} for w in pl.weeks if not w.cutback}
    assert "T" not in kinds["基礎期"] and "Strides" in kinds["基礎期"]
    assert {"T", "I"} <= kinds["強化期"]


def test_race_week_rest_day_before_race():
    pl = make(days=6)
    race_week = pl.weeks[-1]
    assert all(x.day < date(2026, 12, 26) for x in race_week.workouts if x.kind != "Race")


def test_too_close_race_raises():
    with pytest.raises(ValueError):
        make(race_date=date(2026, 10, 2))


def test_evaluate_and_exports():
    pl = make(weekly=20, long=10)
    checks = P.evaluate_plan(pl, 20)
    assert {c.title for c in checks} >= {"每週跑量增幅", "巔峰週跑量", "賽前減量"}
    ics = P.to_ics(pl)
    assert ics.startswith("BEGIN:VCALENDAR") and ics.count("BEGIN:VEVENT") == sum(len(w.workouts) for w in pl.weeks)
    assert "\r\n" in ics
    rows = P.to_rows(pl)
    assert rows[-1]["課表"].endswith("半馬比賽")


@pytest.mark.parametrize("weekly", [20, 35, 58, 80])
def test_quality_volume_within_daniels_limits(weekly):
    pl = make(days=5, weekly=weekly, long=14)
    quality = next(c for c in P.evaluate_plan(pl, weekly) if c.title.startswith("品質課量"))
    assert quality.ok, quality.detail


def test_day_cap_note_not_shown_when_already_above_cap():
    pl = make(goal=105 * 60, weekly=58, long=20, days=4)
    assert not any("最多安排" in n for n in pl.notes)


def test_custom_schedule_places_quality_away_from_long_run():
    sched = dict(P.custom_schedule([1, 3, 6], 6))
    assert sched == {1: "Q2", 3: "Q1", 6: "L"} or sched[6] == "L" and sched[3] == "Q1"
    sched5 = dict(P.custom_schedule([0, 2, 3, 5], 6))  # 長跑日不在清單中會自動加入
    assert sched5[6] == "L" and len(sched5) == 5
    q1 = next(d for d, s in sched5.items() if s == "Q1")
    assert P._gap(q1, 6) >= 2
    with pytest.raises(ValueError):
        P.custom_schedule([6], 6)


def test_generate_plan_with_custom_weekdays():
    pl = make(run_weekdays=[0, 2, 4], long_weekday=5, weekly=25, long=10)
    assert pl.days_per_week == 4
    for w in pl.weeks[:-1]:
        assert {x.day.weekday() for x in w.workouts} <= {0, 2, 4, 5}
        assert any(x.kind == "L" and x.day.weekday() == 5 for x in w.workouts)


def test_long_run_does_not_drop_far_below_recent_longest():
    pl = make(weekly=20.2, long=13.1, run_weekdays=[0, 1, 3], long_weekday=5)
    first = pl.weeks[0]
    assert first.long_km >= 13.1 * P.LONG_START_KEEP - 0.5
    share = next(c for c in P.evaluate_plan(pl, 20.2) if c.title == "長跑佔週跑量")
    assert share.ok, share.detail


def test_race_week_sharpener_three_to_four_days_before():
    pl = make(run_weekdays=[0, 1, 3, 5], long_weekday=5)
    sharpen = next(x for x in pl.weeks[-1].workouts if x.kind == "Sharpen")
    assert 3 <= (date(2026, 12, 27) - sharpen.day).days <= 4


def test_time_trial_replaces_workout_on_test_day():
    pl = make(run_weekdays=[1, 3, 5], long_weekday=5, weekly=20, long=13, test_day=date(2026, 10, 20))
    w1 = next(w for w in pl.weeks if w.start <= date(2026, 10, 20) < w.start + timedelta(days=7))
    on_day = [x for x in w1.workouts if x.day == date(2026, 10, 20)]
    assert len(on_day) == 1 and on_day[0].kind == "Test"
    assert any("5K" in n for n in w1.notes)
    inc = next(c for c in P.evaluate_plan(pl, 20) if c.title == "每週跑量增幅")
    assert inc.ok, inc.detail


def test_time_trial_on_non_run_day_is_added_and_ignored_outside_plan():
    pl = make(run_weekdays=[1, 3, 5], long_weekday=5, test_day=date(2026, 10, 14))
    assert any(x.kind == "Test" and x.day == date(2026, 10, 14) for w in pl.weeks for x in w.workouts)
    pl2 = make(run_weekdays=[1, 3, 5], long_weekday=5, test_day=date(2026, 9, 20))  # 計劃開始前
    assert not any(x.kind == "Test" for w in pl2.weeks for x in w.workouts)


def test_schedule_change_from_week_keeps_earlier_weeks():
    from datetime import date

    from marathon_coach.plan import generate_plan

    start = date(2026, 10, 5)
    kw = dict(long_weekday=5, run_weekdays=[1, 3, 5], start=start, today=start)
    base = generate_plan("半馬", date(2026, 12, 27), 7200, 36.0, 24.0, 12.0, **kw)
    changed = generate_plan(
        "半馬", date(2026, 12, 27), 7200, 36.0, 24.0, 12.0,
        schedule_changes=[(date(2026, 10, 28), [0, 1, 3, 5], 5)], **kw,
    )
    wd = lambda w: sorted(x.day.weekday() for x in w.workouts)  # noqa: E731
    # 10/26 那週之前不變
    for i in range(3):
        assert wd(changed.weeks[i]) == wd(base.weeks[i]) == [1, 3, 5]
    # 10/26 那週起改成週一二四六
    assert changed.weeks[3].start == date(2026, 10, 26)
    assert wd(changed.weeks[3]) == [0, 1, 3, 5]
    assert changed.days_per_week == 4
    assert any(x.kind == "L" and x.day.weekday() == 5 for x in changed.weeks[4].workouts)


def test_auto_tests_in_cutback_weeks():
    from datetime import date

    from marathon_coach.plan import generate_plan

    start = date(2026, 10, 5)
    kw = dict(long_weekday=5, run_weekdays=[1, 3, 5], start=start, today=start)
    pl = generate_plan("半馬", date(2026, 12, 27), 7200, 36.0, 24.0, 12.0,
                       test_day=date(2026, 10, 20), auto_tests=True, **kw)
    tests = [x.day for w in pl.weeks for x in w.workouts if x.kind == "Test"]
    assert tests[0] == date(2026, 10, 20)
    assert len(tests) >= 2
    for a, b in zip(tests, tests[1:]):
        assert (b - a).days >= 28
    for t in tests:
        assert (date(2026, 12, 27) - t).days >= 14
        wk = next(w for w in pl.weeks if w.start <= t < w.start + __import__("datetime").timedelta(days=7))
        assert wk.cutback or t == date(2026, 10, 20)
    off = generate_plan("半馬", date(2026, 12, 27), 7200, 36.0, 24.0, 12.0, test_day=date(2026, 10, 20), **kw)
    assert [x.day for w in off.weeks for x in w.workouts if x.kind == "Test"] == [date(2026, 10, 20)]


def test_plan_length_is_capped():
    start = date(2026, 10, 5)
    with pytest.raises(ValueError, match="超過上限"):
        P.generate_plan("全馬", start + timedelta(weeks=P.MAX_PLAN_WEEKS + 2), 4 * 3600, 40, 30, 12, start=start, today=start)
    P.generate_plan("全馬", start + timedelta(weeks=P.MAX_PLAN_WEEKS - 2, days=6), 4 * 3600, 40, 30, 12, start=start, today=start)


def test_five_k_test_paces_follow_vdot():
    """5K 測驗的手錶目標配速要依跑者的 VDOT 換算，不能是固定數字。"""
    from marathon_coach.vdot import time_from_vdot
    from marathon_coach.workouts import five_k_test

    def test_step(vdot):
        pl = make(vdot=vdot, test_day=date(2026, 10, 20))
        icu = next(x.icu for w in pl.weeks for x in w.workouts if x.kind == "Test")
        assert five_k_test(date(2026, 10, 20), vdot)["description"].endswith(icu)  # 單獨推送與計劃裡的是同一份
        return next(line for line in icu.splitlines() if " 5km " in line)

    slow, fast = test_step(35), test_step(60)
    assert slow != fast
    for vdot, line in ((35, slow), (60, fast)):
        lo, hi = line.split(" 5km ")[1].removesuffix("/km Pace").split("-")
        secs = [int(m) * 60 + int(sec) for m, sec in (x.split(":") for x in (lo, hi))]
        assert secs[1] < time_from_vdot(vdot, 5000) / 5 < secs[0]


FREEZE_TODAY = date(2026, 11, 2)  # 計劃第 9 週的週一：前 8 週已經結束
FREEZE_KW = dict(race="全馬", race_date=date(2027, 1, 17), goal_s=4 * 3600, vdot=45, current_weekly_km=40, current_long_km=18,
                 run_weekdays=[1, 3, 4, 6], long_weekday=6, start=date(2026, 9, 7), today=FREEZE_TODAY, auto_tests=True)


def make_frozen(**kw):
    return P.generate_plan(**{**FREEZE_KW, **kw})


def _signature(week):
    return [(w.day, w.kind, round(w.distance_km, 2), w.title) for w in week.workouts]


def test_frozen_weeks_reproduce_the_same_plan():
    """凍結後用同樣的設定重排：整份計劃（包含凍結之後的週）要和原本一模一樣。"""
    from marathon_coach import settings

    original = make_frozen()
    frozen = P.newly_ended_weeks(original, FREEZE_TODAY)
    assert [f["start"] for f in frozen] == [w.start for w in original.weeks[:8]]
    frozen = settings._parse(__import__("json").dumps({"x": settings._encode(frozen)}))["x"]  # 經過存檔再讀回來
    again = make_frozen(frozen=frozen)
    assert [w.frozen for w in again.weeks] == [True] * 8 + [False] * (len(again.weeks) - 8)
    for a, b in zip(original.weeks, again.weeks):
        assert (a.phase, a.cutback, round(a.km, 2), round(a.long_km, 2)) == (b.phase, b.cutback, round(b.km, 2), round(b.long_km, 2)), a.index
        assert _signature(a) == _signature(b)
        assert [w.description for w in a.workouts] == [w.description for w in b.workouts]  # 課沒變時說明照舊
    assert P.newly_ended_weeks(again, FREEZE_TODAY) == []  # 凍結過的不會再存一次


@pytest.mark.parametrize("change", [
    {"max_weekly_km": 45.0},  # 調低跑量上限
    {"goal_s": 4.5 * 3600},  # 改目標
    {"auto_tests": False},  # 關掉自動測驗
    {"race_date": date(2026, 12, 27)},  # 比賽提前
    {"vdot": 50},  # VDOT 進步（配速與長跑上限會變）
    {"schedule_changes": [(FREEZE_TODAY, [1, 3, 6], 6)]},  # 本週起改成每週 3 天
])
def test_changing_settings_does_not_rewrite_frozen_weeks(change):
    original = make_frozen()
    frozen = P.newly_ended_weeks(original, FREEZE_TODAY)
    unfrozen = make_frozen(**change)
    changed = make_frozen(**change, frozen=frozen)
    for a, b in zip(original.weeks[:8], changed.weeks[:8]):  # 已結束的 8 週：和當時一樣
        assert (a.phase, a.cutback, round(a.km, 2)) == (b.phase, b.cutback, round(b.km, 2)) and _signature(a) == _signature(b)
    if "max_weekly_km" in change:
        # 沒有凍結時，過去的週會被改寫（這就是要修的問題）；凍結後新的上限只作用在之後的週
        assert [round(w.km) for w in unfrozen.weeks[:8]] != [round(w.km) for w in original.weeks[:8]]
        assert all(w.km <= 45 + 1.5 for w in changed.weeks[8:])
    assert changed.weeks[-1].phase == "比賽週" and any(x.kind == "Race" for x in changed.weeks[-1].workouts)


def test_auto_adjust_leaves_frozen_weeks_alone():
    """已結束的週沒跑：自動調整只能動還沒結束的週，凍結的週維持當時的計劃。"""
    import pandas as pd

    from marathon_coach import adapt

    original = make_frozen()
    frozen = P.newly_ended_weeks(original, FREEZE_TODAY)
    runs = pd.DataFrame([], columns=["date", "distance_km"])
    pl, changes = adapt.auto_adjust(lambda ov: make_frozen(overrides=ov, frozen=frozen), runs, FREEZE_TODAY)
    assert [round(w.km, 2) for w in pl.weeks[:8]] == [round(w.km, 2) for w in original.weeks[:8]]
    assert changes and {c.week_index for c in changes} == {9}  # 只調整本週（第 9 週）
    assert pl.weeks[8].km < original.weeks[8].km


# ---------- 手動挪課 ----------
def _week_with(pl, kind):
    return next(w for w in pl.weeks if any(x.kind == kind for x in w.workouts) and w.phase != "比賽週")


def test_move_workout_to_rest_day():
    base = make(race="全馬", race_date=date(2027, 3, 7), goal=4.5 * 3600, weekly=32, long=17)
    week = _week_with(base, "T")
    t = next(x for x in week.workouts if x.kind == "T")
    rest = next(week.start + timedelta(days=i) for i in range(7)
                if week.start + timedelta(days=i) not in {x.day for x in week.workouts})
    moved = make(race="全馬", race_date=date(2027, 3, 7), goal=4.5 * 3600, weekly=32, long=17, moves=[(t.day, rest)])
    mw = moved.weeks[week.index - 1]
    mt = next(x for x in mw.workouts if x.kind == "T")
    assert mt.day == rest and mt.moved_from == t.day
    assert t.day not in {x.day for x in mw.workouts}  # 原本那天變成休息
    assert round(mw.km, 2) == round(week.km, 2)  # 週跑量不變
    assert [x.day for x in mw.workouts] == sorted(x.day for x in mw.workouts)
    # 推送：新的 id 帶原本的日期，原本那天的 id 不再出現（推送時會被當成過時的課刪掉、新課重新建立）
    ids = {e["external_id"] for e in P.to_events(moved, since=date(2020, 1, 1))}
    assert f"marathon-coach-plan-{rest.isoformat()}-from-{t.day.isoformat()}" in ids
    assert f"marathon-coach-plan-{t.day.isoformat()}" not in ids


def test_move_onto_another_workout_swaps_them_and_chains():
    kw = dict(race="全馬", race_date=date(2027, 3, 7), goal=4.5 * 3600, weekly=32, long=17)
    base = make(**kw)
    week = _week_with(base, "T")
    t = next(x for x in week.workouts if x.kind == "T")
    other = next(x for x in week.workouts if x is not t and x.kind != "Race")
    pl = make(**kw, moves=[(t.day, other.day)])
    days = {x.day: x for x in pl.weeks[week.index - 1].workouts}
    assert days[other.day].kind == "T" and days[other.day].moved_from == t.day
    assert days[t.day].title == other.title and days[t.day].moved_from == other.day
    # 挪回去：兩堂課都回到原本的日期，id 也恢復原狀
    back = make(**kw, moves=[(t.day, other.day), (other.day, t.day)])
    assert _signature(back.weeks[week.index - 1]) == _signature(week)
    assert all(x.moved_from is None for x in back.weeks[week.index - 1].workouts)


def test_invalid_moves_are_ignored():
    kw = dict(race="全馬", race_date=date(2027, 3, 7), goal=4.5 * 3600, weekly=32, long=17)
    base = make(**kw)
    week = base.weeks[1]
    first = week.workouts[0]
    race_week = base.weeks[-1]
    race = race_week.workouts[-1]
    moves = [
        (first.day, first.day + timedelta(days=7)),  # 跨週
        (race.day, race.day - timedelta(days=1)),  # 比賽不能挪
        (race.day - timedelta(days=1), race.day),  # 也不能把課挪到比賽那天
        (week.start + timedelta(days=next(i for i in range(7) if week.start + timedelta(days=i) not in {x.day for x in week.workouts})),
         first.day),  # 原本那天沒課
    ]
    pl = make(**kw, moves=moves)
    assert [_signature(w) for w in pl.weeks] == [_signature(w) for w in base.weeks]


def test_moves_survive_freezing():
    """挪過課的週結束後凍結，重排時仍是挪過的樣子（說明文字也保留）。"""
    original = make_frozen()
    week = original.weeks[7]
    t = next(x for x in week.workouts if x.kind in ("T", "I", "M", "Test"))
    rest = next(week.start + timedelta(days=i) for i in range(7)
                if week.start + timedelta(days=i) not in {x.day for x in week.workouts})
    moved = make_frozen(moves=[(t.day, rest)])
    frozen = P.newly_ended_weeks(moved, FREEZE_TODAY)
    again = make_frozen(moves=[(t.day, rest)], frozen=frozen)
    assert _signature(again.weeks[7]) == _signature(moved.weeks[7])
    assert all(x.description for x in again.weeks[7].workouts if x.kind != "Race")


def test_move_warnings_for_back_to_back_hard_days():
    pl = make(race="全馬", race_date=date(2027, 3, 7), goal=4.5 * 3600, weekly=32, long=17)
    week = _week_with(pl, "T")
    t = next(x for x in week.workouts if x.kind == "T")
    long_run = next(x for x in week.workouts if x.kind == "L")
    next_to_long = long_run.day - timedelta(days=1)
    if next_to_long != t.day and week.start <= next_to_long:
        assert P.move_warnings(week, t.day, next_to_long)
    easy = next(x for x in week.workouts if x.kind in ("E", "Strides") and abs((x.day - long_run.day).days) > 1
                and all(abs((x.day - y.day).days) > 1 for y in week.workouts if y.kind in P.HARD_KINDS and y is not t))
    assert P.move_warnings(week, t.day, easy.day) == []


# ---------- 非比賽目標 ----------
FOCUS_END = date(2026, 12, 27)  # 從 TODAY 那週起 13 週


def make_focus(focus, weekly=30, long=12, days=(1, 3, 6), **kw):
    return P.generate_plan("全馬", FOCUS_END, 0, 45, weekly, long, run_weekdays=list(days), today=TODAY, focus=focus, **kw)


@pytest.mark.parametrize("focus", P.FOCUSES)
@pytest.mark.parametrize("days", [(1, 3, 6), (1, 2, 4, 6), (0, 1, 2, 3, 5, 6)])
def test_focus_plans_have_no_taper_or_race(focus, days):
    pl = make_focus(focus, days=days, auto_tests=True)
    assert pl.focus == focus and pl.weeks[-1].start <= FOCUS_END < pl.weeks[-1].start + timedelta(days=7)
    assert not {w.phase for w in pl.weeks} & {"減量期", "比賽週"}
    kinds = {x.kind for w in pl.weeks for x in w.workouts}
    assert not kinds & {"Race", "Sharpen", "M"}
    for w in pl.weeks:
        assert len(w.workouts) <= len(days) and all(x.description and x.icu for x in w.workouts)
        if not any(x.kind == "Test" for x in w.workouts):  # 長跑是當週最長的一次
            assert w.long_km >= max(x.distance_km for x in w.workouts) - 0.5
    assert not any(c.title == "賽前減量" for c in P.evaluate_plan(pl, 30))


def test_vo2max_focus_has_weekly_intervals_with_rotating_reps():
    pl = make_focus(P.FOCUS_VO2MAX)
    hard = [w for w in pl.weeks if w.phase == "強化期" and not w.cutback]
    assert hard and all(sum(x.kind == "I" for x in w.workouts) == 1 for w in hard)
    assert len({x.title.split("×")[1] for w in hard for x in w.workouts if x.kind == "I"}) == 3  # 1 km／800 m／1.2 km 輪替
    assert all(not any(x.kind in ("I", "T") for x in w.workouts) for w in pl.weeks if w.cutback or w.phase == "基礎期")
    assert max(w.target_km for w in pl.weeks) <= 30 * 1.2 + 0.01  # 跑量只小幅增加
    two = make_focus(P.FOCUS_VO2MAX, days=(0, 1, 3, 4, 6))  # 跑步天數夠：再加一堂閾值跑
    assert any({"I", "T"} <= {x.kind for x in w.workouts} for w in two.weeks)


def test_speed_focus_mixes_threshold_and_intervals():
    pl = make_focus(P.FOCUS_SPEED, focus_dist=10000)
    assert [w.phase for w in pl.weeks][0] == "基礎期" and pl.weeks[-1].phase == "巔峰期"
    kinds = [x.kind for w in pl.weeks for x in w.workouts]
    assert "T" in kinds and "I" in kinds
    assert pl.long_target_km == P.SPEED_LONG_KM[10000] and make_focus(P.FOCUS_SPEED).long_target_km == P.SPEED_LONG_KM[5000]


def test_base_focus_builds_volume_without_quality():
    pl = make_focus(P.FOCUS_BASE, days=(0, 1, 3, 4, 6), focus_km=45)
    assert {w.phase for w in pl.weeks} == {"基礎期"}
    assert not {x.kind for w in pl.weeks for x in w.workouts} & {"T", "I"}
    assert max(w.target_km for w in pl.weeks) == pytest.approx(45) and pl.peak_km_cap == 45
    assert any(w.cutback for w in pl.weeks)


def test_health_focus_is_flat_and_easy():
    pl = make_focus(P.FOCUS_HEALTH)
    assert {w.phase for w in pl.weeks} == {P.HEALTH_PHASE} and not any(w.cutback for w in pl.weeks)
    assert {x.kind for w in pl.weeks for x in w.workouts} == {"E", "Strides", "L"}
    assert {round(w.target_km) for w in pl.weeks} == {30}
    assert not any(x.kind == "Test" for w in make_focus(P.FOCUS_HEALTH, auto_tests=True).weeks for x in w.workouts)
    lower = make_focus(P.FOCUS_HEALTH, focus_km=20)  # 想維持的量比現在少：直接從那個量開始
    assert {round(w.target_km) for w in lower.weeks} == {20}


def test_focus_plan_errors_and_frozen_weeks():
    with pytest.raises(ValueError, match="不支援"):
        make_focus("減重")
    with pytest.raises(ValueError, match="結束日已過"):
        P.generate_plan("全馬", TODAY - timedelta(days=1), 0, 45, 30, 12, today=TODAY, focus=P.FOCUS_HEALTH)
    # 已結束的週凍結後，改目標週跑量不會回頭改到它們
    later = TODAY + timedelta(weeks=3)
    kw = dict(start=P.plan_start(TODAY), days=(0, 1, 3, 4, 6))
    first = P.generate_plan("全馬", FOCUS_END, 0, 45, 30, 12, run_weekdays=list(kw["days"]), today=later, start=kw["start"], focus=P.FOCUS_BASE, focus_km=45)
    frozen = P.newly_ended_weeks(first, later)
    again = P.generate_plan("全馬", FOCUS_END, 0, 45, 30, 12, run_weekdays=list(kw["days"]), today=later, start=kw["start"], focus=P.FOCUS_BASE,
                            focus_km=60, frozen=frozen)
    assert len(frozen) == 3 and [_signature(w) for w in again.weeks[:3]] == [_signature(w) for w in first.weeks[:3]]
    assert max(w.target_km for w in again.weeks) > max(w.target_km for w in first.weeks)


def test_exports_neutralise_formula_and_line_injection():
    """已結束週的課表標題來自存檔：匯出時不能變成試算表公式，也不能在 .ics 冒充成另一個欄位。"""
    assert P._csv_safe('=HYPERLINK("http://evil.example","x")') == "'=HYPERLINK(\"http://evil.example\",\"x\")"
    for start in "=+-@\t\r\n":
        assert P._csv_safe(start + "x").startswith("'")
    assert P._csv_safe("輕鬆跑 8 km") == "輕鬆跑 8 km" and P._csv_safe("") == ""
    assert "\r" not in P._ics_escape("a\rATTACH:http://evil.example/x\rX-Y:1")
    assert P._ics_escape("a\r\nb") == "a\\nb"

    start = date(2026, 10, 5)
    pl = P.generate_plan("半馬", start + timedelta(weeks=8, days=6), 2 * 3600, 40, 30, 12, start=start, today=start)
    pl.weeks[0].workouts[0].title = '=HYPERLINK("http://evil.example","x")'
    pl.weeks[0].workouts[1].title = "a\rATTACH:http://evil.example/x"
    rows = P.to_rows(pl)
    assert rows[0]["課表"].startswith("'=") and not any(str(r["課表"])[:1] in "=+-@" for r in rows)
    ics = P.to_ics(pl)
    assert "\rATTACH" not in ics and all(not line.startswith("ATTACH") for line in ics.split("\r\n"))
