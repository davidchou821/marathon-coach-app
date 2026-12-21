"""裝備（跑鞋）紀錄：新增鞋子、記錄每次跑步穿哪雙、累計里程、舊紀錄結算、存檔驗證。"""

from datetime import date, timedelta

import pandas as pd
import pytest

from marathon_coach import gear

TODAY = date(2026, 12, 3)


def _two_shoes():
    g = gear.add_shoe(gear.empty(), "  Daily   Trainer ", 120)
    return gear.add_shoe(g, "Race Shoe")


def test_add_shoe_cleans_name_and_assigns_ids():
    g = _two_shoes()
    assert [(s["id"], s["name"], s["base_km"], s["retired"]) for s in g["shoes"]] == [
        ("s1", "Daily Trainer", 120.0, False), ("s2", "Race Shoe", 0.0, False)]
    assert gear.valid(g)
    with pytest.raises(ValueError, match="已經有"):
        gear.add_shoe(g, "daily trainer")
    with pytest.raises(ValueError, match="名稱"):
        gear.add_shoe(g, "   ")
    full = gear.empty()
    for i in range(gear.MAX_SHOES):
        full = gear.add_shoe(full, f"鞋 {i}")
    with pytest.raises(ValueError, match="最多"):
        gear.add_shoe(full, "再一雙")


def test_assign_accumulates_mileage_and_can_be_changed():
    g = _two_shoes()
    g1 = gear.assign(g, "i1", "s1", 10.0, TODAY)
    assert g["log"] == {}  # 不改動傳進來的那一份
    g2 = gear.assign(g1, "i2", "s2", 21.1, TODAY)
    assert gear.totals(g2) == {"s1": 130.0, "s2": 21.1}
    g3 = gear.assign(g2, "i1", "s2", 10.0, TODAY)  # 記錯了，改成另一雙
    assert gear.totals(g3) == {"s1": 120.0, "s2": pytest.approx(31.1)}
    assert gear.shoe_of(g3, "i1") == "s2"
    g4 = gear.assign(g3, "i1", None, 10.0, TODAY)  # 取消記錄
    assert gear.shoe_of(g4, "i1") is None and gear.totals(g4)["s2"] == 21.1
    with pytest.raises(ValueError):
        gear.assign(g, "i1", "s9", 10.0, TODAY)
    assert gear.valid(g3)


def test_compact_folds_old_runs_into_base_without_changing_totals():
    g = _two_shoes()
    old = TODAY - timedelta(days=gear.LOG_KEEP_DAYS + 1)
    g = gear.assign(g, "old", "s1", 12.3, old)
    g = gear.assign(g, "new", "s1", 8.0, TODAY - timedelta(days=2))
    before = gear.totals(g)
    c = gear.compact(g, TODAY)
    assert list(c["log"]) == ["new"] and c["shoes"][0]["base_km"] == 132.3
    assert gear.totals(c) == pytest.approx(before)
    assert gear.compact(c, TODAY) is c  # 沒有東西要結算
    assert gear.valid(c)


def test_remove_and_update_shoe():
    g = gear.assign(_two_shoes(), "i1", "s1", 10.0, TODAY)
    g = gear.update_shoe(g, "s1", name="Old Trainer", base_km=300, retired=True)
    assert g["shoes"][0] == {"id": "s1", "name": "Old Trainer", "base_km": 300.0, "retired": True}
    with pytest.raises(ValueError, match="已經有"):
        gear.update_shoe(g, "s1", name="Race Shoe", base_km=0, retired=False)
    gone = gear.remove_shoe(g, "s1")
    assert [s["id"] for s in gone["shoes"]] == ["s2"] and gone["log"] == {}
    assert gear.add_shoe(gone, "New")["shoes"][-1]["id"] == "s3"  # 不重複用舊的 id


def test_shoe_stats_time_weighted_pace_and_hr():
    g = _two_shoes()
    g = gear.assign(g, "a", "s1", 10.0, TODAY - timedelta(days=3))
    g = gear.assign(g, "b", "s1", 5.0, TODAY - timedelta(days=1))
    g = gear.assign(g, "gone", "s1", 7.0, TODAY - timedelta(days=40))  # 不在載入的資料裡
    runs = pd.DataFrame({
        "id": ["a", "b", "c"], "distance_km": [10.0, 5.0, 8.0], "moving_time_s": [3600.0, 1500.0, 2400.0],
        "avg_hr": [140.0, None, 150.0],
    })
    stats = gear.shoe_stats(g, runs).set_index("id")
    s1 = stats.loc["s1"]
    assert s1["total_km"] == 142.0 and s1["recent_runs"] == 3 and s1["recent_km"] == 22.0
    assert s1["pace_s_per_km"] == pytest.approx(5100 / 15) and s1["avg_hr"] == 140.0
    assert s1["last_day"] == TODAY - timedelta(days=1)
    s2 = stats.loc["s2"]
    assert s2["recent_runs"] == 0 and pd.isna(s2["pace_s_per_km"]) and s2["last_day"] is None
    assert gear.shoe_stats(g, runs.iloc[0:0])["recent_runs"].tolist() == [3, 0]


def test_wear_note():
    assert gear.wear_note(100) == ""
    assert "留意" in gear.wear_note(gear.WARN_KM) and "換新" in gear.wear_note(gear.REPLACE_KM)


def test_stored_gear_is_validated():
    g = gear.assign(_two_shoes(), "i1", "s1", 10.0, TODAY)
    assert gear.valid(g) and gear.valid(gear.empty())
    shoe = g["shoes"][0]
    bad = [
        None, [], {"shoes": []}, {**g, "extra": 1},
        {**g, "shoes": [{**shoe, "base_km": float("nan")}]},
        {**g, "shoes": [{**shoe, "name": ""}]},
        {**g, "shoes": [{**shoe, "name": "x" * 99}]},
        {**g, "shoes": [{**shoe, "id": "../x"}]},
        {**g, "shoes": [{**shoe, "retired": 1}]},
        {**g, "shoes": [shoe, shoe]},
        {**g, "shoes": [shoe] * 99},
        {**g, "log": {"i1": ["s9", 10.0, "2026-12-03"]}},  # 不存在的鞋
        {**g, "log": {"i1": ["s1", -1, "2026-12-03"]}},
        {**g, "log": {"i1": ["s1", 10.0, "not-a-date"]}},
        {**g, "log": {"i1": ["s1", 10.0]}},
        {**g, "log": {f"i{n}": ["s1", 1.0, "2026-12-03"] for n in range(gear.MAX_LOG + 1)}},
    ]
    assert not any(gear.valid(b) for b in bad)


def test_shoe_names_must_be_single_line_text_and_ids_stay_valid():
    g = _two_shoes()
    assert gear.valid(g)
    for bad in ("a\nb", "x\n\n![](https://evil.example/p.png)", "tab\there", "bell\x07"):
        hostile = {**g, "shoes": [{**g["shoes"][0], "name": bad}, g["shoes"][1]]}
        assert not gear.valid(hostile), bad
    # 編號到 5 位數上限時，下一雙改用最小的空號，整份紀錄仍然通過驗證
    high = {**g, "shoes": [{**g["shoes"][0], "id": "s99999"}, g["shoes"][1]], "log": {}}
    assert gear.valid(high)
    after = gear.add_shoe(high, "Third")
    assert gear.valid(after)
    assert len({s["id"] for s in after["shoes"]}) == 3 and all(len(s["id"]) <= 6 for s in after["shoes"])
