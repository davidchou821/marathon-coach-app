"""多人測試版：每個人用自己的 Key，伺服器主人的 Key、心率與設定檔都不能被使用或寫入。"""

from datetime import date, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from marathon_coach import settings as user_settings
from marathon_coach.intervals import IntervalsClient, IntervalsError

APP = Path(__file__).parent.parent / "app.py"


@pytest.fixture
def env(monkeypatch, tmp_path):
    # 伺服器主人的設定：多人模式下都不能被使用
    monkeypatch.setenv("INTERVALS_API_KEY", "OWNER_KEY")
    monkeypatch.setenv("INTERVALS_ATHLETE_ID", "i_owner")
    monkeypatch.setenv("HR_MAX", "165")
    monkeypatch.setenv("HR_REST", "52")
    monkeypatch.setenv("MULTI_USER", "true")
    monkeypatch.setenv("APP_PASSWORD", "")
    monkeypatch.setenv("SETTINGS_STORE", "")
    monkeypatch.setenv("TIMEZONE", "")
    monkeypatch.setenv("OWNER_EMAIL", "")
    monkeypatch.setenv("OWNER_TOKEN", "")
    settings_file = tmp_path / "user_settings.json"
    monkeypatch.setenv("MARATHON_COACH_SETTINGS", str(settings_file))

    store = {}  # athlete_id → 存在該使用者 intervals.icu 的設定
    seen = []  # 呼叫時用到的 (key, athlete)

    def load_remote(client):
        seen.append((client.session.auth[1], client.athlete_id))
        return dict(store.get(client.athlete_id, {}))

    def save_remote(client, values):
        seen.append((client.session.auth[1], client.athlete_id))
        store[client.athlete_id] = dict(values)

    def no_network(self, *a, **k):
        raise IntervalsError("測試：不連網")

    monkeypatch.setattr(user_settings, "load_remote", load_remote)
    monkeypatch.setattr(user_settings, "save_remote", save_remote)
    monkeypatch.setattr(IntervalsClient, "activities", no_network)
    return {"store": store, "seen": seen, "file": settings_file}


def _login(at, athlete, key):
    at.text_input(key="mu_athlete").input(athlete)
    at.text_input(key="mu_key").input(key)
    return at.run()


def test_owner_credentials_never_used(env):
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not at.exception
    assert not any("已從伺服器設定讀取" in c.value for c in at.sidebar.caption)
    assert at.text_input(key="mu_key").value == ""
    assert any("你自己的" in i.value for i in at.info)
    assert at.session_state["hr_max_input"] == 0  # 不帶入主人的心率
    assert all(athlete != "i_owner" and key != "OWNER_KEY" for key, athlete in env["seen"])
    assert not env["file"].exists()


def test_each_user_gets_own_settings(env):
    monday = date.today() - timedelta(days=date.today().weekday())
    env["store"]["i_alice"] = {
        "race": "半馬", "race_date": monday + timedelta(weeks=8),
        "plan_anchor": {"race": "半馬", "start": monday, "km": 30.0, "long_km": 12.0},
    }
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    _login(at, "i_alice", "ALICE_KEY")
    assert not at.exception
    assert at.session_state["race"] == "半馬"
    assert at.session_state["plan_anchor"]["km"] == 30.0
    assert ("ALICE_KEY", "i_alice") in env["seen"]

    # 換成另一個人：Alice 的計劃不能留下來
    _login(at, "i_bob", "BOB_KEY")
    assert not at.exception
    assert at.session_state["plan_anchor"] is None if "plan_anchor" in at.session_state else True
    assert at.session_state["race"] == "全馬"  # Bob 沒存過，回到預設
    assert ("BOB_KEY", "i_bob") in env["seen"]
    assert all(athlete != "i_owner" for _, athlete in env["seen"])
    assert not env["file"].exists()  # 從不寫伺服器上的共用設定檔


def test_switching_to_demo_keeps_login(env):
    monday = date.today() - timedelta(days=date.today().weekday())
    env["store"]["i_alice"] = {"race": "半馬", "plan_anchor": {"race": "半馬", "start": monday, "km": 30.0, "long_km": 12.0}}
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    _login(at, "i_alice", "ALICE_KEY")
    at.sidebar.radio(key="source").set_value("模擬資料（試用）").run()
    assert not at.exception
    at.sidebar.radio(key="source").set_value("intervals.icu").run()
    assert not at.exception
    assert at.session_state["_mu_athlete"] == "i_alice"
    assert at.session_state["plan_anchor"]["km"] == 30.0


def test_settings_saved_only_to_own_intervals(env):
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    _login(at, "i_carol", "CAROL_KEY")
    assert not at.exception
    assert "i_carol" in env["store"]  # 第一次登入就把預設設定存到自己的 intervals.icu
    assert set(env["store"]) == {"i_carol"}
    assert not env["file"].exists()


class _User(dict):
    """代替 st.user：Streamlit Cloud 私人 App 由平台填入登入者的 email。"""


def _as_viewer(monkeypatch, email):
    import streamlit
    monkeypatch.setattr(streamlit, "user", _User(email=email) if email else _User())


def test_owner_email_uses_server_credentials_without_password(env, monkeypatch):
    monkeypatch.setenv("OWNER_EMAIL", "Owner@Example.com")
    monkeypatch.setenv("APP_PASSWORD", "secret")
    _as_viewer(monkeypatch, "owner@example.com")
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not at.exception
    assert not any(t.label == "密碼" for t in at.text_input)
    assert any("已從伺服器設定讀取" in c.value for c in at.sidebar.caption)
    assert at.session_state["hr_max_input"] == 165  # 主人的心率預設值
    assert ("OWNER_KEY", "i_owner") in env["seen"]


def test_other_viewer_still_needs_password_and_own_key(env, monkeypatch):
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.com")
    monkeypatch.setenv("APP_PASSWORD", "secret")
    _as_viewer(monkeypatch, "friend@example.com")
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert any(t.label == "密碼" for t in at.text_input)
    at.text_input[0].input("secret").run()
    assert not at.exception
    assert at.text_input(key="mu_key").value == ""
    assert all(key != "OWNER_KEY" for key, _ in env["seen"])


def test_no_viewer_email_is_never_owner(env, monkeypatch):
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.com")
    _as_viewer(monkeypatch, "")
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not at.exception
    assert at.text_input(key="mu_key").value == ""
    assert all(key != "OWNER_KEY" for key, _ in env["seen"])


def test_owner_link_uses_server_credentials_without_password(env, monkeypatch):
    monkeypatch.setenv("OWNER_TOKEN", "s3cret-token")
    monkeypatch.setenv("APP_PASSWORD", "secret")
    _as_viewer(monkeypatch, "")  # 公開 App：拿不到登入者 email
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.query_params["owner"] = "s3cret-token"
    at.run()
    assert not at.exception
    assert not any(t.label == "密碼" for t in at.text_input)
    assert any("已從伺服器設定讀取" in c.value and "主人專用連結" in c.value for c in at.sidebar.caption)
    assert at.session_state["hr_max_input"] == 165  # 主人的心率預設值
    assert ("OWNER_KEY", "i_owner") in env["seen"]


@pytest.mark.parametrize("token", ["", "wrong", "s3cret-tok"])
def test_wrong_or_missing_owner_token_is_not_owner(env, monkeypatch, token):
    monkeypatch.setenv("OWNER_TOKEN", "s3cret-token")
    monkeypatch.setenv("APP_PASSWORD", "secret")
    at = AppTest.from_file(str(APP), default_timeout=60)
    if token:
        at.query_params["owner"] = token
    at.run()
    assert any(t.label == "密碼" for t in at.text_input)
    at.text_input[0].input("secret").run()
    assert not at.exception
    assert at.text_input(key="mu_key").value == ""
    assert all(key != "OWNER_KEY" for key, _ in env["seen"])
    assert bool(token) == any("OWNER_TOKEN" in w.value for w in at.sidebar.warning)  # 帶錯 token 才提示


def test_empty_owner_token_setting_never_matches(env, monkeypatch):
    monkeypatch.setenv("OWNER_TOKEN", "")
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.query_params["owner"] = ""
    at.run()
    assert not at.exception
    assert at.text_input(key="mu_key").value == ""
    assert all(key != "OWNER_KEY" for key, _ in env["seen"])


class _Context:
    """代替 st.context：只提供瀏覽器送來的 cookie。"""

    def __init__(self, cookies):
        self.cookies = cookies


def _with_cookies(monkeypatch, cookies):
    import streamlit
    monkeypatch.setattr(streamlit, "context", _Context(cookies))


def _device_cookie(token):
    import hashlib
    import hmac
    return hmac.new(token.encode(), b"marathon-coach owner device", hashlib.sha256).hexdigest()


def _cookie_scripts(at):
    return [str(e.proto) for e in at.get("iframe")]


def test_owner_link_remembers_device_with_cookie(env, monkeypatch):
    monkeypatch.setenv("OWNER_TOKEN", "s3cret-token")
    _with_cookies(monkeypatch, {})
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.query_params["owner"] = "s3cret-token"
    at.run()
    assert not at.exception
    scripts = _cookie_scripts(at)
    assert any("mc_owner=" + _device_cookie("s3cret-token") in s for s in scripts)
    assert not any("s3cret-token" in s for s in scripts)  # cookie 不直接存 token


def test_remembered_device_is_owner_without_link(env, monkeypatch):
    monkeypatch.setenv("OWNER_TOKEN", "s3cret-token")
    monkeypatch.setenv("APP_PASSWORD", "secret")
    _with_cookies(monkeypatch, {"mc_owner": _device_cookie("s3cret-token")})
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not at.exception
    assert not any(t.label == "密碼" for t in at.text_input)
    assert any("這台裝置已記住主人" in c.value for c in at.sidebar.caption)
    assert ("OWNER_KEY", "i_owner") in env["seen"]
    assert not _cookie_scripts(at)  # 已經記住就不用再寫


@pytest.mark.parametrize("owner_token,cookie", [
    ("s3cret-token", "wrong"),
    ("s3cret-token", ""),
    ("new-token", _device_cookie("s3cret-token")),  # 換了 OWNER_TOKEN，舊裝置失效
    ("", ""),
])
def test_wrong_device_cookie_is_not_owner(env, monkeypatch, owner_token, cookie):
    monkeypatch.setenv("OWNER_TOKEN", owner_token)
    _with_cookies(monkeypatch, {"mc_owner": cookie})
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not at.exception
    assert at.text_input(key="mu_key").value == ""
    assert all(key != "OWNER_KEY" for key, _ in env["seen"])


def test_owner_token_typed_on_password_page(env, monkeypatch):
    monkeypatch.setenv("OWNER_TOKEN", "s3cret-token")
    monkeypatch.setenv("APP_PASSWORD", "secret")
    _with_cookies(monkeypatch, {})
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    at.text_input[0].input(" s3cret-token ").run()
    assert not at.exception
    assert any("已從伺服器設定讀取" in c.value for c in at.sidebar.caption)
    assert ("OWNER_KEY", "i_owner") in env["seen"]
    assert any("mc_owner=" + _device_cookie("s3cret-token") in s for s in _cookie_scripts(at))


def test_owner_token_typed_in_sidebar(env, monkeypatch):
    monkeypatch.setenv("OWNER_TOKEN", "s3cret-token")
    _with_cookies(monkeypatch, {})
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    at.text_input(key="owner_token_input").input("wrong").run()
    assert any("主人密語不正確" in e.value for e in at.sidebar.error)
    assert all(key != "OWNER_KEY" for key, _ in env["seen"])
    at.text_input(key="owner_token_input").input("s3cret-token").run()
    assert not at.exception
    assert any("已從伺服器設定讀取" in c.value for c in at.sidebar.caption)


def test_forget_device_clears_cookie_and_owner(env, monkeypatch):
    monkeypatch.setenv("OWNER_TOKEN", "s3cret-token")
    monkeypatch.setenv("APP_PASSWORD", "secret")
    _with_cookies(monkeypatch, {"mc_owner": _device_cookie("s3cret-token")})
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    next(b for b in at.sidebar.button if b.label == "這台裝置不再記住主人").click().run()
    assert not at.exception
    assert any(t.label == "密碼" for t in at.text_input)  # 回到一般訪客
    assert any("mc_owner=;" in s and "max-age=0" in s for s in _cookie_scripts(at))


@pytest.mark.parametrize("athlete", ["i1/events?oldest=x&x=", "../activity/i555/streams?", "i 1"])
def test_malformed_athlete_id_sends_no_requests(env, athlete):
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    _login(at, athlete, "SOME_KEY")
    assert not at.exception
    assert any("Athlete ID 格式不正確" in e.value for e in at.sidebar.error)
    assert env["seen"] == []  # 沒有用這組資料呼叫 intervals.icu


def test_caption_does_not_claim_settings_are_remembered_when_they_are_not(env):
    """多人模式：還沒輸入 Key、或讀不到存檔時，不能寫「設定會自動記住」。"""
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    notes = " ".join(c.value for c in at.sidebar.caption)
    assert "設定才會被記住" in notes and "設定會自動記住" not in notes


def _owner_note():
    monday = date.today() - timedelta(days=date.today().weekday())
    from marathon_coach import gear

    shoes = gear.add_shoe(gear.empty(), "Daily Trainer", 320)
    return {
        "race": "半馬", "race_date": monday + timedelta(weeks=8, days=6), "goal_半馬": "1:52:00",
        "history_weeks": 30, "hr_max_input": 181, "gear": shoes,
    }


def test_sidebar_owner_login_does_not_overwrite_owners_saved_settings(env, monkeypatch):
    """訪客畫面（預設值）在側邊欄輸入主人密語變成主人：主人原本存好的設定與跑鞋紀錄不能被預設值蓋掉。"""
    monkeypatch.setenv("OWNER_TOKEN", "s3cret-token")
    _with_cookies(monkeypatch, {})
    env["store"]["i_owner"] = _owner_note()
    before = dict(env["store"]["i_owner"])
    at = AppTest.from_file(str(APP), default_timeout=60).run()  # 先以訪客身分載入一次，畫面上是預設值
    at.text_input(key="owner_token_input").input("s3cret-token").run()
    at.run()
    assert not at.exception
    assert any("已從伺服器設定讀取" in c.value for c in at.sidebar.caption)
    for key, value in before.items():
        assert at.session_state[key] == value, key
        assert env["store"]["i_owner"][key] == value, key
    assert not env["file"].exists() or all(
        user_settings.load(env["file"]).get(k) == v for k, v in before.items()
    )


def test_visitor_state_is_not_carried_into_owner_after_sidebar_login(env, monkeypatch):
    """訪客 A 已經用自己的 Key 登入，同一個分頁再輸入主人密語：A 的設定不能寫進主人的存檔。"""
    monkeypatch.setenv("OWNER_TOKEN", "s3cret-token")
    _with_cookies(monkeypatch, {})
    env["store"]["i_owner"] = _owner_note()
    before = dict(env["store"]["i_owner"])
    monday = date.today() - timedelta(days=date.today().weekday())
    env["store"]["i_alice"] = {"race": "全馬", "race_date": monday + timedelta(weeks=20), "goal_全馬": "4:30:00", "history_weeks": 12}
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    _login(at, "i_alice", "ALICE_KEY")
    assert at.session_state["goal_全馬"] == "4:30:00"
    at.text_input(key="owner_token_input").input("s3cret-token").run()
    at.run()
    assert not at.exception
    for key, value in before.items():
        assert env["store"]["i_owner"][key] == value, key
    assert env["store"]["i_owner"].get("goal_全馬") != "4:30:00"
    assert at.session_state["race"] == "半馬" and at.session_state["history_weeks"] == 30


def test_owner_logout_does_not_fall_back_to_previous_visitor(env, monkeypatch):
    """訪客 A 登入後，主人在同一分頁登入再按「不再記住主人」：不能自動切回 A 的 Key 與資料。"""
    monkeypatch.setenv("OWNER_TOKEN", "s3cret-token")
    _with_cookies(monkeypatch, {})
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    _login(at, "i_alice", "ALICE_KEY")
    at.text_input(key="owner_token_input").input("s3cret-token").run()
    assert any("已從伺服器設定讀取" in c.value for c in at.sidebar.caption)
    env["seen"].clear()
    next(b for b in at.sidebar.button if b.label == "這台裝置不再記住主人").click().run()
    at.run()
    assert not at.exception
    assert at.text_input(key="mu_key").value == "" and at.text_input(key="mu_athlete").value == ""
    assert "_mu_key" not in at.session_state and "_authed" not in at.session_state
    assert all(key != "ALICE_KEY" for key, _ in env["seen"])


def test_visitor_logout_clears_server_side_data(env, monkeypatch):
    from marathon_coach.ui import data

    forgotten = []
    monkeypatch.setattr(data, "forget_user", lambda key, athlete: forgotten.append((key, athlete)))
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    _login(at, "i_alice", "ALICE_KEY")
    next(b for b in at.sidebar.button if b.label == "登出").click().run()
    assert not at.exception
    assert forgotten == [("ALICE_KEY", "i_alice")]
    assert at.text_input(key="mu_key").value == ""


def test_too_many_failures_lock_password_but_not_remembered_owner(env, monkeypatch):
    """全站錯誤次數到上限：連正確密碼也先不驗證（開很多連線同時猜也沒用）；已記住的主人裝置照常進得來。"""
    from marathon_coach.ui import auth

    monkeypatch.setenv("OWNER_TOKEN", "s3cret-token")
    monkeypatch.setenv("APP_PASSWORD", "secret")
    for _ in range(auth.LOGIN_MAX_FAILURES):
        auth.login_throttle().record_failure()
    _with_cookies(monkeypatch, {})
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    at.text_input[0].input("secret").run()
    assert any(auth.TOO_MANY_ATTEMPTS in e.value for e in at.error)
    assert any(t.label == "密碼" for t in at.text_input)
    link = AppTest.from_file(str(APP), default_timeout=60)
    link.query_params["owner"] = "s3cret-token"
    link.run()
    assert any(t.label == "密碼" for t in link.text_input)  # 鎖住時主人連結也先不驗證
    _with_cookies(monkeypatch, {"mc_owner": _device_cookie("s3cret-token")})
    owner = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not owner.exception
    assert any("已從伺服器設定讀取" in c.value for c in owner.sidebar.caption)


def test_wrong_owner_link_counts_as_failure_even_without_owner_token(env, monkeypatch):
    """沒設 OWNER_TOKEN 時，帶 ?owner= 也一樣算一次失敗並延遲：外人無法從回應快慢判斷有沒有設主人密語。"""
    from marathon_coach.ui import auth

    monkeypatch.setattr(auth, "FAILED_LOGIN_DELAY_S", 0)
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.query_params["owner"] = "guess"
    at.run()
    assert not at.exception
    assert len(auth.login_throttle()._failures) == 1


@pytest.mark.parametrize("token,warned", [("s3cret-token", True), ("x" * 24, False)])
def test_short_owner_token_warns_only_the_owner(env, monkeypatch, token, warned):
    monkeypatch.setenv("OWNER_TOKEN", token)
    owner = AppTest.from_file(str(APP), default_timeout=60)
    owner.query_params["owner"] = token
    owner.run()
    assert not owner.exception
    assert warned == any("OWNER_TOKEN" in w.value and "容易被猜中" in w.value for w in owner.sidebar.warning)
    guest = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not any("容易被猜中" in w.value for w in guest.sidebar.warning)
