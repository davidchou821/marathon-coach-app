"""ui/ 模組的單元測試：拆出 app.py 之後，登入與設定驗證可以不經過整頁模擬直接測。"""

import ast
from datetime import date, timedelta
from pathlib import Path

import pytest

from marathon_coach.ui import auth, prefs

PACKAGE = Path(__file__).parent.parent / "marathon_coach"


def test_only_ui_imports_streamlit():
    """計算模組不依賴 Streamlit（可以單獨測試、單獨使用）。"""
    for path in PACKAGE.glob("*.py"):
        imported = {
            (n.module or "") if isinstance(n, ast.ImportFrom) else a.name
            for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(n, (ast.Import, ast.ImportFrom))
            for a in n.names
        }
        assert not any(m.split(".")[0] == "streamlit" or m == "ui" for m in imported), path.name


def test_ui_modules_keep_no_per_session_state_at_module_level():
    """ui/ 只會被 import 一次、同時服務很多連線：模組層級只能放常數（全大寫）與函式／類別。"""
    for path in (PACKAGE / "ui").glob("*.py"):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
            for t in targets:
                for name in (x.id for x in ast.walk(t) if isinstance(x, ast.Name)):
                    assert name.isupper() or name.startswith("_MD"), f"{path.name}: {name}"


@pytest.mark.parametrize(
    ("multi_user", "name", "expected"),
    [(False, "INTERVALS_API_KEY", "server-key"), (True, "INTERVALS_API_KEY", ""), (True, "HR_MAX", ""), (True, "TIMEZONE", "Asia/Tokyo")],
)
def test_server_key_is_hidden_from_visitors_in_multi_user_mode(monkeypatch, multi_user, name, expected):
    monkeypatch.setenv("INTERVALS_API_KEY", "server-key")
    monkeypatch.setenv("HR_MAX", "180")
    monkeypatch.setenv("TIMEZONE", "Asia/Tokyo")
    a = auth.Auth("", "", multi_user=multi_user)
    assert a.setting(name) == expected


def test_owner_token_check():
    a = auth.Auth("s3cret-token", "device")
    assert a.is_owner_token(" s3cret-token ") and not a.is_owner_token("s3cret") and not a.is_owner_token("")
    assert not auth.Auth("", "").is_owner_token("")  # 沒設定 OWNER_TOKEN 時，空字串不能當成主人
    assert "s3cret" not in repr(a)


def test_stored_values_are_validated():
    today = date(2026, 11, 19)
    ok = prefs._valid
    assert ok("race", "半馬", today) and not ok("race", "10K", today)
    assert ok("lookback", 8, today) and not ok("lookback", 8.5, today) and not ok("lookback", True, today)
    assert ok("race_date", today - timedelta(days=3), today)  # 已過的比賽日期保留
    assert ok("race_temp", 28, today) and not ok("race_temp", 99, today) and not ok("race_temp", "28", today)
    assert ok("race_rh", 80, today) and not ok("race_rh", 0, today)
    assert ok("race_ascent", 120, today) and not ok("race_ascent", -1, today) and not ok("race_descent", 5000, today)
    assert not ok("race_date", date(9999, 12, 31), today) and not ok("race_date", "2026-12-27", today)
    assert not ok("no_such_key", 1, today)
    anchor = {"race": "半馬", "start": today - timedelta(weeks=2), "km": 20.0, "long_km": 10.0}
    assert ok("plan_anchor", anchor, today) and ok("plan_anchor", None, today)
    assert not ok("plan_anchor", {**anchor, "km": float("nan")}, today)
    assert not ok("plan_anchor", {**anchor, "adjust": {"abc": {"km": 10}}}, today)
    tue, wed = date(2026, 12, 1), date(2026, 12, 2)
    assert ok("plan_moves", [{"from": tue, "to": wed}], today) and ok("plan_moves", [], today)
    assert not ok("plan_moves", [{"from": tue, "to": tue + timedelta(days=7)}], today)  # 跨週
    assert not ok("plan_moves", [{"from": tue, "to": "2026-12-02"}], today)
    assert not ok("plan_moves", [{"from": tue, "to": wed, "x": 1}], today)
    assert not ok("plan_moves", [{"from": tue, "to": wed}] * 500, today)
    shoe = {"id": "s1", "name": "Daily Trainer", "base_km": 0.0, "retired": False}
    assert ok("gear", {"shoes": [shoe], "log": {"i1": ["s1", 10.0, "2026-12-01"]}}, today)
    assert not ok("gear", {"shoes": [shoe], "log": {"i1": ["s2", 10.0, "2026-12-01"]}}, today) and not ok("gear", None, today)


def test_refresh_only_affects_one_account():
    """「重新抓取資料」只讓這個帳號重新下載，不清掉同一個伺服器上其他人的快取。"""
    from marathon_coach.ui import data

    before_a, before_b = data.refresh_token("key-a", "i1"), data.refresh_token("key-b", "i2")
    data.refresh("key-a", "i1")
    assert data.refresh_token("key-a", "i1") == before_a + 1
    assert data.refresh_token("key-b", "i2") == before_b
    assert data.refresh_token("other-key", "i1") == 0  # 同一個 Athlete ID、不同 Key 也算不同人
    assert not any("key-a" in k for k in data._refresh_counters())  # 不保存 Key 本身


def test_stored_frozen_weeks_are_validated():
    today = date(2026, 11, 19)
    monday = date(2026, 11, 9)
    week = {"start": monday, "phase": "強化期", "cutback": False, "target": 52.0, "long": 24.0,
            "w": [[1, "T", 8.3, "閾值跑 4.8 km"], [6, "L", 24.0, "長跑 24 km"]], "n": []}
    good = {"for": {"race": "全馬", "start": monday - timedelta(weeks=4), "km": 40.0, "long_km": 18.0}, "weeks": [week]}
    ok = prefs._valid
    assert ok("plan_frozen", good, today) and ok("plan_frozen", None, today)
    bad = [
        {**good, "weeks": [{**week, "phase": "<b>x</b>"}]},
        {**good, "weeks": [{**week, "start": monday + timedelta(days=1)}]},  # 不是週一
        {**good, "weeks": [{**week, "target": 1e9}]},
        {**good, "weeks": [{**week, "w": [[1, "T", 8.3, "x" * 500]]}]},
        {**good, "weeks": [{**week, "w": [[9, "T", 8.3, "x"]]}]},
        {**good, "weeks": [{**week, "w": [[1, "Hack", 8.3, "x"]]}]},
        {**good, "weeks": [week, week]},  # 同一週重複
        {**good, "weeks": [week] * 500},
        {**good, "for": {**good["for"], "km": float("nan")}},
        {"weeks": [week]},
        "x",
        # 換行／控制字元：可以跳出 HTML 區塊或 .ics 欄位，一律不收
        {**good, "weeks": [{**week, "w": [[1, "T", 8.3, "x\n\n![](https://evil.example/p.png)"]]}]},
        {**good, "weeks": [{**week, "w": [[1, "T", 8.3, "a\rATTACH:http://evil.example/x"]]}]},
        {**good, "weeks": [{**week, "n": ["note\n\n[click](https://evil.example)"]}]},
        {**good, "weeks": [{**week, "n": ["tab\there"]}]},
    ]
    for value in bad:
        assert not ok("plan_frozen", value, today), value
    for key in ("goal_半馬", "goal_全馬", "goal_5K", "goal_10K"):
        assert ok(key, "1:45:00", today) and not ok(key, "25:00\n[x](y)", today)


def test_frozen_records_for_unfinished_weeks_are_ignored():
    """只有已結束的週才凍結。存檔裡出現本週或未來的週（被改過）時要忽略，不能讓它取代接下來的課表。"""
    import streamlit as st

    today = date(2026, 11, 19)  # 週四
    anchor = {"race": "全馬", "start": date(2026, 10, 12), "km": 40.0, "long_km": 18.0}

    def week(start):
        return {"start": start, "phase": "強化期", "cutback": False, "target": 52.0, "long": 24.0,
                "w": [[6, "Race", 100.0, "hostile"]], "n": []}

    ended, this_week, future = date(2026, 11, 9), date(2026, 11, 16), date(2026, 11, 23)
    st.session_state["plan_frozen"] = {"for": prefs.frozen_for(anchor), "weeks": [week(ended), week(this_week), week(future)]}
    try:
        assert [w["start"] for w in prefs.frozen_weeks(anchor, today)] == [ended]
        assert [w["start"] for w in prefs.frozen_weeks(anchor, date(2026, 11, 23))] == [ended, this_week]
        prefs.add_frozen_weeks(anchor, [], today)  # 下一次存檔時，未結束的週也不會被寫回去
        assert [w["start"] for w in st.session_state["plan_frozen"]["weeks"]] == [ended]
    finally:
        del st.session_state["plan_frozen"]


def test_charts_build_valid_specs_in_both_themes(monkeypatch):
    """共用圖表樣式在淺色、深色主題都能產生合法的 Vega-Lite 規格（含體能／狀態上下兩張圖）。"""
    import altair as alt
    import pandas as pd

    from marathon_coach.ui import charts, prediction

    days = pd.date_range("2026-10-01", periods=30)
    form = pd.DataFrame({"date": days, "ctl": range(30), "atl": range(10, 40), "tsb": [(-1) ** i * 15 for i in range(30)]})
    weekly = pd.DataFrame({"週": ["10/05", "10/12"], "distance_km": [40.0, 45.0]})
    for theme, crosshair in ((charts._LIGHT, True), (charts._DARK, False)):  # 電腦（有對齊線）與手機（沒有）
        monkeypatch.setattr(charts, "palette", lambda t=theme: t)
        monkeypatch.setattr(charts, "crosshair_enabled", lambda c=crosshair: c)
        charts.style(prediction._form_chart(form)).to_dict()
        bars = charts.bar(alt.Chart(weekly), color=theme["series"][0]).encode(x=charts.band_x("週:O"), y="distance_km:Q")
        spec = charts.style(alt.layer(bars, charts.ref_rule(50, "目標")), 200).to_dict()
        assert spec["config"]["background"] == "transparent"


def test_push_skips_today_once_run_is_done():
    """今天已經跑完就從明天開始推送，不會把今天（已配對的）課刪掉重建、多出一堂空課。"""
    from types import SimpleNamespace

    import pandas as pd

    from marathon_coach.ui.push import push_start

    today = date(2026, 11, 28)
    ran = pd.DataFrame({"date": pd.to_datetime(["2026-11-26 07:00", "2026-11-28 06:30"])})
    not_yet = ran.iloc[:1]
    assert push_start(SimpleNamespace(today=today, runs=ran)) == today + timedelta(days=1)
    assert push_start(SimpleNamespace(today=today, runs=not_yet)) == today
    assert push_start(SimpleNamespace(today=today, runs=pd.DataFrame(columns=["date"]))) == today


def test_login_throttle_locks_after_limit_and_unlocks_after_window():
    now = [0.0]
    t = auth.LoginThrottle(window=600, limit=3, clock=lambda: now[0])
    for _ in range(2):
        t.record_failure()
    assert not t.locked()
    t.record_failure()
    assert t.locked()
    t.record_failure()  # 鎖住時再錯也不會讓表一直長大
    assert len(t._failures) == 3
    now[0] = 599.0
    assert t.locked()
    now[0] = 600.0  # 最舊的一次錯誤滿 10 分鐘
    assert not t.locked()
