"""所有測試共用的設定。"""

import os
import time

# App 的「今天」以 TIMEZONE（預設台北）為準（見 marathon_coach/ui/auth.py 的 local_today），
# 測試則用 date.today()（跑測試那台電腦的時區）。GitHub Actions 是 UTC：台灣早上 8 點前兩邊會差一天，
# 剛好跨週一時，和「本週」有關的測試就會失敗。讓測試程序用同一個時區，在哪裡跑結果都一樣。
os.environ["TZ"] = "Asia/Taipei"
if hasattr(time, "tzset"):  # Windows 沒有 tzset，會沿用系統時區
    time.tzset()

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_login_throttle():
    """登入失敗次數是整個伺服器共用的（st.cache_resource）：每個測試從零開始，不會被別的測試輸錯的次數鎖住。"""
    from marathon_coach.ui import auth

    auth.login_throttle.clear()
    yield
    auth.login_throttle.clear()
