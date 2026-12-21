#!/usr/bin/env bash
# Marathon Coach（macOS）：在 Finder 雙擊這個檔案即可啟動
# 可以把它拖到 Dock，或按住 ⌘ + Option 拖到桌面建立替身
cd "$(dirname "$0")"

# 啟動前自動從你 clone 的來源（git remote）更新到最新版。這代表你信任那個 repo 之後推送的程式碼；
# 不想自動更新，把這個檔案裡的 AUTO_UPDATE 改成 0，或設環境變數 MARATHON_COACH_NO_UPDATE=1
AUTO_UPDATE=1
if [ "$AUTO_UPDATE" = 1 ] && [ -z "${MARATHON_COACH_NO_UPDATE:-}" ] && [ -d .git ] && command -v git >/dev/null 2>&1; then
  echo "▶ 檢查更新…"
  git pull --ff-only -q || echo "  （更新失敗，先用目前版本啟動）"
fi

chmod +x start.sh 2>/dev/null
./start.sh

echo
read -r -p "已結束，按 Enter 關閉視窗" _
