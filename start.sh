#!/usr/bin/env bash
# Marathon Coach 一鍵啟動（macOS / Linux）
# 第一次執行：建立 Python 虛擬環境、安裝套件、詢問 intervals.icu 的 Athlete ID 與 API Key（只存在這台電腦）
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
if ! command -v "$PY" >/dev/null 2>&1; then
  echo "找不到 python3，請先安裝 Python 3.10 以上版本（見 docs/使用教學.md）"
  exit 1
fi
if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "Python 版本太舊（目前 $("$PY" --version)），請安裝 3.10 以上版本"
  exit 1
fi

if [ ! -d .venv ]; then
  echo "▶ 第一次執行，建立虛擬環境…"
  "$PY" -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
echo "▶ 檢查／安裝套件…"
python -m pip install -q --upgrade pip
python -m pip install -q -r requirements.txt

SECRETS=.streamlit/secrets.toml
if [ ! -f "$SECRETS" ] && [ ! -f .env ] && [ -z "${INTERVALS_API_KEY:-}" ]; then
  echo
  echo "▶ 第一次使用：請輸入 intervals.icu 的資料（只會存在這台電腦的 $SECRETS）"
  read -r -p "  Athlete ID（i 開頭，例如 i123456）: " AID
  read -r -s -p "  API Key（輸入時不會顯示）: " KEY
  echo
  if [ -z "${AID// /}" ] || [ -z "${KEY// /}" ]; then
    echo "  沒有輸入 Athlete ID 或 API Key，先不儲存。重新執行即可再輸入一次；也可以直接啟動後選「模擬資料」。"
  else
    mkdir -p .streamlit
    # 以環境變數（不是命令列參數）傳給 Python，避免 Key 出現在其他使用者看得到的行程清單（ps）裡
    ( umask 077; MC_AID="$AID" MC_KEY="$KEY" python - > "$SECRETS" <<'PY'
import json, os
aid, key = (os.environ[k].strip() for k in ("MC_AID", "MC_KEY"))
print(f"INTERVALS_ATHLETE_ID = {json.dumps(aid)}")
print(f"INTERVALS_API_KEY = {json.dumps(key)}")
print("# 選填：心率設定預設值")
print("# HR_MAX = 180")
print("# HR_REST = 60")
PY
    )
    echo "  已儲存。要更換 Key 時刪除 $SECRETS 後重新執行即可。"
  fi
fi

# 結束時（Ctrl + C）把瀏覽器裡 Marathon Coach 的分頁關掉（只限 macOS；其他分頁不受影響）
close_app_tabs() {
  [ "$(uname)" = "Darwin" ] && command -v osascript >/dev/null 2>&1 || return 0
  for browser in "Google Chrome" "Brave Browser" "Microsoft Edge"; do
    # 只處理正在執行的瀏覽器（AppleScript 提到沒安裝的 App 會跳出「選擇應用程式」視窗）
    pgrep -x "$browser" >/dev/null 2>&1 || continue
    osascript >/dev/null 2>&1 <<OSA || true
tell application "$browser"
  repeat with w in windows
    set n to count of tabs of w
    repeat with i from n to 1 by -1
      if (URL of tab i of w) starts with "http://localhost:85" then close tab i of w
    end repeat
  end repeat
end tell
OSA
  done
}
trap close_app_tabs EXIT

echo "▶ 啟動中，瀏覽器會自動打開；要結束請按 Ctrl + C（會一併關掉這個網頁分頁）"
# 只在本機開放，同一個 Wi-Fi 的其他人連不進來
streamlit run app.py --server.address localhost --browser.gatherUsageStats false || true
