from datetime import date

import pytest

from marathon_coach.intervals import BASE_URL, IntervalsClient, IntervalsError, parse_streams


class FakeResponse:
    def __init__(self, status, payload):
        self.status_code, self._payload = status, payload
        self.ok = 200 <= status < 300
        self.text = str(payload)

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, responses):
        self.responses, self.calls, self.auth = responses, [], None

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        return self.responses.pop(0)


def test_auth_and_activities_request():
    s = FakeSession([FakeResponse(200, [{"id": "a1"}])])
    c = IntervalsClient("KEY", "i42", cache_dir=None, session=s)
    assert c.activities(date(2026, 1, 1), date(2026, 2, 1)) == [{"id": "a1"}]
    assert s.auth == ("API_KEY", "KEY")
    assert s.calls[0] == (f"{BASE_URL}/athlete/i42/activities", {"oldest": "2026-01-01", "newest": "2026-02-01"})


def test_streams_are_cached(tmp_path):
    payload = [{"type": "time", "data": [0, 1]}, {"type": "distance", "data": [0, 3]}]
    s = FakeSession([FakeResponse(200, payload)])
    c = IntervalsClient("KEY", "i42", cache_dir=tmp_path, session=s)
    assert c.streams("a1") == {"time": [0, 1], "distance": [0, 3]}
    assert c.streams("a1") == {"time": [0, 1], "distance": [0, 3]}
    assert len(s.calls) == 1


def test_auth_error_message():
    c = IntervalsClient("KEY", "i42", cache_dir=None, session=FakeSession([FakeResponse(401, {})]))
    with pytest.raises(IntervalsError, match="驗證失敗"):
        c.athlete()


def test_parse_streams_accepts_dict():
    assert parse_streams({"time": [1], "foo": 3}) == {"time": [1]}


def test_network_error_is_wrapped():
    import requests

    class Broken(FakeSession):
        def get(self, *a, **k):
            raise requests.ConnectionError("down")

    c = IntervalsClient("KEY", "i42", cache_dir=None, session=Broken([]))
    with pytest.raises(IntervalsError, match="無法連線"):
        c.athlete()


def test_upsert_events_posts_bulk_with_upsert():
    from datetime import date

    from marathon_coach.workouts import five_k_test

    class PostSession(FakeSession):
        def post(self, url, json=None, params=None, timeout=None):
            self.calls.append((url, json, params))
            return self.responses.pop(0)

    resp = FakeResponse(200, [{"id": 1}])
    resp.content = b"[]"
    s = PostSession([resp])
    c = IntervalsClient("KEY", "i42", cache_dir=None, session=s)
    ev = five_k_test(date(2026, 10, 20), 40)
    c.upsert_events([ev])
    url, payload, params = s.calls[0]
    assert url == f"{BASE_URL}/athlete/i42/events/bulk" and params == {"upsert": "true"}
    assert payload[0]["start_date_local"] == "2026-10-20T00:00:00"
    assert payload[0]["category"] == "WORKOUT" and payload[0]["type"] == "Run"
    lines = payload[0]["description"].splitlines()
    assert any(line.startswith("- 全力測驗 前段保守 最後盡全力 5km ") for line in lines) and lines.count("Warmup") == 1


def test_sync_events_upserts_and_removes_only_own_stale_events():
    from datetime import date

    class SyncSession(FakeSession):
        def __init__(self):
            super().__init__([])
            self.posted, self.deleted = [], []

        def get(self, url, params=None, timeout=None):
            return FakeResponse(200, [
                {"id": 1, "external_id": "marathon-coach-plan-2026-10-12"},  # 舊的、已不在計劃
                {"id": 2, "external_id": "marathon-coach-plan-2026-10-15"},  # 仍在計劃
                {"id": 3, "external_id": None, "name": "使用者自己加的"},
                {"id": 4, "external_id": "other-app-1"},
            ])

        def post(self, url, json=None, params=None, timeout=None):
            self.posted.append(json)
            r = FakeResponse(200, [])
            r.content = b"[]"
            return r

        def delete(self, url, timeout=None):
            self.deleted.append(url.rsplit("/", 1)[-1])
            return FakeResponse(200, {})

    s = SyncSession()
    c = IntervalsClient("KEY", "i42", cache_dir=None, session=s)
    events = [{"external_id": "marathon-coach-plan-2026-10-15"}, {"external_id": "marathon-coach-plan-2026-10-17"}]
    n_up, n_del = c.sync_events(events, date(2026, 10, 10), date(2026, 12, 27), "marathon-coach-")
    assert (n_up, n_del) == (2, 1)
    assert s.deleted == ["1"]
    assert len(s.posted[0]) == 2

    # 重建：本工具的課全部先刪再建（Garmin 才會收到新版），別人的課不動
    s2 = SyncSession()
    c2 = IntervalsClient("KEY", "i42", cache_dir=None, session=s2)
    n_up, n_del = c2.sync_events(events, date(2026, 10, 10), date(2026, 12, 27), "marathon-coach-", rebuild=True)
    assert (n_up, n_del) == (2, 1)
    assert sorted(s2.deleted) == ["1", "2"]
    assert len(s2.posted[0]) == 2


def test_stream_cache_rejects_path_like_activity_ids(tmp_path):
    from marathon_coach.intervals import IntervalsClient

    client = IntervalsClient("k", "i1", cache_dir=tmp_path)
    assert client._stream_cache_file("i12345") == tmp_path / "streams" / "i1" / "i12345.json"
    for bad in ("../../etc/passwd", "a/b", "..", "", "x" * 65, "a.b"):
        assert client._stream_cache_file(bad) is None
        assert not client.has_cached_streams(bad)


class TextResponse(FakeResponse):
    """200 但內容不是 JSON（例如維護頁面）。"""

    def json(self):
        raise ValueError("not json")


@pytest.mark.parametrize("athlete", ["i1/events?oldest=x&x=", "../activity/i555/streams?", "i1/../../x", "i1#", "i 1", "x" * 65])
def test_athlete_id_cannot_rewrite_request_path(athlete):
    with pytest.raises(IntervalsError):
        IntervalsClient("KEY", athlete, cache_dir=None)


def test_stream_cache_is_separate_per_athlete(tmp_path):
    payload = [{"type": "time", "data": [0, 1]}, {"type": "distance", "data": [0, 3]}]
    alice = IntervalsClient("ALICE", "i_alice", cache_dir=tmp_path, session=FakeSession([FakeResponse(200, payload)]))
    alice.streams("a1")
    assert alice.has_cached_streams("a1")
    # 另一個帳號用同一個活動 ID：讀不到 Alice 的快取，必須自己向 API 要（這裡 API 拒絕）
    mallory = IntervalsClient("MALLORY", "i_mallory", cache_dir=tmp_path, session=FakeSession([FakeResponse(403, "no")]))
    assert not mallory.has_cached_streams("a1")
    with pytest.raises(IntervalsError):
        mallory.streams("a1")


def test_corrupt_stream_cache_is_refetched(tmp_path):
    payload = [{"type": "time", "data": [0, 1]}, {"type": "distance", "data": [0, 3]}]
    s = FakeSession([FakeResponse(200, payload)])
    c = IntervalsClient("KEY", "i42", cache_dir=tmp_path, session=s)
    f = c._stream_cache_file("a1")
    f.parent.mkdir(parents=True)
    f.write_text('{"time": [0, 1], "dist')  # 寫到一半的檔案
    assert c.streams("a1") == {"time": [0, 1], "distance": [0, 3]}
    assert len(s.calls) == 1
    assert c.streams("a1") == {"time": [0, 1], "distance": [0, 3]} and len(s.calls) == 1  # 已修復，不再重抓
    assert not [p for p in f.parent.iterdir() if p.name.startswith(".stream-")]  # 沒有留下暫存檔


def test_non_json_response_is_reported_not_raised_raw():
    c = IntervalsClient("KEY", "i42", cache_dir=None, session=FakeSession([TextResponse(200, "<html>maintenance</html>")]))
    with pytest.raises(IntervalsError):
        c.activities(date(2026, 1, 1), date(2026, 2, 1))


def test_activity_without_streams_is_not_requested_again(tmp_path):
    """沒有逐秒資料的活動（手動輸入）：空的結果也要快取，不能每次都重新請求。"""
    import os
    import time

    from marathon_coach.intervals import EMPTY_STREAMS_TTL_S

    s = FakeSession([FakeResponse(200, []), FakeResponse(200, [{"type": "time", "data": [0, 1]}, {"type": "distance", "data": [0, 3]}])])
    c = IntervalsClient("KEY", "i42", cache_dir=tmp_path, session=s)
    assert c.streams("a1") == {} and c.streams("a1") == {} and c.streams("a1") == {}
    assert len(s.calls) == 1 and c.has_cached_streams("a1")
    # 過期後再問一次：剛上傳的活動可能稍後才有資料
    old = time.time() - EMPTY_STREAMS_TTL_S - 60
    os.utime(tmp_path / "streams" / "i42" / "a1.json", (old, old))
    assert not c.has_cached_streams("a1")
    assert c.streams("a1") == {"time": [0, 1], "distance": [0, 3]}
    assert len(s.calls) == 2 and c.has_cached_streams("a1")


def test_write_errors_and_failed_rebuild_are_explained():
    from datetime import date

    class Session(FakeSession):
        def __init__(self, post_status, existing):
            super().__init__([])
            self.post_status, self.existing, self.deleted = post_status, existing, []

        def get(self, url, params=None, timeout=None):
            return FakeResponse(200, self.existing)

        def post(self, url, json=None, params=None, timeout=None):
            return FakeResponse(self.post_status, "busy")

        def delete(self, url, timeout=None):
            self.deleted.append(url.rsplit("/", 1)[-1])
            return FakeResponse(404, "gone")  # 已經不在：當作刪好了

    events = [{"external_id": "marathon-coach-plan-2026-10-15"}]
    old = [{"id": 2, "external_id": "marathon-coach-plan-2026-10-15"}]
    # 寫入也要認得請求次數上限與權限不足
    c = IntervalsClient("KEY", "i42", cache_dir=None, session=Session(429, []))
    with pytest.raises(IntervalsError, match="超過上限"):
        c.upsert_events(events)
    c = IntervalsClient("KEY", "i42", cache_dir=None, session=Session(403, []))
    with pytest.raises(IntervalsError, match="拒絕寫入"):
        c.upsert_events(events)
    # 重建時舊課已刪、新課建立失敗：訊息要講清楚現在行事曆上沒有課，再推一次即可
    s = Session(500, old)
    c = IntervalsClient("KEY", "i42", cache_dir=None, session=s)
    with pytest.raises(IntervalsError, match="舊的課表已經刪除.*請再推送一次"):
        c.sync_events(events, date(2026, 10, 10), date(2026, 12, 27), "marathon-coach-", rebuild=True)
    assert s.deleted == ["2"]


def test_wellness_keeps_only_fields_the_app_uses():
    """體重、睡眠、HRV、備註等不需要的健康資料不保留，也就不會進快取。"""
    rows = [{"id": "2026-10-01", "ctl": 30.0, "atl": 35.0, "restingHR": 50, "vo2max": 52,
             "weight": 70.5, "sleepSecs": 25000, "hrv": 60, "menstrualPhase": "x", "comments": "私人備註"}]
    c = IntervalsClient("KEY", "i42", cache_dir=None, session=FakeSession([FakeResponse(200, rows)]))
    assert c.wellness(date(2026, 10, 1), date(2026, 10, 2)) == [
        {"id": "2026-10-01", "ctl": 30.0, "atl": 35.0, "restingHR": 50, "vo2max": 52}
    ]
    c = IntervalsClient("KEY", "i42", cache_dir=None, session=FakeSession([FakeResponse(200, {"unexpected": 1})]))
    assert c.wellness(date(2026, 10, 1), date(2026, 10, 2)) == []


def test_clear_stream_cache_removes_only_that_athlete(tmp_path):
    payload = [{"type": "time", "data": [0, 1]}, {"type": "distance", "data": [0, 3]}]
    mine = IntervalsClient("KEY", "i42", cache_dir=tmp_path, session=FakeSession([FakeResponse(200, payload)]))
    other = IntervalsClient("KEY2", "i43", cache_dir=tmp_path, session=FakeSession([FakeResponse(200, payload)]))
    mine.streams("a1")
    other.streams("a1")
    mine.clear_stream_cache()
    assert not mine.has_cached_streams("a1") and other.has_cached_streams("a1")
    mine.clear_stream_cache()  # 已經沒有快取也不出錯
