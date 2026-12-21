from datetime import date

from marathon_coach import settings


def test_roundtrip(tmp_path):
    p = tmp_path / "s.json"
    values = {
        "race": "半馬", "race_date": date(2026, 12, 27), "run_days": [0, 1, 3, 5], "hr_max": 180, "frac": 0.85,
        "plan_anchor": {"race": "半馬", "start": date(2026, 10, 12), "km": 20.0, "long_km": 12.0},
    }
    settings.save(p, values)
    assert settings.load(p) == values


def test_load_missing_or_corrupt(tmp_path):
    assert settings.load(tmp_path / "nope.json") == {}
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert settings.load(bad) == {}


def test_version_is_consistent_across_files():
    """__version__、pyproject.toml 與 CHANGELOG.md 最新一版要一致（發版時三個一起改）。"""
    import re
    from pathlib import Path

    import marathon_coach

    root = Path(__file__).parent.parent
    version = marathon_coach.__version__
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    assert f'version = "{version}"' in (root / "pyproject.toml").read_text(encoding="utf-8")
    first = next(line for line in (root / "CHANGELOG.md").read_text(encoding="utf-8").splitlines() if line.startswith("## "))
    assert first.startswith(f"## v{version} ")


def test_requirements_match_pyproject():
    """requirements.txt（Streamlit Cloud 用）與 pyproject.toml 的相依套件要一致，下限都要列在 constraints-min.txt。"""
    import re
    from pathlib import Path

    import pytest

    tomllib = pytest.importorskip("tomllib")  # Python 3.11+；3.10 的 CI 略過這一項
    root = Path(__file__).parent.parent

    def lines(name):
        return sorted(ln.strip() for ln in (root / name).read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#"))

    deps = sorted(tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"])
    assert lines("requirements.txt") == deps
    floors = {m.group(1): m.group(2) for d in deps if (m := re.match(r"([a-z]+)>=([\d.]+)", d))}
    pinned = dict(ln.split("==") for ln in lines("constraints-min.txt"))
    assert set(pinned) == set(floors)
    for name, floor in floors.items():
        assert pinned[name].startswith(floor), f"{name}: constraints-min {pinned[name]} 與下限 {floor} 不一致"


def test_malformed_stored_settings_are_ignored(tmp_path):
    """存檔損毀或被改過（壞日期、不是 dict、巢狀過深、不是字串）一律當成沒有設定，不能丟出例外。"""
    from marathon_coach import settings

    bad = [
        '{"race_date": {"__date__": "nope"}}', '{"race_date": {"__date__": 5}}', "[1, 2]", "not json", "",
        '{"a": ' * 5000 + "1" + "}" * 5000,
    ]
    for text in bad:
        assert settings._parse(text) == {}
        f = tmp_path / "s.json"
        f.write_text(text, encoding="utf-8")
        assert settings.load(f) == {}
    for not_text in (None, 5, ["x"], {"a": 1}):
        assert settings._parse(not_text) == {}

    class Client:
        def __init__(self, events):
            self._events = events

        def events(self, a, b):
            return self._events

    note = {"external_id": settings.REMOTE_EXTERNAL_ID}
    assert settings.load_remote(Client([{**note, "description": 5}])) == {}
    assert settings.load_remote(Client([{**note, "description": '{"race_date": {"__date__": "x"}}'}])) == {}
    assert settings.load_remote(Client(["junk", None, {**note, "description": '{"race": "半馬"}'}])) == {"race": "半馬"}


def test_merge_only_writes_what_this_session_changed():
    """兩台裝置同時開著：存檔時只寫這次連線改過的項目，別台剛改的不能被舊畫面蓋掉。"""
    base = {"lookback": 8, "race": "全馬", "plan_anchor": {"km": 30.0}}
    mine = {**base, "lookback": 10}  # 這台只改了 lookback
    theirs = {"lookback": 8, "race": "半馬", "plan_anchor": {"km": 42.0}, "max_km": 60}  # 另一台改了其他的
    merged, incoming = settings.merge(base, mine, theirs)
    assert merged == {"lookback": 10, "race": "半馬", "plan_anchor": {"km": 42.0}, "max_km": 60}
    assert incoming == {"race": "半馬", "plan_anchor": {"km": 42.0}, "max_km": 60}
    # 同一項兩邊都改：以這次連線為準；另一台清掉的值（None）也要跟著清
    merged, incoming = settings.merge({"race": "全馬", "plan_anchor": {"km": 30.0}}, {"race": "半馬", "plan_anchor": {"km": 30.0}},
                                      {"race": "全馬", "plan_anchor": None})
    assert merged == {"race": "半馬", "plan_anchor": None} and incoming == {"plan_anchor": None}
    # 存檔沒變、或存檔是空的（第一次上傳）：照這次連線的內容寫，沒有要跟著更新的
    assert settings.merge(base, mine, base) == (mine, {})
    assert settings.merge({}, mine, {}) == (mine, {})
    # 存檔裡少了某一項（被判定不合格而丟掉）：保留這次連線的值
    assert settings.merge(base, mine, {"race": "全馬"}) == (mine, {})
