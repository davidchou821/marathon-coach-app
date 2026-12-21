@echo off
chcp 65001 >nul
REM Marathon Coach 一鍵啟動（Windows）
cd /d "%~dp0"

where py >nul 2>nul && (set PY=py -3) || (set PY=python)
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>nul
if errorlevel 1 (
  echo 找不到 Python 3.10 以上版本，請先安裝（見 docs\使用教學.md）
  pause
  exit /b 1
)

if not exist .venv (
  echo ▶ 第一次執行，建立虛擬環境…
  %PY% -m venv .venv
)
call .venv\Scripts\activate.bat
echo ▶ 檢查／安裝套件…
python -m pip install -q --upgrade pip
python -m pip install -q -r requirements.txt

if not exist .streamlit\secrets.toml if not exist .env if "%INTERVALS_API_KEY%"=="" (
  echo.
  echo ▶ 第一次使用：請輸入 intervals.icu 的資料（只會存在這台電腦的 .streamlit\secrets.toml）
  set "AID="
  set "KEY="
  set /p AID="  Athlete ID（i 開頭，例如 i123456）: "
  set /p KEY="  API Key: "
  if not exist .streamlit mkdir .streamlit
  REM 由 Python 從環境變數讀取並寫檔（兩個值都有填才寫），再把檔案權限限制為只有目前的使用者可讀寫
  call python -c "import json,os,pathlib,sys; a=os.environ.get('AID','').strip(); k=os.environ.get('KEY','').strip(); sys.exit(3) if not (a and k) else pathlib.Path('.streamlit/secrets.toml').write_text('INTERVALS_ATHLETE_ID = ' + json.dumps(a) + chr(10) + 'INTERVALS_API_KEY = ' + json.dumps(k) + chr(10), encoding='utf-8')"
  if errorlevel 3 (
    echo   沒有輸入 Athlete ID 或 API Key，先不儲存。重新執行即可再輸入一次；也可以直接啟動後選「模擬資料」。
  ) else (
    icacls .streamlit\secrets.toml /inheritance:r /grant:r "%USERNAME%:F" >nul 2>nul
    echo   已儲存。要更換 Key 時刪除 .streamlit\secrets.toml 後重新執行即可。
  )
)

echo ▶ 啟動中，瀏覽器會自動打開；要結束請按 Ctrl + C
REM 只在本機開放，同一個 Wi-Fi 的其他人連不進來
streamlit run app.py --server.address localhost --browser.gatherUsageStats false
