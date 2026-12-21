# 參與貢獻

歡迎 Fork 回去改成自己要的樣子，也歡迎開 issue 或 PR。

## 開發環境

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python -m pytest -q          # 全部測試都用模擬資料，不需要 API Key、不連網
streamlit run app.py         # 左側選「模擬資料（試用）」就能看到完整介面
```

## 程式結構

| 檔案 | 內容 |
|---|---|
| `app.py` | 每次重跑的流程：登入 → 還原設定 → 側邊欄 → 載入資料 → 決定 VDOT → 四個分頁 |
| `marathon_coach/ui/auth.py` | 伺服器設定、主人辨識、密碼頁（每次重跑產生一個 `Auth`） |
| `marathon_coach/ui/prefs.py` | 使用者設定的驗證、還原與儲存 |
| `marathon_coach/ui/sidebar.py` | 側邊欄，回傳使用者的選擇 |
| `marathon_coach/ui/data.py` | 載入與分析資料（`st.cache_data` 快取） |
| `marathon_coach/ui/context.py` | `Ctx`：這次重跑的共用資料，明確傳給各個畫面函式 |
| `marathon_coach/ui/prediction.py` | 「成績預測」分頁 |
| `marathon_coach/ui/plan_view.py`、`plan_anchor.py`、`push.py` | 「訓練計劃」分頁、固定計劃與跑步日變更、推送到 intervals.icu |
| `marathon_coach/vdot.py`、`predict.py`、`tanda.py` | Daniels VDOT、完賽預測、Tanda 訓練量模型 |
| `marathon_coach/plan.py` | 訓練計劃產生器（規則與參數集中在檔案上方） |
| `marathon_coach/adapt.py` | 課表與實際跑步比對、自動調整、單堂課回饋 |
| `marathon_coach/outlook.py` | 目標達成預測（比賽日成績與達標機率） |
| `marathon_coach/analysis.py`、`efforts.py` | 活動整理、最佳努力、心率推估 VDOT |
| `marathon_coach/intervals.py`、`settings.py` | intervals.icu API 客戶端、設定儲存 |
| `marathon_coach/demo.py` | 模擬資料 |

純邏輯都放在 `marathon_coach/`（不依賴 Streamlit），改動請附測試。只有 `marathon_coach/ui/` 可以 import Streamlit。

`ui/` 的模組只會被 import 一次，但 `app.py` 每次互動都會重跑，而且同一個伺服器同時服務很多人：**不要把「這次連線」的狀態放在模組層級的變數裡**（例如是不是主人、今天的日期、載入的資料），一律由 `app.py` 算好後以參數（`Auth`、`Ctx`）傳進去。

## PR 注意事項

- **不要提交任何機密或個人資料**：API Key、`.streamlit/secrets.toml`、`.env`、`user_settings.json`、FIT/GPX 檔、含真實資料的截圖。測試與範例一律用假資料（`i123456`、`your_api_key_here`）。
- 訓練規則多半是經驗法則。調整門檻或公式時，請在 PR 說明依據（文獻、教練原則或回測結果）。
- 介面文字以繁體中文為主。
- 安全性問題請不要開公開 issue，見 [SECURITY.md](SECURITY.md)。

## 發版流程（維護者）

每次發版都照這份清單走，前一步沒過就不進下一步。

### 1. 發版前檢查（本機）

```bash
pip install -e ".[dev]"
python -m pytest -q                                   # 功能測試
ruff check .                                          # lint ＋ 安全規則
bandit -q -r app.py marathon_coach                    # 靜態安全分析
pip-audit -r requirements.txt                         # 相依套件已知弱點
git status --short                                    # 確認沒有不該提交的檔案
```

改到相依套件的版本下限時，另外用最低版本跑一次：

```bash
python -m venv /tmp/min && /tmp/min/bin/pip install -r requirements.txt -c constraints-min.txt pytest
/tmp/min/bin/python -m pytest -q
```

### 2. 人工確認

- [ ] 這一版改到登入、Key 處理、快取或部署方式 → `SECURITY.md`、`docs/雲端部署.md` 已同步更新。
- [ ] 新增的相依套件授權與 MIT 相容（MIT／BSD／Apache-2.0 等寬鬆授權）。
- [ ] 新增的圖片、文字不是從別處複製來的，或已註明來源與授權。
- [ ] 範例、測試、截圖裡沒有真實的 Key、Athlete ID 或個人訓練資料。
- [ ] 用「模擬資料」實際開一次網頁，四個分頁都能正常顯示。

### 3. 版號與更新紀錄

- `marathon_coach/__init__.py` 的 `__version__`、`pyproject.toml` 的 `version`、`CHANGELOG.md` 最上方新增 `## vX.Y.Z — 日期`，三者一致（測試會檢查）。
- 版號規則（[語意化版本](https://semver.org/lang/zh-TW/)）：修 bug 或安全修正加修訂號（1.0.**1**）、新功能加次版號（1.**1**.0）、不相容的改動（設定格式、Secrets 名稱改變）加主版號。
- 安全修正要在 `CHANGELOG.md` 的「安全」段落寫明影響範圍，讓 Fork 的人知道要不要更新。

### 4. 發布

1. commit 並推到 `main`，等 GitHub Actions 的 `tests` **全部通過**（三個 Python 版本、最低相依版本、lint／bandit／pip-audit）。
2. 到 **Actions → release → Run workflow**（分支選 `main`）。它會再跑一次全部檢查、建立 `vX.Y.Z` 的 tag，並用 `CHANGELOG.md` 那一段建立 GitHub Release。同一個版號不會被覆蓋；已發布的 tag 不要移動或刪除，有問題就發下一個修訂版。

### 5. 發布後

- [ ] Releases 頁面出現新版本，說明內容正確。
- [ ] 已部署的 App 頁尾顯示新的版號。
- [ ] 用無痕視窗打開已部署的 App，確認仍然需要密碼／登入。
