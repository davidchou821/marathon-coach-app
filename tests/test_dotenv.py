import os

from marathon_coach.dotenv import load_dotenv


def test_load_dotenv(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text('# comment\nA_KEY=abc\nexport B_KEY="quoted value"\nC_KEY=\'x\'\nKEEP=new\nbad line\n', encoding="utf-8")
    for k in ("A_KEY", "B_KEY", "C_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("KEEP", "old")
    loaded = load_dotenv(f)
    assert os.environ["A_KEY"] == "abc"
    assert os.environ["B_KEY"] == "quoted value"
    assert os.environ["C_KEY"] == "x"
    assert os.environ["KEEP"] == "old"  # 已存在的環境變數不覆蓋
    assert "KEEP" not in loaded


def test_missing_file_is_noop(tmp_path):
    assert load_dotenv(tmp_path / "nope.env") == {}
