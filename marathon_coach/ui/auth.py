"""登入與主人辨識：讀取伺服器設定、判斷這次連線是不是主人、密碼頁。

每次重跑由 app.py 呼叫 resolve() 得到一個 Auth，再明確傳給需要的函式；
不放在模組層級的變數裡，因為同一個伺服器上每個連線的身分都不一樣。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import streamlit as st
import streamlit.components.v1 as components

ROOT = Path(__file__).resolve().parents[2]  # 專案根目錄（app.py 所在）
SECRETS_FILES = [ROOT / ".streamlit" / "secrets.toml", Path.home() / ".streamlit" / "secrets.toml"]

# Streamlit Cloud 喚醒 App、登入導轉或手機主畫面捷徑常把網址的 ?owner= 丟掉，
# 所以主人被認出一次後，在這台裝置的瀏覽器存一個 cookie（由 OWNER_TOKEN 推導，換 token 就失效）
OWNER_COOKIE = "mc_owner"
FAILED_LOGIN_DELAY_S = 1.0  # 密碼或主人密語輸入錯誤時延遲回應，拖慢暴力嘗試（仍請使用夠長的亂數）
# 全站（所有連線一起算）的錯誤次數上限：開很多連線同時猜也受限。超過就暫停驗證，直到最舊的一次錯誤滿 10 分鐘。
# 主人的裝置 cookie 不受影響，所以被亂猜時主人仍進得來。
LOGIN_WINDOW_S = 600
LOGIN_MAX_FAILURES = 20
# 低於這個長度只在主人畫面提醒（不直接停用，避免主人被鎖在外面）
MIN_OWNER_TOKEN_LEN = 24
MIN_PASSWORD_LEN = 12
# 換身分時要清掉的上一位使用者的登入狀態（多人模式訪客的 Key、已通過密碼）
GUEST_STATE = ("_mu_key", "_mu_athlete", "mu_key", "mu_athlete", "_authed")
# 多人模式下，這些伺服器設定只給主人用
OWNER_ONLY_SETTINGS = {"INTERVALS_API_KEY", "INTERVALS_ATHLETE_ID", "HR_MAX", "HR_REST"}
TRUE_VALUES, FALSE_VALUES = ("1", "true", "yes", "on"), ("", "0", "false", "no", "off")


class LoginThrottle:
    """記錄最近的登入失敗時間；window 秒內失敗達 limit 次就暫停驗證。執行緒安全（Streamlit 每個連線一條執行緒）。"""

    def __init__(self, window: float = LOGIN_WINDOW_S, limit: int = LOGIN_MAX_FAILURES, clock=time.monotonic):
        self.window, self.limit, self.clock = window, limit, clock
        self._failures: deque[float] = deque()
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        while self._failures and now - self._failures[0] >= self.window:
            self._failures.popleft()

    def locked(self) -> bool:
        with self._lock:
            self._prune(self.clock())
            return len(self._failures) >= self.limit

    def record_failure(self) -> None:
        with self._lock:
            now = self.clock()
            self._prune(now)
            if len(self._failures) < self.limit:  # 上限內才記，攻擊時表不會無限長大
                self._failures.append(now)


@st.cache_resource
def login_throttle() -> LoginThrottle:
    """整個伺服器共用一份（不是每個連線各一份）。"""
    return LoginThrottle()


def forget_guest() -> None:
    """換身分時清掉上一位使用者留在這次連線的 Key 與「已通過密碼」，下一個人不會直接沿用。"""
    for key in GUEST_STATE:
        st.session_state.pop(key, None)


def raw_setting(name: str, errors: list[str]) -> str:
    """優先讀環境變數（含 .env），其次讀 .streamlit/secrets.toml。設定檔讀不出來時記到 errors。"""
    if os.environ.get(name):
        return os.environ[name]
    try:
        return str(st.secrets.get(name, ""))
    except Exception:  # 沒有 secrets.toml；有檔案卻讀不出來（格式錯誤）則視為設定錯誤
        if any(f.is_file() for f in SECRETS_FILES):
            msg = "`.streamlit/secrets.toml` 讀取失敗（TOML 格式錯誤？）。為避免密碼或多人模式設定被略過，程式先停止；請修正後重新啟動。"
            if msg not in errors:
                errors.append(msg)
        return ""


def viewer_email() -> str:
    """Streamlit Cloud 私人 App 由平台驗證登入者，email 只能來自平台，使用者無法自行填寫。"""
    try:
        return str(st.user.get("email") or "").strip().lower()
    except Exception:
        return ""


def owner_token_in_url() -> str:
    """主人專用連結 ?owner=... 帶的 token（公開 App 拿不到登入者 email 時用這個辨識主人）。"""
    try:
        return str(st.query_params.get("owner") or "").strip()
    except Exception:
        return ""


def owner_cookie() -> str:
    try:
        return str(st.context.cookies.get(OWNER_COOKIE) or "")
    except Exception:
        return ""


@dataclass
class Auth:
    """這次連線的身分與伺服器設定。

    多人測試版（MULTI_USER = true）：每個人輸入自己的 intervals.icu Key，伺服器不使用任何人的 Key 或心率預設值，
    設定只存到各自的 intervals.icu，不寫伺服器上的共用檔案。
    主人用自己的 Streamlit 帳號打開時（secrets 的 OWNER_EMAIL），或用主人專用連結 ?owner=<OWNER_TOKEN> 打開時，
    直接用伺服器上的 Key，不用輸入密碼與 Key。
    """

    owner_token: str = field(repr=False)
    device_value: str = field(repr=False)  # 主人 cookie 的值（由 owner_token 推導）
    by_email: bool = False
    by_link: bool = False
    by_device: bool = False
    logged_out: bool = False  # 這次連線按了「這台裝置不再記住」
    multi_user: bool = False
    errors: list[str] = field(default_factory=list)  # 設定有問題時不猜測、不降級，直接停下來

    @property
    def is_owner(self) -> bool:
        return self.by_email or self.by_link or self.by_device

    def setting(self, name: str) -> str:
        if self.multi_user and name in OWNER_ONLY_SETTINGS:
            return ""
        return raw_setting(name, self.errors)

    def is_owner_token(self, value: str) -> bool:
        return bool(self.owner_token) and hmac.compare_digest(value.strip().encode(), self.owner_token.encode())

    def owner_login(self, value: str) -> bool:
        """手動輸入 OWNER_TOKEN（網址參數被丟掉時用）：對了就當主人，這台裝置之後也會記住。"""
        if not self.is_owner_token(value):
            return False
        forget_guest()  # 同一個分頁前一位訪客輸入的 Key 不能留著：主人之後登出會切回那位訪客
        st.session_state["_owner_typed"] = self.device_value
        st.session_state.pop("_owner_logout", None)
        return True


def resolve() -> Auth:
    """讀取伺服器設定，判斷這次連線是不是主人、是不是多人模式。每次重跑呼叫一次。"""
    errors: list[str] = []
    owner_email = raw_setting("OWNER_EMAIL", errors).strip().lower()
    owner_token = raw_setting("OWNER_TOKEN", errors).strip()
    device_value = (
        hmac.new(owner_token.encode(), b"marathon-coach owner device", hashlib.sha256).hexdigest() if owner_token else ""
    )
    auth = Auth(owner_token, device_value, errors=errors)
    auth.logged_out = bool(st.session_state.get("_owner_logout"))
    auth.by_email = bool(owner_email) and viewer_email() == owner_email
    url_token = owner_token_in_url()
    # 網址帶錯的密語：延遲回應並算一次失敗。沒設 OWNER_TOKEN 時也一樣處理，外人無法從回應快慢判斷有沒有設
    if url_token and not auth.is_owner_token(url_token) and st.session_state.get("_owner_miss") != url_token:
        login_throttle().record_failure()
        time.sleep(FAILED_LOGIN_DELAY_S)
        st.session_state["_owner_miss"] = url_token
    link_ok = bool(url_token) and not login_throttle().locked() and auth.is_owner_token(url_token)
    auth.by_link = not auth.logged_out and (
        link_ok or (bool(device_value) and st.session_state.get("_owner_typed") == device_value)
    )
    auth.by_device = (
        not auth.logged_out and not auth.by_link and bool(device_value)
        and hmac.compare_digest(owner_cookie().encode(), device_value.encode())
    )
    multi_user_raw = raw_setting("MULTI_USER", errors).strip().lower()
    if multi_user_raw not in TRUE_VALUES + FALSE_VALUES:
        # 打錯字（例如 ture）若當成單人模式，伺服器上的 Key 會給所有訪客用：寧可停下來
        errors.append("`MULTI_USER` 的值無法辨識，請填 `true` 或 `false`。")
    password = raw_setting("APP_PASSWORD", errors)
    if password and not password.strip():
        errors.append("`APP_PASSWORD` 只有空白字元，等於沒有密碼。請填入密碼，或把這一行刪掉。")
    auth.multi_user = multi_user_raw in TRUE_VALUES and not auth.is_owner
    return auth


def remember_owner(auth: Auth, on: bool) -> None:
    """在瀏覽器寫入（或清除）主人 cookie；放在側邊欄，不佔主畫面版面。"""
    value, age = (auth.device_value, 400 * 24 * 3600) if on else ("", 0)
    script = ("<script>document.cookie = '" + OWNER_COOKIE + "=" + value + "; path=/; max-age=" + str(age)
              + "; SameSite=Lax' + (mcHttps() ? '; Secure' : '');</script>")
    # 這段在 iframe 裡執行，iframe 自己的網址不是 https:，要看外層頁面
    script = script.replace("<script>", "<script>function mcHttps() { try { return parent.location.protocol === 'https:'; } "
                            "catch (e) { return window.isSecureContext && location.hostname !== 'localhost'; } }")
    with st.sidebar:
        if hasattr(st, "iframe"):  # 新版 Streamlit；舊版的 components.html 之後會被移除
            st.iframe(script, height=1)
        else:
            components.html(script, height=0)


def sync_owner_cookie(auth: Auth) -> None:
    """寫入／清除主人 cookie。要在密碼頁之前，不然按「不再記住」後停在密碼頁就清不掉。"""
    if auth.by_link and owner_cookie() != auth.device_value:
        remember_owner(auth, True)
    elif auth.logged_out and owner_cookie():
        remember_owner(auth, False)


def stop_on_config_errors(auth: Auth) -> None:
    if auth.errors:
        st.title("🏃 Marathon Coach")
        for msg in auth.errors:
            st.error("設定錯誤：" + msg)
        st.stop()


def require_password(auth: Auth) -> None:
    """雲端版保護：secrets 設了 APP_PASSWORD 時，要先輸入密碼才能使用（本機不設就不會問）。"""
    password = auth.setting("APP_PASSWORD").strip()
    if not password or auth.is_owner or st.session_state.get("_authed"):
        return
    st.title("🏃 Marathon Coach")
    entered = st.text_input("密碼", type="password").strip()  # 忽略前後空白（手機輸入法常多帶空白）
    if entered and login_throttle().locked():
        st.error(TOO_MANY_ATTEMPTS)
        st.stop()
    if entered and hmac.compare_digest(entered.encode(), password.encode()):
        st.session_state["_authed"] = True
        st.rerun()
    if entered and auth.owner_login(entered):  # 主人輸入 OWNER_TOKEN 也可以進來，並記住這台裝置
        st.rerun()
    if entered:
        login_throttle().record_failure()
        time.sleep(FAILED_LOGIN_DELAY_S)
        st.error("密碼不正確")
    st.stop()


TOO_MANY_ATTEMPTS = "嘗試次數太多，請過幾分鐘再試。"


def weak_secret_warnings(auth: Auth) -> list[str]:
    """APP_PASSWORD／OWNER_TOKEN 太短時給主人的提醒。只在主人（或單人模式已登入）畫面顯示，不給訪客看。"""
    if auth.multi_user or not (auth.is_owner or st.session_state.get("_authed") or not auth.setting("APP_PASSWORD")):
        return []
    tips = []
    if auth.owner_token and len(auth.owner_token) < MIN_OWNER_TOKEN_LEN:
        tips.append(f"`OWNER_TOKEN` 只有 {len(auth.owner_token)} 個字元，容易被猜中。請到 Secrets 換成 "
                    f"{MIN_OWNER_TOKEN_LEN} 個字元以上的亂數（例如 `python -c \"import secrets; print(secrets.token_urlsafe(24))\"`）。")
    password = auth.setting("APP_PASSWORD").strip()
    if password and len(password) < MIN_PASSWORD_LEN:
        tips.append(f"`APP_PASSWORD` 只有 {len(password)} 個字元，容易被猜中。請換成 {MIN_PASSWORD_LEN} 個字元以上、"
                    "不是常用字的密碼（用密碼管理器產生最好）。")
    return tips


def local_today(auth: Auth) -> date:
    """雲端主機是 UTC，台灣早上 8 點前會被當成前一天；以 TIMEZONE 設定（預設台北）為準。"""
    try:
        return datetime.now(ZoneInfo(auth.setting("TIMEZONE") or "Asia/Taipei")).date()
    except (ZoneInfoNotFoundError, ValueError):
        return date.today()
