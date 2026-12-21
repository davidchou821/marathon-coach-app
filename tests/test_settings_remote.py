from datetime import date

from marathon_coach import settings


class FakeClient:
    def __init__(self, events=None, fail=False):
        self._events = events or []
        self.fail = fail
        self.upserted = []

    def events(self, oldest, newest):
        if self.fail:
            raise RuntimeError("down")
        return self._events

    def upsert_events(self, events):
        self.upserted.extend(events)
        for e in events:
            self._events = [x for x in self._events if x.get("external_id") != e["external_id"]] + [e]


def test_remote_roundtrip():
    c = FakeClient()
    assert settings.load_remote(c) == {}
    values = {"race": "半馬", "race_date": date(2026, 12, 27), "run_days": [1, 3, 5]}
    settings.save_remote(c, values)
    ev = c.upserted[0]
    assert ev["category"] == "NOTE" and ev["external_id"] == settings.REMOTE_EXTERNAL_ID
    assert not ev["external_id"].startswith("marathon-coach-")  # 不會被課表同步誤刪
    assert settings.load_remote(c) == values


def test_remote_failure_returns_none():
    assert settings.load_remote(FakeClient(fail=True)) is None


def test_remote_bad_json():
    c = FakeClient([{"external_id": settings.REMOTE_EXTERNAL_ID, "description": "not json"}])
    assert settings.load_remote(c) == {}
