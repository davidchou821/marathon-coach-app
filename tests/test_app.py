"""整個 Streamlit App 的冒煙測試（模擬資料，不連網）。"""

import os
from datetime import date, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from marathon_coach import settings as user_settings

APP = Path(__file__).parent.parent / "app.py"


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    for k in ("INTERVALS_API_KEY", "INTERVALS_ATHLETE_ID", "APP_PASSWORD", "SETTINGS_STORE", "TIMEZONE"):
        monkeypatch.setenv(k, "")
    monkeypatch.setenv("MARATHON_COACH_SETTINGS", str(tmp_path / "user_settings.json"))  # 不要蓋掉本機設定


def _app():
    return AppTest.from_file(str(APP), default_timeout=60)


def test_demo_runs_without_password():
    at = _app().run()
    assert not at.exception
    assert any("Marathon Coach" in t.value for t in at.title)
    # 資料檢查：列出最近納入的跑步，以及每一筆用在哪些計算
    check = [e for e in at.expander if e.label.startswith("資料檢查")][0]
    assert any("最近納入的跑步" in m.value for m in check.markdown)
    table = [d.value for d in check.dataframe if "用在哪裡" in d.value.columns][0]
    assert len(table) == 10 and table["用在哪裡"].str.startswith("跑量與課表 ✓").all()


def test_password_gate(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "secret")
    at = _app().run()
    assert len(at.text_input) == 1 and not at.sidebar.radio  # 只有密碼欄
    at.text_input[0].input("wrong").run()
    assert at.error and "不正確" in at.error[0].value
    at.text_input[0].input(" secret ").run()  # 前後空白不影響
    assert not at.exception and at.sidebar.radio


def test_settings_restored_from_intervals(monkeypatch):
    race_day = date.today() + timedelta(days=60)
    stored = {"race": "半馬", "race_date": race_day}
    monkeypatch.setenv("INTERVALS_API_KEY", "k")
    monkeypatch.setenv("INTERVALS_ATHLETE_ID", "i1")
    monkeypatch.setattr(user_settings, "load_remote", lambda client: dict(stored))
    saved = []
    monkeypatch.setattr(user_settings, "save_remote", lambda client, values: saved.append(values))
    at = _app()
    at.session_state["source"] = "模擬資料（試用）"
    at.run()
    assert at.session_state["race"] == "半馬"
    assert at.session_state["race_date"] == race_day
    assert any("同步到 intervals.icu" in c.value for c in at.sidebar.caption)


def test_fixed_plan_keeps_start_date():
    monday = date.today() - timedelta(days=date.today().weekday())
    start = monday - timedelta(weeks=3)
    at = _app()
    at.session_state["source"] = "模擬資料（試用）"
    at.session_state["race"] = "半馬"
    at.session_state["race_date"] = monday + timedelta(weeks=12, days=6)
    at.session_state["goal_半馬"] = "1:55:00"
    at.session_state["plan_anchor"] = {"race": "半馬", "start": start, "km": 20.0, "long_km": 10.0}
    at.run()
    assert not at.exception
    assert any("計劃已固定" in s.value for s in at.success)
    week_titles = [e.label for e in at.expander if e.label.startswith("第 1 週")]
    assert week_titles and f"{start:%m/%d}" in week_titles[0]
    assert any(m.label == "起始週跑量" and m.value == "20.0 km" for m in at.metric)


def test_fix_plan_button_stores_anchor():
    at = _app()
    at.session_state["source"] = "模擬資料（試用）"
    at.run()
    btn = [b for b in at.button if b.label == "固定計劃"]
    assert btn
    btn[0].click().run()
    anchor = at.session_state["plan_anchor"]
    assert anchor["start"] == date.today() - timedelta(days=date.today().weekday())
    assert any("計劃已固定" in s.value for s in at.success)


def test_fixed_plan_keeps_past_test_day():
    monday = date.today() - timedelta(days=date.today().weekday())
    start = monday - timedelta(weeks=1)
    test_day = start + timedelta(days=1)  # 已經過去的測驗日
    at = _app()
    at.session_state["source"] = "模擬資料（試用）"
    at.session_state["race"] = "半馬"
    at.session_state["race_date"] = monday + timedelta(weeks=10, days=6)
    at.session_state["goal_半馬"] = "1:55:00"
    at.session_state["plan_anchor"] = {"race": "半馬", "start": start, "km": 19.0, "long_km": 11.0, "test_day": test_day}
    at.run()
    assert not at.exception
    week1 = [e for e in at.expander if e.label.startswith("第 1 週")][0]
    assert f"{start:%m/%d}" in week1.label
    cards = " ".join(m.value for m in week1.markdown)
    assert f"{test_day:%m/%d}" in cards and "5K 全力測驗" in cards


def test_apply_and_undo_suggestion(monkeypatch):
    from marathon_coach import adapt

    monday = date.today() - timedelta(days=date.today().weekday())
    start = monday - timedelta(weeks=2)
    target_week = 4
    monkeypatch.setattr(adapt, "suggest", lambda *a, **k: [
        adapt.Suggestion("info", "上週跑量不足", "測試用建議", target_week, {"km": 15.0}),
    ])
    at = _app()
    at.session_state["source"] = "模擬資料（試用）"
    at.session_state["race"] = "半馬"
    at.session_state["race_date"] = monday + timedelta(weeks=12, days=6)
    at.session_state["goal_半馬"] = "1:55:00"
    at.session_state["plan_anchor"] = {"race": "半馬", "start": start, "km": 30.0, "long_km": 12.0}
    at.session_state["auto_tests"] = False  # 只看調整本身，不讓自動測驗改變該週跑量
    at.session_state["auto_adapt"] = False  # 手動模式：只提建議
    at.run()
    assert not at.exception
    assert any("執行狀況與建議" in m.value for m in at.markdown)
    [b for b in at.button if b.label == "套用這個調整"][0].click().run()
    assert at.session_state["plan_anchor"]["adjust"] == {str(target_week): {"km": 15.0}}
    wk = [e for e in at.expander if e.label.startswith(f"第 {target_week} 週")][0]
    assert "· 15 km" in wk.label or "· 14 km" in wk.label or "· 16 km" in wk.label
    [b for b in at.button if b.label == "全部撤銷"][0].click().run()
    assert at.session_state["plan_anchor"]["adjust"] == {}


def test_schedule_change_from_next_week():
    monday = date.today() - timedelta(days=date.today().weekday())
    nxt = monday + timedelta(weeks=1)
    at = _app()
    at.session_state["source"] = "模擬資料（試用）"
    at.session_state["race"] = "半馬"
    at.session_state["race_date"] = monday + timedelta(weeks=10, days=6)
    at.session_state["goal_半馬"] = "2:00:00"
    at.session_state["run_days"] = [1, 3, 5]
    at.session_state["long_day"] = 5
    at.session_state["plan_anchor"] = {"race": "半馬", "start": monday - timedelta(weeks=2), "km": 23.0, "long_km": 11.0}
    at.run()
    assert not at.exception
    ms = [m for m in at.multiselect if m.label == "新的跑步日"][0]
    ms.set_value([0, 1, 3, 5])
    [b for b in at.button if b.label == "加入變更"][0].click().run()
    assert not at.exception
    sched = at.session_state["plan_anchor"]["schedules"]
    assert sched == [{"from": nxt, "run_days": [0, 1, 3, 5], "long_day": 5}]
    this_w = [e for e in at.expander if f"· {monday:%m/%d}–" in e.label][0]
    next_w = [e for e in at.expander if f"· {nxt:%m/%d}–" in e.label][0]
    this_txt = " ".join(m.value for m in this_w.markdown)
    next_txt = " ".join(m.value for m in next_w.markdown)
    assert f"{monday:%m/%d}（一）" not in this_txt
    assert f"{nxt:%m/%d}（一）" in next_txt


def test_fixed_plan_shows_goal_outlook():
    monday = date.today() - timedelta(days=date.today().weekday())
    start = monday - timedelta(weeks=5)
    at = _app()
    at.session_state["source"] = "模擬資料（試用）"
    at.session_state["race"] = "半馬"
    at.session_state["race_date"] = monday + timedelta(weeks=6, days=6)
    at.session_state["goal_半馬"] = "1:30:00"
    at.session_state["plan_anchor"] = {"race": "半馬", "start": start, "km": 20.0, "long_km": 10.0, "vdot": 40.0}
    at.run()
    assert not at.exception
    assert any("起始 VDOT 40.0" in s.value for s in at.success)
    texts = " ".join(m.value for m in at.markdown)
    assert "目標達成預測" in texts and "達標機率" in texts
    labels = {m.label for m in at.metric}
    assert {"比賽日預估", "比賽日 VDOT", "目前進度"} <= labels
    assert "目標達成預測：" in texts  # 計劃評估也引用同一個判定


def test_auto_adapt_adjusts_plan_and_can_be_turned_off():
    """模擬跑者的實際跑量遠高於起始 20 km 的計劃 → 自動把之後的週往上調；關閉後回到原計劃並改為建議模式。"""
    monday = date.today() - timedelta(days=date.today().weekday())

    def run(auto: bool):
        Path(os.environ["MARATHON_COACH_SETTINGS"]).unlink(missing_ok=True)  # 兩次各自從頭開始（不帶上一次凍結的週）
        at = _app()
        at.session_state["source"] = "模擬資料（試用）"
        at.session_state["race"] = "半馬"
        at.session_state["race_date"] = monday + timedelta(weeks=8, days=6)
        at.session_state["goal_半馬"] = "1:40:00"
        at.session_state["auto_tests"] = False
        at.session_state["auto_adapt"] = auto
        at.session_state["plan_anchor"] = {"race": "半馬", "start": monday - timedelta(weeks=3), "km": 20.0, "long_km": 10.0}
        at.run()
        assert not at.exception
        texts = " ".join(m.value for m in at.markdown)
        km = {int(e.label.split()[1]): int(e.label.rsplit("·", 1)[1].split()[0]) for e in at.expander if e.label.startswith("第 ")}
        return texts, km, " ".join(i.value for i in at.info)

    texts, km, infos = run(True)
    assert "執行狀況與自動調整" in texts
    assert "跟上實際跑量" in infos + texts  # 本週以前的調整收在「較早的自動調整」
    texts_off, km_off, _ = run(False)
    assert "執行狀況與建議" in texts_off
    assert km[4] > km_off[4]
    assert km[1] == km_off[1] and km[2] == km_off[2]  # 已經過去、還沒有依據的週不變


def test_old_fixed_plan_backfills_start_vdot():
    monday = date.today() - timedelta(days=date.today().weekday())
    at = _app()
    at.session_state["source"] = "模擬資料（試用）"
    at.session_state["race"] = "半馬"
    at.session_state["plan_anchor"] = {"race": "半馬", "start": monday - timedelta(weeks=2), "km": 20.0, "long_km": 10.0}
    at.run()
    assert not at.exception
    assert isinstance(at.session_state["plan_anchor"]["vdot"], float)


def _anchored_app(schedules=None):
    monday = date.today() - timedelta(days=date.today().weekday())
    at = _app()
    at.session_state["source"] = "模擬資料（試用）"
    at.session_state["race"] = "半馬"
    at.session_state["race_date"] = monday + timedelta(weeks=8, days=6)
    at.session_state["goal_半馬"] = "2:00:00"
    at.session_state["run_days"] = [1, 3, 5]
    at.session_state["long_day"] = 5
    at.session_state["plan_anchor"] = {
        "race": "半馬", "start": monday - timedelta(weeks=4), "km": 23.0, "long_km": 11.0,
        "schedules": schedules or [],
    }
    return at, monday


def test_settings_show_current_schedule_after_change():
    monday = date.today() - timedelta(days=date.today().weekday())
    at, _ = _anchored_app([{"from": monday - timedelta(weeks=2), "run_days": [1, 3, 6], "long_day": 6}])
    at.run()
    assert not at.exception
    assert at.multiselect(key="run_days").value == [1, 3, 6]
    assert at.selectbox(key="long_day").value == 6
    assert at.session_state["plan_anchor"]["base"] == {"run_days": [1, 3, 5], "long_day": 5}


def test_editing_schedule_on_fixed_plan_applies_from_this_week():
    at, monday = _anchored_app()
    at.run()
    at.selectbox(key="long_day").set_value(4).run()
    at.multiselect(key="run_days").set_value([0, 2, 4]).run()
    assert not at.exception
    anchor = at.session_state["plan_anchor"]
    assert anchor["base"] == {"run_days": [1, 3, 5], "long_day": 5}
    assert anchor["schedules"] == [{"from": monday, "run_days": [0, 2, 4], "long_day": 4}]
    assert at.multiselect(key="run_days").value == [0, 2, 4]
    last_w = [e for e in at.expander if f"· {monday - timedelta(weeks=1):%m/%d}–" in e.label][0]
    assert f"{monday - timedelta(days=2):%m/%d}（六）" in " ".join(m.value for m in last_w.markdown)


def _hostile_settings(today):
    """有人直接改寫存在 intervals.icu 的設定備註：每一筆都不能讓程式當掉或空轉，只能被丟掉。"""
    ok_anchor = {"race": "半馬", "start": today - timedelta(weeks=2), "km": 20.0, "long_km": 10.0}
    return {
        "far_race": {"race_date": date(9999, 12, 31)},
        "ancient_start": {"plan_anchor": {**ok_anchor, "start": date(1, 1, 1)}},
        "start_60y_ago": {"plan_anchor": {**ok_anchor, "start": today - timedelta(days=365 * 60)}},
        "schedules_not_list": {"plan_anchor": {**ok_anchor, "schedules": 5}},
        "schedules_none": {"plan_anchor": {**ok_anchor, "schedules": None}},
        "schedule_bad_days": {"plan_anchor": {**ok_anchor, "schedules": [{"from": today, "run_days": ["a"], "long_day": 6}]}},
        "adjust_bad_key": {"plan_anchor": {**ok_anchor, "adjust": {"abc": {"km": 10}}}},
        "adjust_huge": {"plan_anchor": {**ok_anchor, "adjust": {"3": {"km": 1e9}}}},
        "base_long_day": {"plan_anchor": {**ok_anchor, "base": {"run_days": [1, 3, 6], "long_day": 99}}},
        "base_run_days": {"plan_anchor": {**ok_anchor, "base": {"run_days": ["a", 3], "long_day": 6}}},
        "km_huge": {"plan_anchor": {**ok_anchor, "km": 1e9}},
        "km_bool": {"plan_anchor": {**ok_anchor, "km": True}},
        "km_nan": {"plan_anchor": {**ok_anchor, "km": float("nan")}},
        "vdot_huge": {"plan_anchor": {**ok_anchor, "vdot": 1e9}},
        "lookback": {"lookback": 999},
        "lookback_float": {"lookback": 8.5},
        "min_hr_frac": {"min_hr_frac": 5},
        "history_inf": {"history_weeks": float("inf")},
        "run_days": {"run_days": [1, 3, 99]},
        "wrong_types": {"race": ["全馬"], "source": {"a": 1}, "goal_全馬": 5, "rq_values": {"a1": "x"}, "auto_adapt": "yes"},
        "unknown_key_shape": {"max_km": -5, "hr_max_input": 9999, "hr_rest_input": "60"},
    }


@pytest.mark.parametrize("case", sorted(_hostile_settings(date.today())))
def test_hostile_stored_settings_are_dropped(monkeypatch, case):
    import time

    stored = _hostile_settings(date.today())[case]
    monkeypatch.setenv("INTERVALS_API_KEY", "k")
    monkeypatch.setenv("INTERVALS_ATHLETE_ID", "i1")
    monkeypatch.setattr(user_settings, "load_remote", lambda client: dict(stored))
    monkeypatch.setattr(user_settings, "save_remote", lambda client, values: None)
    at = _app()
    at.session_state["source"] = "模擬資料（試用）"
    t0 = time.monotonic()
    at.run()
    assert not at.exception
    assert time.monotonic() - t0 < 20  # 不會因為離譜的日期空轉
    assert any("Marathon Coach" in t.value for t in at.title)
    for key, bad in stored.items():  # 不合格的值沒有被套用（沒出現，或換成預設值）
        assert key not in at.session_state or at.session_state[key] != bad


def test_valid_stored_plan_is_still_accepted(monkeypatch):
    """驗證變嚴之後，正常存下來的固定計劃（含調整、跑步日變更）仍然要能還原。"""
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    anchor = {
        "race": "半馬", "start": monday - timedelta(weeks=3), "km": 23.5, "long_km": 11.0, "vdot": 41.3,
        "test_day": monday - timedelta(days=5), "adjust": {"4": {"km": 22.0, "long": 11.0}},
        "base": {"run_days": [1, 3, 5], "long_day": 5},
        "schedules": [{"from": monday + timedelta(weeks=1), "run_days": [0, 1, 3, 5], "long_day": 5}],
    }
    stored = {
        "race": "半馬", "race_date": monday + timedelta(weeks=9, days=6), "goal_半馬": "1:55:00", "plan_anchor": anchor,
        "history_weeks": 24, "lookback": 10, "hr_max_input": 180, "hr_rest_input": 52, "min_hr_frac": 0.88, "max_km": 60,
        "run_days": [1, 3, 5], "long_day": 5, "rq_values": {"i123": 44.6}, "auto_tests": False, "auto_adapt": True,
    }
    monkeypatch.setenv("INTERVALS_API_KEY", "k")
    monkeypatch.setenv("INTERVALS_ATHLETE_ID", "i1")
    monkeypatch.setattr(user_settings, "load_remote", lambda client: dict(stored))
    monkeypatch.setattr(user_settings, "save_remote", lambda client, values: None)
    at = _app()
    at.session_state["source"] = "模擬資料（試用）"
    at.run()
    assert not at.exception
    for key, value in stored.items():
        if key != "plan_anchor":
            assert at.session_state[key] == value, key
    assert at.session_state["plan_anchor"]["adjust"] == anchor["adjust"]
    assert at.session_state["plan_anchor"]["schedules"] == anchor["schedules"]


@pytest.mark.parametrize("name,value,expected", [
    ("MULTI_USER", "ture", "MULTI_USER"),
    ("APP_PASSWORD", "   ", "APP_PASSWORD"),
])
def test_ambiguous_config_stops_instead_of_failing_open(monkeypatch, name, value, expected):
    monkeypatch.setenv("INTERVALS_API_KEY", "OWNER_KEY")
    monkeypatch.setenv("INTERVALS_ATHLETE_ID", "i_owner")
    monkeypatch.setenv("MULTI_USER", "")
    monkeypatch.setenv(name, value)
    at = _app().run()
    assert not at.exception
    assert at.error and expected in at.error[0].value
    assert not at.sidebar.radio and not at.metric  # 沒有進到主畫面


def test_garmin_attribution_shown_only_for_garmin_data(monkeypatch):
    """Garmin API Brand Guidelines：有 Garmin 裝置的資料時，標題下方（不在可收合區塊裡）標示裝置型號；沒有就不標示。"""
    from marathon_coach import demo

    at = _app().run()
    assert not at.exception
    assert not any("Garmin" in m.value and "資料來源" in m.value for m in at.markdown)

    original = demo.generate

    def with_device(*args, **kwargs):
        activities, streams, wellness = original(*args, **kwargs)
        return [{**a, "device_name": "Garmin vivoactive 5"} for a in activities], streams, wellness

    monkeypatch.setattr(demo, "generate", with_device)
    import streamlit as st

    st.cache_data.clear()  # 模擬資料有快取，換資料後要清掉
    at = _app().run()
    assert not at.exception
    top_level = [m.value for m in at.main.markdown]
    note = [v for v in top_level if "資料來源" in v and "Garmin vivoactive 5" in v]
    assert note and "部分依據 Garmin 裝置的資料推算" in note[0]
    in_expanders = [m.value for e in at.expander for m in e.markdown]
    assert note[0] not in in_expanders
    st.cache_data.clear()  # 不要把帶裝置名稱的模擬資料留給其他測試


def test_every_data_cache_is_bounded():
    """公開的多人版：訪客反覆調整設定時，每個快取都要有筆數上限，記憶體才不會一直長大。"""
    import re

    source = "".join(p.read_text(encoding="utf-8") for p in (APP.parent / "marathon_coach" / "ui").glob("*.py"))
    decorators = re.findall(r"@st\.cache_data\(([^\n]*)\)\n", source)
    assert decorators and all("max_entries=" in d for d in decorators), decorators


def _remote_store(monkeypatch, stored):
    """假的 intervals.icu 設定存檔：讀寫同一份 dict，可以在測試中途模擬「另一台裝置改了設定」。"""
    monkeypatch.setenv("INTERVALS_API_KEY", "k")
    monkeypatch.setenv("INTERVALS_ATHLETE_ID", "i1")
    monkeypatch.setattr(user_settings, "load_remote", lambda client: dict(stored))
    monkeypatch.setattr(user_settings, "save_remote", lambda client, values: (stored.clear(), stored.update(values)))
    at = _app()
    at.session_state["source"] = "模擬資料（試用）"
    return at


def test_saving_does_not_overwrite_changes_from_another_device(monkeypatch):
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    stored = {"race": "半馬", "race_date": monday + timedelta(weeks=10, days=6), "lookback": 8}
    at = _remote_store(monkeypatch, stored).run()
    assert not at.exception and stored["lookback"] == 8 and "plan_anchor" not in stored
    # 另一台裝置（手機）固定了計劃、改了目標
    anchor = {"race": "半馬", "start": monday, "km": 25.0, "long_km": 12.0, "vdot": 45.0, "test_day": None}
    stored.update({"plan_anchor": anchor, "goal_半馬": "1:50:00"})
    # 這台（開著的舊畫面）只改了一個不相干的設定
    at.sidebar.slider(key="lookback").set_value(10).run()
    assert not at.exception
    assert stored["lookback"] == 10
    assert stored["plan_anchor"]["km"] == 25.0 and stored["goal_半馬"] == "1:50:00"  # 手機的修改還在
    assert at.session_state["plan_anchor"]["km"] == 25.0 and at.session_state["goal_半馬"] == "1:50:00"  # 這台也跟上
    assert any("計劃已固定" in s.value for s in at.success)


def test_past_race_date_is_kept_and_plan_ends(monkeypatch):
    """比賽日一過：日期不能自動跳到 16 週後，固定的計劃也不能被拉長成新的一份。"""
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    race_day = today - timedelta(days=1)
    anchor = {"race": "全馬", "start": monday - timedelta(weeks=12), "km": 40.0, "long_km": 18.0, "vdot": 46.0, "test_day": None}
    stored = {"race": "全馬", "race_date": race_day, "plan_anchor": anchor}
    at = _remote_store(monkeypatch, stored).run()
    assert not at.exception
    assert at.session_state["race_date"] == race_day and stored["race_date"] == race_day
    assert any("已經結束" in i.value for i in at.info)
    # 顯示這份計劃的回顧：週數就是原本的（起點到比賽週），沒有被拉長
    assert any("計劃回顧" in m.value for m in at.markdown)
    weeks = [e for e in at.expander if e.label.startswith("第 ") and " 週 · " in e.label]
    # 比賽日是昨天：週一跑測試時昨天屬於上一週，計劃就少一週，所以依比賽週推算週數
    race_monday = race_day - timedelta(days=race_day.weekday())
    n_weeks = (race_monday - anchor["start"]).days // 7 + 1
    assert len(weeks) == n_weeks and not any(e.label.startswith(f"第 {n_weeks + 1} 週") for e in at.expander)
    labels = [m.label for m in at.metric]
    assert {"比賽當天", "計劃執行率", "完成的課"} <= set(labels)
    end = [b for b in at.button if b.label.startswith("結束這份計劃")]
    assert len(end) == 1
    end[0].click().run()
    assert not at.exception and at.session_state["plan_anchor"] is None and stored["plan_anchor"] is None
    at.run()  # 舊版 Streamlit 的測試工具不會自己跟著 st.rerun() 重跑一次，畫面要再跑一次才是按完之後的樣子
    assert not at.exception and not any("計劃回顧" in m.value for m in at.markdown)
    # 設定下一場之後恢復正常
    at.sidebar.date_input(key="race_date").set_value(today + timedelta(weeks=12)).run()
    assert not at.exception and not any("已經結束" in i.value for i in at.info)
    assert any(e.label.startswith("第 1 週") for e in at.expander)


def test_impossible_heart_rate_settings_show_a_message():
    at = _app().run()
    at.session_state["hr_max_input"], at.session_state["hr_rest_input"] = 100, 100
    at.run()
    assert not at.exception
    assert any("心率設定不合理" in e.value for e in at.error)
    at.session_state["hr_max_input"], at.session_state["hr_rest_input"] = 0, 0
    at.run()
    assert not at.exception and not at.error


def test_failed_settings_sync_is_retried_and_not_lost(monkeypatch):
    """同步到 intervals.icu 失敗：改過的設定不能掉，之後要自動補傳；畫面也要照實說目前沒同步。"""
    from marathon_coach.ui import prefs

    stored = {"race": "半馬", "race_date": date.today() + timedelta(weeks=10), "lookback": 8}
    at = _remote_store(monkeypatch, stored).run()
    assert any("同步到 intervals.icu" in c.value for c in at.sidebar.caption)

    def down(client, values):
        raise RuntimeError("intervals.icu down")

    monkeypatch.setattr(user_settings, "save_remote", down)
    at.sidebar.slider(key="lookback").set_value(10).run()
    assert not at.exception and stored["lookback"] == 8
    assert any("傳不到 intervals.icu" in c.value for c in at.sidebar.caption)
    # 還沒到再試的時間：不去重試（不讓每次點畫面都卡在連線逾時）
    calls = []
    monkeypatch.setattr(user_settings, "save_remote", lambda client, values: calls.append(values))
    at.run()
    assert not calls
    # 時間到了、服務恢復：下一次重跑自動補傳，連同中間又改的設定
    monkeypatch.setattr(user_settings, "save_remote", lambda client, values: (stored.clear(), stored.update(values)))
    monkeypatch.setattr(prefs, "REMOTE_RETRY_S", 0)
    at.session_state["_remote_retry_at"] = 0.0
    at.sidebar.radio(key="race").set_value("全馬").run()
    assert not at.exception and stored["lookback"] == 10 and stored["race"] == "全馬"
    assert any("同步到 intervals.icu" in c.value for c in at.sidebar.caption)


def test_feedback_is_cached_between_reruns(monkeypatch):
    """課表回饋每堂課只算一次；之後的互動（重跑）直接用快取，不再重讀重算。"""
    from marathon_coach import adapt

    calls = []
    real = adapt.workout_feedback
    monkeypatch.setattr(adapt, "workout_feedback", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    at = _app()
    at.session_state["plan_anchor"] = {"race": "全馬", "start": monday - timedelta(weeks=6), "km": 40.0, "long_km": 16.0, "vdot": 46.0}
    at.session_state["race_date"] = monday + timedelta(weeks=10, days=6)
    at.run()
    assert not at.exception and len(calls) > 5
    first = len(calls)
    at.checkbox(key="auto_tests").uncheck().run()
    at.run()
    assert not at.exception
    assert len(calls) - first <= first // 4  # 只有因為課表改變而換了類型的少數幾堂需要重算


def test_ended_weeks_are_frozen_against_later_setting_changes(monkeypatch):
    """已結束的週：計劃存下來之後，再改跑量上限、目標、自動調整，都不會回頭改到它們；設定同步時一併存到 intervals.icu。"""
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    stored = {
        "race": "全馬", "race_date": monday + timedelta(weeks=10, days=6), "goal_全馬": "3:30:00", "auto_tests": False,
        "plan_anchor": {"race": "全馬", "start": monday - timedelta(weeks=5), "km": 45.0, "long_km": 18.0, "vdot": 46.0},
    }
    at = _remote_store(monkeypatch, stored).run()
    assert not at.exception

    def weeks(at):
        return {int(e.label.split()[1]): e.label for e in at.expander if e.label.startswith("第 ") and " 週 · " in e.label}

    before = weeks(at)
    frozen = stored["plan_frozen"]
    assert [w["start"] for w in frozen["weeks"]] == [monday - timedelta(weeks=n) for n in (5, 4, 3, 2, 1)]
    assert frozen["for"]["start"] == monday - timedelta(weeks=5)
    assert any("已經結束的週會保留當時的計劃" in c.value for c in at.caption)

    at.session_state["max_km"] = 30
    at.session_state[f"goal_{'全馬'}"] = "4:30:00"
    at.run()
    at.checkbox(key="auto_adapt").uncheck().run()
    assert not at.exception
    after = weeks(at)
    assert {i: after[i] for i in range(1, 6)} == {i: before[i] for i in range(1, 6)}  # 已結束的 5 週一字不變
    assert after[8] != before[8]  # 還沒開始的週依新設定重排
    assert stored["plan_frozen"]["weeks"] == frozen["weeks"]

    # 改了計劃起點＝重新排整份計劃：舊的凍結資料不再套用，改存新的
    at.session_state["plan_anchor"] = {**at.session_state["plan_anchor"], "km": 30.0}
    at.run()
    assert not at.exception and weeks(at)[1] != before[1]
    assert stored["plan_frozen"]["for"]["km"] == 30.0


def test_race_pacing_tab_shows_checkpoints_and_splits():
    at = _app().run()
    assert not at.exception
    assert any("賽事配速規劃" in h.value for h in at.subheader)
    tables = [d.value for d in at.dataframe if "累計時間" in d.value.columns and "半程" in d.value.index]
    assert tables and tables[0].index[-1] == "終點"
    km = [d.value for d in at.dataframe if "這段配速" in d.value.columns and "1" in d.value.index][0]
    assert km.index[-1] in ("21.098", "21.097", "42.195")
    # 預設採用依資料建議的策略，並列出理由（模擬資料有 30 km 長跑，可以評估心率漂移）
    assert at.selectbox(key="pacing_strategy").value == "依我的資料建議"
    advice = [m.value for m in at.markdown if "心率漂移" in m.value]
    assert advice and "無法評估" not in advice[0]
    # 天氣變熱：完賽時間依氣溫與濕度放慢
    def finish():
        return [m.value for m in at.metric if m.label == "完賽時間"][0]
    cool = finish()
    at.number_input(key="race_temp").set_value(26).run()
    at.number_input(key="race_rh").set_value(85).run()
    assert not at.exception and finish() > cool
    assert [m for m in at.metric if m.label == "完賽時間"][0].delta.startswith("天氣 +")
    # 賽道爬升：完賽時間再加上坡度的影響，並分開標示
    hot = finish()
    at.number_input(key="race_ascent").set_value(100).run()
    at.number_input(key="race_descent").set_value(100).run()
    assert not at.exception and finish() > hot
    assert "賽道 +" in [m for m in at.metric if m.label == "完賽時間"][0].delta
    at.selectbox(key="pacing_strategy").set_value("自訂").run()
    assert not at.exception and at.number_input(key="pacing_neg").value == 1.0


def test_move_workout_to_another_day():
    """挪課：把本週或下週的一堂課挪到同一週的另一天，存進設定；可以全部改回來。"""
    monday = date.today() - timedelta(days=date.today().weekday())
    at = _app()
    at.session_state["source"] = "模擬資料（試用）"
    at.session_state["race"] = "全馬"
    at.session_state["race_date"] = monday + timedelta(weeks=14, days=6)
    at.session_state["goal_全馬"] = "4:30:00"
    at.run()
    assert not at.exception
    pick = [s for s in at.selectbox if s.label == "要挪的課"][0]
    frm = pick.options[-1]  # 下週的最後一堂課
    day = [d for d in [monday + timedelta(days=i) for i in range(14)] if d.strftime("%m/%d") in frm][0]
    pick.set_value(day).run()
    to = [s for s in at.selectbox if s.label == "挪到"][0]
    target = to.value
    [b for b in at.button if b.label == "挪過去"][0].click().run()
    assert not at.exception
    assert at.session_state["plan_moves"] == [{"from": day, "to": target}]
    assert any("目前挪過的課" in m.value for m in at.markdown)
    [b for b in at.button if b.label == "全部改回原本的日期"][0].click().run()
    assert at.session_state["plan_moves"] == []


def test_gear_tab_records_shoes_and_mileage():
    """裝備：新增鞋子、選這次跑步穿哪雙，里程跟著累計；模擬資料的紀錄不混進真正的設定。"""
    at = _app()
    at.session_state["source"] = "模擬資料（試用）"
    at.run()
    assert not at.exception
    assert any("還沒有鞋子" in i.value for i in at.info)
    [t for t in at.text_input if t.label == "鞋子名稱"][0].input("Daily Trainer")
    [n for n in at.number_input if n.label == "已經跑了幾公里"][0].set_value(100.0)
    [b for b in at.button if b.label == "新增鞋子"][0].click().run()
    assert not at.exception
    gear = at.session_state["_gear_demo"]
    assert [(s["name"], s["base_km"]) for s in gear["shoes"]] == [("Daily Trainer", 100.0)]
    assert any(m.label == "Daily Trainer" and m.value == "100 km" for m in at.metric)
    pick = [s for s in at.selectbox if s.label.endswith(" km 的鞋子")][0]  # 最近的一筆跑步
    # 版面順序：① 我的跑鞋（含新增）在最上面，② 這次穿哪雙、③ 各雙鞋的紀錄在下面
    sections = [m.value for m in at.markdown if m.value[:3] in ("**①", "**②", "**③")]
    assert [x[2] for x in sections] == ["①", "②", "③"]
    pick.set_value("s1").run()
    assert not at.exception
    gear = at.session_state["_gear_demo"]
    (entry,) = gear["log"].values()
    assert entry[0] == "s1" and entry[1] > 0
    assert any(m.label == "Daily Trainer" and m.value == f"{100 + entry[1]:.0f} km" for m in at.metric)
    table = [d.value for d in at.dataframe if "累計里程 km" in d.value.columns][0]
    assert table["近 60 天次數"].tolist() == [1] and table["平均配速"].iloc[0] != "—"
    assert at.session_state["gear"] == {"shoes": [], "log": {}}  # 真正的設定沒有被模擬資料動到


# ---------- 非比賽目標 ----------
from marathon_coach import goals  # noqa: E402


@pytest.mark.parametrize("goal", goals.GOAL_TYPES[1:])
def test_non_race_goal_shows_plan_and_progress(goal):
    at = _app().run()
    assert [t.label for t in at.tabs] == ["📈 成績預測", "🗓️ 訓練計劃", "🏁 賽事配速", "👟 裝備"]
    at.sidebar.selectbox(key="goal_type").set_value(goal).run()
    assert not at.exception and not at.error
    assert [t.label for t in at.tabs] == ["📈 成績預測", "🗓️ 訓練計劃", "👟 裝備"]  # 沒有比賽日：不顯示賽事配速
    assert not at.sidebar.radio(key="source").disabled and not [r for r in at.sidebar.radio if r.key == "race"]
    assert any(m.value.startswith("**🎯 目標進度**") and goal in m.value for m in at.markdown)
    assert not any("目標達成預測" in m.value for m in at.markdown)
    assert any(s.value == f"訓練計劃：{goal}" for s in at.subheader)
    weeks = [e for e in at.expander if e.label.startswith("第 ") and " 週 · " in e.label]
    assert weeks and not any("比賽週" in e.label or "減量期" in e.label for e in weeks)
    # 固定計劃：記的是這個目標，換目標就不沿用
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    at.session_state["plan_anchor"] = {"race": goal, "start": monday - timedelta(weeks=2), "km": 30.0, "long_km": 12.0}
    at.run()
    assert not at.exception and any("計劃已固定" in s.value for s in at.success)
    at.sidebar.selectbox(key="goal_type").set_value("比賽").run()
    assert not at.exception and any(f"已固定的是「{goal}」計劃" in i.value for i in at.info)
    assert any("目標達成預測" in m.value for m in at.markdown)


def test_non_race_goal_settings_are_saved_and_plan_ends(monkeypatch):
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    anchor = {"race": goals.FOCUS_VO2MAX, "start": monday - timedelta(weeks=6), "km": 30.0, "long_km": 12.0, "vdot": 46.0, "test_day": None}
    stored = {"goal_type": goals.FOCUS_VO2MAX, "vo2_target": 55, "race_date": today + timedelta(weeks=8), "plan_anchor": anchor}
    at = _remote_store(monkeypatch, stored).run()
    assert not at.exception and at.session_state["goal_type"] == goals.FOCUS_VO2MAX
    target = next(m for m in at.metric if m.label == "目標")
    assert target.value == "55"
    at.sidebar.selectbox(key="goal_type").set_value(goals.FOCUS_SPEED).run()
    at.sidebar.text_input(key="goal_5K").set_value("19:30").run()
    assert not at.exception and stored["goal_type"] == goals.FOCUS_SPEED and stored["goal_5K"] == "19:30"
    at.sidebar.text_input(key="goal_5K").set_value("abc").run()
    assert not at.exception and any("目標時間" in e.value for e in at.error)
    # 結束日過了：顯示這一期的回顧，不再排新的課
    past = {"goal_type": goals.FOCUS_VO2MAX, "race_date": today - timedelta(days=1), "plan_anchor": anchor}
    at = _remote_store(monkeypatch, past).run()
    assert not at.exception and any("這一期計劃" in i.value and "已經結束" in i.value for i in at.info)
    labels = {m.label for m in at.metric}
    assert {"計劃結束日", "計劃執行率", "完成的課"} <= labels and "比賽當天" not in labels


def test_unknown_goal_type_in_stored_settings_is_ignored(monkeypatch):
    stored = {"goal_type": "減重", "vo2_target": 500, "speed_dist": "42K", "base_km": -5}
    at = _remote_store(monkeypatch, stored).run()
    assert not at.exception and at.session_state["goal_type"] == "比賽"
    assert at.session_state["vo2_target"] == 0 and at.session_state["speed_dist"] == "5K" and at.session_state["base_km"] == 0


def test_gear_edit_fields_follow_the_shoe_after_delete_and_add():
    """刪掉一雙鞋再新增：新鞋會沿用同一個 id，編輯視窗的名稱與里程要是新鞋的，不能留著被刪掉那雙的內容。"""
    at = _app()
    at.session_state["source"] = "模擬資料（試用）"
    at.run()

    def add(name, km):
        [t for t in at.text_input if t.label == "鞋子名稱"][0].input(name)
        [n for n in at.number_input if n.label == "已經跑了幾公里"][0].set_value(km)
        [b for b in at.button if b.label == "新增鞋子"][0].click().run()
        at.run()

    def edit_fields():
        return ([t for t in at.text_input if t.label == "名稱"][0].value,
                [n for n in at.number_input if n.label.startswith("逐筆紀錄以外")][0].value)

    add("Old Pair", 300.0)
    assert edit_fields() == ("Old Pair", 300.0)
    [c for c in at.checkbox if c.label.startswith("我確定要刪除")][0].check().run()
    [b for b in at.button if b.label == "刪除這雙鞋"][0].click().run()
    at.run()
    assert not at.exception and at.session_state["_gear_demo"]["shoes"] == []
    add("New Pair", 0.0)
    assert not at.exception and at.session_state["_gear_demo"]["shoes"][0]["id"] == "s1"
    assert edit_fields() == ("New Pair", 0.0)
    assert not [c for c in at.checkbox if c.label.startswith("我確定要刪除")][0].value  # 刪除的確認也不能沿用
