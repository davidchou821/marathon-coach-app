from datetime import date, timedelta

import pandas as pd

import pytest

from marathon_coach import analysis, demo

TODAY = date(2026, 10, 3)


@pytest.fixture(scope="module")
def demo_data():
    acts, streams, _ = demo.generate(TODAY, weeks=16)
    runs = analysis.runs_dataframe(acts)
    efforts = analysis.compute_efforts(runs, streams.__getitem__, demo.HR_MAX)
    return runs, efforts


def test_runs_dataframe_filters_non_runs():
    acts = [
        {"id": 1, "type": "Ride", "distance": 30000, "start_date_local": "2026-10-01T07:00:00"},
        {"id": 2, "type": "Run", "distance": 10000, "moving_time": 3000, "start_date_local": "2026-10-02T07:00:00"},
    ]
    df = analysis.runs_dataframe(acts)
    assert list(df["id"]) == ["2"]
    assert df.loc[0, "distance_km"] == 10


def test_runs_dataframe_cadence_is_steps_per_minute():
    base = {"type": "Run", "distance": 5000, "moving_time": 2100, "start_date_local": "2026-11-19T19:51:00"}
    df = analysis.runs_dataframe(
        [
            {**base, "id": 1, "average_cadence": 88},  # intervals.icu 的單腳值 → Garmin 的 176
            {**base, "id": 2, "average_cadence": 176},  # 已經是總步數，不再乘 2
            {**base, "id": 3},  # 沒有步頻
            {**base, "id": 4, "average_cadence": 0},
        ]
    )
    assert df["cadence_spm"].tolist()[:2] == [176, 176]
    assert df["cadence_spm"].iloc[2:].isna().all()


def test_stride_and_ground_contact():
    base = {"type": "Run", "distance": 5000, "moving_time": 2128, "start_date_local": "2026-11-19T19:51:00"}
    df = analysis.runs_dataframe(
        [
            {**base, "id": 1, "average_cadence": 88, "avg_stance_time": 0.255},  # 秒 → 毫秒
            {**base, "id": 2, "average_stride": 95, "GroundContactTime": 248, "gct_balance": 50.2},  # 公分 → 公尺；左右平衡不是觸地時間
            {**base, "id": 3},
        ]
    )
    assert df.loc[0, "stride_m"] == pytest.approx(5000 / (2128 / 60) / 176)  # 移動速度 ÷ 步頻 ≈ 0.80 m
    assert df.loc[0, "gct_ms"] == pytest.approx(255)
    assert df.loc[1, "stride_m"] == pytest.approx(0.95)
    assert df.loc[1, "gct_ms"] == 248
    assert df.loc[2, ["stride_m", "gct_ms"]].isna().all()


def test_dynamic_metrics_from_different_brands():
    """不同品牌的欄位名稱與單位都能讀；不合理的值與左右平衡、加權功率不會被誤用。"""
    base = {"type": "Run", "distance": 10000, "moving_time": 3300, "start_date_local": "2026-11-01T07:00:00"}
    df = analysis.runs_dataframe(
        [
            {**base, "id": 1, "avg_vertical_oscillation": 92, "vertical_ratio": 7.9, "stance_time_balance": 50.6,
             "icu_average_watts": 245, "icu_weighted_avg_watts": 260},  # 垂直振幅用公釐
            {**base, "id": 2, "verticalOscillation": 8.4, "avg_power": 3000, "ground_contact_time": 0.01},  # 不合理的值略過
            {**base, "id": 3},
        ]
    )
    row = df.loc[0]
    assert row["vo_cm"] == pytest.approx(9.2)
    assert row["vr_pct"] == pytest.approx(7.9)
    assert row["gct_balance_pct"] == pytest.approx(50.6)
    assert pd.isna(row["gct_ms"])  # 平衡不是觸地時間
    assert row["power_w"] == 245
    assert df.loc[1, "vo_cm"] == pytest.approx(8.4)
    assert df.loc[1, ["power_w", "gct_ms"]].isna().all()
    assert df.loc[2, [m.col for m in analysis.DYNAMIC_METRICS]].isna().all()


def test_running_dynamics_outdoor_runs_with_cadence_only():
    base = {"distance": 10000, "moving_time": 3600, "start_date_local": "2026-11-01T07:00:00"}
    df = analysis.runs_dataframe(
        [
            {**base, "id": 1, "type": "Run", "average_cadence": 86},
            {**base, "id": 2, "type": "VirtualRun", "average_cadence": 86},  # 跑步機配速不準
            {**base, "id": 3, "type": "Run"},  # 沒有步頻
        ]
    )
    dyn = analysis.running_dynamics(df)
    assert len(dyn) == 1
    assert dyn.loc[0, "pace_s_per_km"] == 360


def test_weekly_summary_fills_empty_weeks():
    df = analysis.runs_dataframe(
        [{"id": 1, "type": "Run", "distance": 10000, "moving_time": 3000, "start_date_local": "2026-09-30T07:00:00"}]
    )
    weekly = analysis.weekly_summary(df, TODAY, 4)
    assert len(weekly) == 4
    assert weekly["distance_km"].tolist() == [0, 0, 0, 10]


def test_demo_race_is_detected_as_best_effort(demo_data):
    runs, efforts = demo_data
    best = analysis.current_vdot(efforts, TODAY, 8)
    assert best["name"] == "10K 比賽"
    assert 48 < best["vdot"] < 51
    # 輕鬆跑心率不足，不應被當成全力
    easy = efforts[efforts["name"] == "輕鬆跑"]
    assert not easy["valid"].any()


def test_training_stats(demo_data):
    runs, _ = demo_data
    stats = analysis.training_stats(runs, TODAY, 8)
    assert 40 < stats["weekly_km"] < 80
    assert stats["longest_km"] >= 25


def test_hr_vdot_on_demo_data():
    acts, streams, wellness = demo.generate(TODAY, weeks=16)
    runs = analysis.runs_dataframe(acts)
    hr_rest = analysis.resting_hr_from_wellness(wellness)
    assert 45 < hr_rest < 55
    hv = analysis.compute_hr_vdot(runs, streams.__getitem__, demo.HR_MAX, hr_rest)
    assert len(hv) > 40
    value, n = analysis.current_hr_vdot(hv, TODAY, 4)
    assert n >= 5
    assert 40 < value < 55


def test_hr_vdot_skips_low_intensity_and_short_runs():
    import numpy as np

    t = np.arange(0, 2400)
    runs = analysis.runs_dataframe(
        [
            {"id": "slow", "type": "Run", "distance": 2400 * 2.5, "moving_time": 2400, "start_date_local": "2026-10-01T07:00:00"},
            {"id": "short", "type": "Run", "distance": 3000, "moving_time": 1000, "start_date_local": "2026-10-02T07:00:00"},
        ]
    )
    streams = {
        "slow": {"time": t.tolist(), "distance": (t * 2.5).tolist(), "heartrate": [100] * len(t)},
        "short": {"time": list(range(1000)), "distance": [i * 3.0 for i in range(1000)], "heartrate": [170] * 1000},
    }
    hv = analysis.compute_hr_vdot(runs, streams.__getitem__, 190, 50)
    assert list(hv["activity_id"]) == ["slow"]
    assert not hv.loc[0, "valid"]


def test_classify_activities_reasons():
    acts = [
        {"id": 1, "type": "Run", "distance": 5000, "start_date_local": "2026-10-01T07:00:00"},
        {"id": 2, "type": "Run", "icu_distance": 8000, "start_date_local": "2026-10-02T07:00:00"},
        {"id": 3, "type": "Walk", "distance": 3000, "start_date_local": "2026-10-02T08:00:00"},
        {"id": 4, "type": "Run", "start_date_local": "2026-10-02T09:00:00"},
        {"id": 5, "source": "STRAVA", "start_date_local": "2026-10-02T10:00:00"},
    ]
    log = analysis.classify_activities(acts).set_index("id")
    assert log.loc["1", "included"] and log.loc["2", "included"]
    assert "非跑步" in log.loc["3", "reason"]
    assert "距離" in log.loc["4", "reason"]
    assert "Strava" in log.loc["5", "reason"]
    # icu_distance 作為距離備援
    assert analysis.runs_dataframe(acts)["distance_km"].tolist() == [5, 8]


def _user_like_runs():
    """模擬 8 月開始累積跑量：週二、週四短跑，週日長跑，跑量逐週增加。"""
    acts, i = [], 0
    start = date(2026, 8, 3)  # 週一
    for w in range(9):
        monday = start + timedelta(weeks=w)
        for offset, km in ((1, 3 + w * 0.3), (3, 3.5 + w * 0.3), (6, 6 + w * 0.8)):
            i += 1
            acts.append(
                {
                    "id": i, "type": "Run", "distance": km * 1000, "moving_time": km * 400,
                    "start_date_local": f"{monday + timedelta(days=offset)}T06:00:00",
                }
            )
    return analysis.runs_dataframe(acts)


def test_training_profile_follows_rising_trend():
    runs = _user_like_runs()
    prof = analysis.training_profile(runs, date(2026, 10, 4))
    assert prof["has_data"]
    assert prof["first_week"] == pd.Timestamp("2026-08-03")
    assert prof["trend_km_per_week"] > 1
    assert prof["start_km"] == pytest.approx(prof["last2_km"])
    assert prof["start_km"] > prof["last4_km"]
    assert prof["run_weekdays"] == [1, 3, 6]
    assert prof["long_weekday"] == 6
    assert prof["longest_4w_km"] == pytest.approx(6 + 8 * 0.8)


def test_training_profile_ignores_unfinished_week():
    runs = _user_like_runs()
    sat = analysis.training_profile(runs, date(2026, 10, 3))  # 本週日長跑還沒跑
    assert sat["weekly"]["week"].iloc[-1] == pd.Timestamp("2026-09-21")


def test_pick_comparison_runs():
    acts, streams, wellness = demo.generate(TODAY, weeks=16)
    runs = analysis.runs_dataframe(acts)
    hv = analysis.compute_hr_vdot(runs, streams.__getitem__, demo.HR_MAX, 50)
    picks = analysis.pick_comparison_runs(hv, TODAY)
    assert 2 <= len(picks) <= 5
    assert picks["activity_id"].is_unique
    reasons = "、".join(picks["reason"])
    for r in ("最近一次", "距離最長", "配速最慢", "配速最快", "心率最高"):
        assert r in reasons
    assert analysis.pick_comparison_runs(hv.iloc[0:0], TODAY).empty


def test_hr_vdot_uses_moving_time_not_elapsed():
    import numpy as np

    # 3.0 m/s 跑 40 分鐘，中間站著等紅燈 3 分鐘（速度 0），再暫停計時 5 分鐘（時間跳號）
    t1 = np.arange(0, 1200)
    stop = np.arange(1200, 1380)
    t2 = np.arange(1380, 2580)
    t3 = np.arange(2880, 3480)  # 暫停 300 秒後繼續
    t = np.concatenate([t1, stop, t2, t3])
    run_t = np.concatenate([t1, np.full(stop.size, 1200), t2 - 180, t3 - 480])
    d = run_t * 3.0
    hr = np.full(t.size, 150.0)
    runs = analysis.runs_dataframe(
        [{"id": "x", "type": "Run", "distance": float(d[-1]), "moving_time": 3000, "start_date_local": "2026-10-01T07:00:00"}]
    )
    hv = analysis.compute_hr_vdot(runs, {"x": {"time": t.tolist(), "distance": d.tolist(), "heartrate": hr.tolist()}}.__getitem__, 190, 50)
    assert hv.loc[0, "pace_s_per_km"] == pytest.approx(1000 / 3.0, rel=0.01)


def test_verify_runs_matches_demo_and_flags_mismatch():
    acts, streams, _ = demo.generate(TODAY, weeks=4)
    runs = analysis.runs_dataframe(acts)
    v = analysis.verify_runs(runs, streams.__getitem__, pd.Timestamp(TODAY) - pd.Timedelta(weeks=4))
    assert len(v) == len(runs)
    assert (v["issues"] == "").all(), v[v["issues"] != ""]
    bad = runs.copy()
    bad.loc[0, "distance_km"] *= 1.2
    v2 = analysis.verify_runs(bad, streams.__getitem__, pd.Timestamp(TODAY) - pd.Timedelta(weeks=4))
    assert "距離不一致" in v2.loc[0, "issues"]


def test_hr_vdot_summary_matches_formula():
    from marathon_coach.vdot import vdot_from_heart_rate

    runs = analysis.runs_dataframe(
        [{"id": "a", "type": "Run", "distance": 8800, "moving_time": 3600, "average_heartrate": 134, "start_date_local": "2026-10-03T16:58:00"}]
    )
    hv = analysis.compute_hr_vdot_summary(runs, 180, 60)
    v = 8800 / 3600 * 60
    assert hv.loc[0, "vdot"] == pytest.approx(vdot_from_heart_rate(v, 134, 60, 180))
    assert hv.loc[0, "pace_s_per_km"] == pytest.approx(3600 / 8.8)


def test_vo2max_from_wellness():
    from datetime import date
    from marathon_coach.analysis import vo2max_from_wellness

    wellness = [
        {"id": "2026-09-01", "vo2max": 50},
        {"id": "2026-09-14", "vo2max": 51.0},
        {"id": "2026-09-20", "vo2max": None},  # 手錶沒更新的日子
        {"id": "2026-10-10", "vo2max": 53},
        {"id": "2026-10-13", "ctl": 20.0},  # 沒有 vo2max 欄位
        {"id": "2026-10-20", "vo2max": 55},  # 未來日期不納入
    ]
    v = vo2max_from_wellness(wellness, as_of=date(2026, 10, 13))
    assert v == {"value": 53.0, "date": date(2026, 10, 10), "previous": 50.0}  # 4 週前（9/12）以前最近的一筆
    assert vo2max_from_wellness(wellness[3:4])["previous"] is None
    assert vo2max_from_wellness([]) is None and vo2max_from_wellness([{"id": "2026-10-13", "ctl": 20.0}]) is None
    from marathon_coach.analysis import resting_hr_trend, vo2max_series
    assert vo2max_series(wellness, as_of=date(2026, 10, 13)) == [(date(2026, 9, 1), 50.0), (date(2026, 9, 14), 51.0), (date(2026, 10, 10), 53.0)]
    hr = [{"id": f"2026-10-{d:02d}", "restingHR": 50 if d < 8 else 56} for d in range(1, 14)]
    assert resting_hr_trend(hr, date(2026, 10, 13)) == (pytest.approx(55.14, abs=0.01), 50.0)
    assert resting_hr_trend([], date(2026, 10, 13)) is None and resting_hr_trend(hr, date(2026, 12, 1)) is None


def test_form_table_and_zone():
    from marathon_coach.analysis import form_table, form_zone

    t = form_table([
        {"id": "2026-10-12", "ctl": 16.0, "atl": 20.0},
        {"id": "2026-10-13", "ctl": 16.0, "atl": 22.4},
        {"id": "2026-10-11", "ctl": None, "atl": 5.0},
    ])
    assert list(t["tsb"]) == [-4.0, pytest.approx(-6.4)]
    assert t["tsb_pct"].iloc[-1] == pytest.approx(-40.0)
    # 與 intervals.icu 相同的絕對分區：−12 為最佳訓練
    assert form_zone(-31)[0] == "高風險"
    assert form_zone(-12)[0] == "最佳訓練"
    assert form_zone(-10)[0] == "灰色地帶"
    assert form_zone(0)[0] == "灰色地帶"
    assert form_zone(10)[0] == "精神飽滿"
    assert form_zone(25)[0] == "過渡期"
    assert form_table([]).empty and form_table([{"id": "2026-10-13"}]).empty
    # 未來日期（intervals.icu 依排定課表算的預測）不納入
    future = [{"id": "2026-10-13", "ctl": 22.0, "atl": 32.0}, {"id": "2026-10-17", "ctl": 23.0, "atl": 35.0}]
    from datetime import date
    assert list(form_table(future, as_of=date(2026, 10, 13))["tsb"]) == [-10.0]


def test_top_max_hr():
    import pandas as pd
    from marathon_coach.analysis import top_max_hr

    runs = pd.DataFrame({
        "date": pd.to_datetime(["2026-10-13", "2026-10-10", "2026-10-08", "2026-10-06"]),
        "name": ["5K", "長跑", "訓練", "無心率"],
        "distance_km": [8.5, 11, 6, 5],
        "avg_hr": [152, 125, 128, None],
        "max_hr": [160, 178, 140, None],
    })
    t = top_max_hr(runs, n=2)
    assert list(t["max_hr"]) == [178, 160]
    assert "誤判" in t.loc[0, "note"] and t.loc[1, "note"] == ""


def test_garmin_devices_from_device_name():
    from marathon_coach.analysis import garmin_devices, runs_dataframe

    def act(i, device):
        return {"id": f"a{i}", "type": "Run", "start_date_local": f"2026-10-{i + 1:02d}T07:00:00", "distance": 5000,
                "moving_time": 1800, "device_name": device}

    runs = runs_dataframe([
        act(0, "Garmin vivoactive 5"), act(1, "Garmin vivoactive 5"), act(2, "garmin fenix 7"),
        act(3, "COROS PACE 3"), act(4, None), act(5, "Forerunner 55 (GARMIN)"),
    ])
    assert garmin_devices(runs) == ["Garmin vivoactive 5", "garmin fenix 7", "Garmin（Forerunner 55 (GARMIN)）"]
    assert garmin_devices(runs, limit=1) == ["Garmin vivoactive 5"]
    # 沒有 Garmin 裝置的資料就不標示
    assert garmin_devices(runs_dataframe([act(0, "COROS PACE 3"), act(1, None)])) == []
    assert garmin_devices(runs_dataframe([])) == []


def test_run_usage_explains_where_each_run_counts():
    from marathon_coach.analysis import run_usage

    assert run_usage("Run", True) == "跑量與課表 ✓；全力區段 ✓；心率推估 ✓"
    no_hr = run_usage("Run", False)
    assert "全力區段 ✓（沒有心率" in no_hr and "心率推估 ✗（沒有心率）" in no_hr
    treadmill = run_usage("VirtualRun", True)
    assert "全力區段 ✗" in treadmill and "心率推估 ✗" in treadmill and treadmill.startswith("跑量與課表 ✓")
    trail = run_usage("TrailRun", True)
    assert "全力區段 ✓" in trail and "心率推估 ✗" in trail


def test_hr_vdot_with_impossible_heart_rate_settings_returns_nothing():
    """最大心率不高於靜止心率（填錯）：不能除以零當掉，回傳空表，由畫面提示修正。"""
    import pandas as pd

    from marathon_coach import analysis

    runs = pd.DataFrame([{
        "id": "a1", "date": pd.Timestamp("2026-10-01"), "type": "Run", "name": "x", "distance_km": 10.0,
        "moving_time_s": 3000.0, "avg_hr": 150, "max_hr": 170,
    }])
    streams = {"time": list(range(0, 3000)), "distance": [i * 3.3 for i in range(3000)], "heartrate": [150] * 3000}
    for hr_max, hr_rest in ((100.0, 100.0), (60.0, 80.0)):
        assert analysis.compute_hr_vdot_summary(runs, hr_max, hr_rest).empty
        assert analysis.compute_hr_vdot(runs, lambda _id: streams, hr_max, hr_rest).empty
    assert len(analysis.compute_hr_vdot_summary(runs, 185.0, 50.0)) == 1
    assert len(analysis.compute_hr_vdot(runs, lambda _id: streams, 185.0, 50.0)) == 1


def test_aerobic_decoupling_detects_heart_rate_drift():
    from marathon_coach.analysis import aerobic_decoupling

    n = 90 * 60
    steady = {"time": list(range(n)), "distance": [3.0 * i for i in range(n)], "heartrate": [150] * n}
    assert aerobic_decoupling(steady) == pytest.approx(0, abs=0.01)
    drift = dict(steady, heartrate=[140 + 20 * i / n for i in range(n)])  # 同樣配速，心率越來越高
    assert aerobic_decoupling(drift) > 5
    assert aerobic_decoupling({**steady, "heartrate": []}) is None  # 沒有心率
    short = {k: v[: 40 * 60] for k, v in steady.items()}
    assert aerobic_decoupling(short) is None  # 太短
