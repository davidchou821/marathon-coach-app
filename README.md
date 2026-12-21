# 🏃 Marathon Coach

[![tests](https://github.com/davidchou821/marathon-coach-app/actions/workflows/tests.yml/badge.svg)](https://github.com/davidchou821/marathon-coach-app/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

用你的跑步紀錄（Garmin、COROS、Polar… 經 [intervals.icu](https://intervals.icu) 同步）預測半馬／全馬成績、排出到比賽日的訓練計劃，並**隨著每次新的跑步資料自動調整課表、告訴你目標有沒有機會達成**。課表可以一鍵推送到手錶。

*A self-hosted marathon / half-marathon coach (Streamlit, Traditional Chinese UI). It reads your runs from intervals.icu, predicts race times with Daniels' VDOT, builds a periodised plan, adapts it week by week to what you actually ran, and estimates the odds of hitting your goal. Fork it and run it with your own API key — no account, no backend, no tracking.*

![訓練計劃分頁：目標達成預測](assets/screenshot.png)

## 功能

- **成績預測**：從逐秒資料找出最佳努力，以 Daniels VDOT 推算半馬／全馬成績，並依訓練量做耐力修正；另有心率推估 VDOT。
- **訓練計劃**：依比賽日期、目標與你的跑步習慣，排出基礎 → 強化 → 巔峰 → 減量的每週課表與配速。
- **不比賽也能用**：目標可以改成提高 VO2max、5K／10K 成績、基礎耐力或維持健康，課表與進度評估跟著目標調整。
- **自動調整**：每週依上一週實際跑的量調整之後的課表（少跑不補、中斷後降量回歸、跑得多就跟上），疲勞偏高時把品質課改成輕鬆跑。
- **目標達成預測**：比賽日預估成績、達標機率、目前進度是超前還是落後，以及可以做什麼。
- **推送到手錶**：課表推到 intervals.icu 行事曆，再同步到 Garmin 等手錶；也可匯出 `.ics`／CSV。
- **不用 Key 也能試**：左側選「模擬資料（試用）」就能看到完整介面。

## 文件

| 我想… | 看這份 |
|---|---|
| 在自己電腦上用（不會寫程式也可以） | [docs/使用教學.md](docs/使用教學.md) |
| 放到雲端、用手機打開，或給朋友試用 | [docs/雲端部署.md](docs/雲端部署.md) |
| 朋友給了我一個試用網址 | [docs/朋友試用.md](docs/朋友試用.md) |
| 了解 Key 存在哪、Fork 與部署的安全注意事項 | [SECURITY.md](SECURITY.md) |
| 改程式、送 PR | [CONTRIBUTING.md](CONTRIBUTING.md) |
| 看每一版改了什麼 | [CHANGELOG.md](CHANGELOG.md)、[Releases](https://github.com/davidchou821/marathon-coach-app/releases) |
| 看當初的研究與設計決策 | [docs/PLAN.md](docs/PLAN.md) |

## Fork 來用

1. 按右上角 **Fork**，把 repo 複製到自己的帳號。
2. 到 [intervals.icu](https://intervals.icu) 註冊、連結手錶，在 **Settings → Developer Settings** 取得 Athlete ID 與 API Key。
3. 本機執行（見下方「快速開始」），或照 [docs/雲端部署.md](docs/雲端部署.md) 部署到 Streamlit Community Cloud（免費）。
4. **Key 只放在 `.streamlit/secrets.toml`、`.env` 或 Streamlit 的 Secrets，不要提交到 git。** 部署到雲端一定要設 `APP_PASSWORD` 或限制觀看者——公開 repo 部署的 App 預設任何人都能打開。完整清單見 [SECURITY.md](SECURITY.md)。

## 快速開始

```bash
./start.sh        # macOS / Linux（Windows 雙擊 start.bat）
```

第一次執行會自動建立環境、安裝套件，並詢問 intervals.icu 的 Athlete ID 與 API Key（只存在本機 `.streamlit/secrets.toml`）。網頁只在本機開放（localhost）。

## 手動安裝（開發用）

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

## 設定 intervals.icu

1. 在 intervals.icu 的 **Settings → Developer Settings** 產生 API Key。
2. 建立本機設定檔 `.streamlit/secrets.toml`（已列在 `.gitignore`，不會被提交）：

```bash
cp .streamlit/secrets.toml.example .streamlit/secrets.toml
open -e .streamlit/secrets.toml   # macOS 用文字編輯打開，填入 Key 與 Athlete ID
chmod 600 .streamlit/secrets.toml
```

```toml
INTERVALS_API_KEY = "你的_api_key"
INTERVALS_ATHLETE_ID = "i123456"   # intervals.icu 網址中 i 開頭的那串
```

選填 `HR_MAX`、`HR_REST`（最大／靜止心率）作為進階設定的預設值。若要與 RQ 跑力比較，請填 RQ 設定的最大心率與站姿安靜心率。

> 🔒 這兩個值等同你 intervals.icu 帳號的讀寫權限，不要提交到 git、不要貼在 issue 或截圖裡。詳見 [SECURITY.md](SECURITY.md)。

也可以把同樣的設定寫在專案根目錄的 `.env`（`cp .env.example .env` 後編輯，已列在 `.gitignore`），或用環境變數 `INTERVALS_API_KEY` / `INTERVALS_ATHLETE_ID`（優先順序：環境變數 > `.env` > `secrets.toml`），或直接在網頁左側欄輸入（不會被儲存）。

## 執行

```bash
streamlit run app.py --server.address localhost
```

`--server.address localhost` 讓網頁只在這台電腦開放；不加的話，Streamlit 預設會讓同一個區域網路（Wi-Fi）上的其他裝置也連得進來。

瀏覽器開啟 http://localhost:8501 。沒有 API Key 時可選「模擬資料（試用）」。

網頁上的設定（比賽距離／日期、半馬與全馬各自的目標時間、心率、VDOT 來源、跑步日、長跑日等）會自動存在 `user_settings.json`（已列在 `.gitignore`），下次啟動自動帶入。

逐秒資料會快取在 `~/.cache/marathon-coach/streams/`（可用 `MARATHON_COACH_CACHE` 變更），重開後只需重新抓取活動清單。

## 預測方法

| 步驟 | 說明 |
|---|---|
| 最佳努力偵測 | 從近 16 週每次戶外跑的逐秒資料，找出 3K / 5K / 10K / 15K / 半馬最佳區段 |
| 全力判定 | 區段平均心率 ≥ 最大心率 85%（可調）才算全力，排除輕鬆跑 |
| 目前 VDOT | 近 8 週（可調）有效努力中最高的 VDOT |
| VO2max（手錶） | 手錶估計的最大攝氧量，從 intervals.icu 的健康資料讀取，並顯示相對 4 週前的變化；只供參考，不影響預測 |
| 半馬 | VDOT 推算；近 8 週最長跑 < 16 km 時加上耐力修正（每少 1 km +1%，上限 5%） |
| 全馬 | VDOT 推算；若 Tanda 訓練量模型慢 3% 以上，取兩者中間值並提示耐力不足 |
| 目標評估 | 依 VDOT 趨勢推估比賽日成績與達標機率（很有機會／有機會／有挑戰／機會不大／難以達成）；機率低時建議較實際的目標 |

> 最準確的做法是近期有一場 5K／10K／半馬比賽或全力測驗；只有節奏跑時 VDOT 會偏保守。

## 訓練計劃

「🗓️ 訓練計劃」分頁會依比賽日期、目標時間與目前 VDOT 產生到比賽日為止的每週課表：

| 項目 | 規則（經驗法則，集中在 `marathon_coach/plan.py` 上方可調整） |
|---|---|
| 個人化 | 分析近 12 週（只算已完成的週）：跑量趨勢、每週跑幾次、常跑星期、長跑日、近 4 週最長跑。跑量上升中時，從最近 2 週的水準接續；跑步日與長跑日預設為你的習慣，可自行調整 |
| 週期 | 基礎期（≤ 6 週，輕鬆跑 + 加速跑）→ 強化期（T 閾值跑、I 間歇）→ 巔峰期（比賽配速長跑、全馬加 M 配速跑）→ 減量期（半馬 1–2 週、全馬 2–3 週） |
| 跑量 | 從近期水準開始（見個人化），每週 +10%（低跑量時最多 +2.5 km），每 4 週一次減量週（−20%）；巔峰跑量依目標成績與訓練天數決定 |
| 長跑 | 每週 +1.5 km（半馬）/ +2 km（全馬），不超過週跑量 50% 與 3 小時；目標最長半馬 18–20 km、全馬 32 km |
| 品質課 | Daniels 上限：T ≤ 週跑量 10%、I ≤ 8%、M ≤ 15%；每週訓練 5 天以上才排第二堂品質課 |
| 配速 | 依**目前** VDOT（Daniels 原則），VDOT 進步後重新整理頁面即自動更新 |
| 固定計劃 | 按「固定計劃」記住起始日期、起始週跑量與長跑；之後週數、階段、跑量不再每天重算（配速仍隨 VDOT 更新）。每一週結束時會把當週的計劃存下來，之後再改跑量上限、目標或跑步天數，只影響還沒結束的週。「取消固定」可回到每天重新計算 |
| 自動調整 | 固定計劃後，每堂課對照實際跑步標上 ✅ 完成／🟡 部分／❌ 未跑；每週依上一週的實際結果自動調整之後的課表並列出調整紀錄：上週 < 80% 下週不加量、單週 < 40%（中斷）先降量回歸、連續兩週 < 70% 以實際量 +10% 重新起算、長跑沒跑完維持距離、連續兩週 ≥ 110% 往上跟（單週最多 +10%）、TSB < −30 或靜止心率偏高時近兩天的品質課改輕鬆跑。已經結束的週不會被改寫。可在「計劃設定」關閉，改成只提建議（規則相同）、按「套用」才調整 |
| 目標達成預測 | 每次有新資料就重新估計：VDOT 實際趨勢＋計劃執行率 → 比賽日 VDOT、預估完賽時間與可能範圍、達標機率、目前進度（超前／符合／落後）、影響因素與可以做什麼；附 VDOT 走勢與預估圖 |
| 評估 | 目標達成預測、每週增幅、長跑佔比、品質課量、巔峰跑量、最長跑、減量 |
| 比賽後回顧 | 比賽日過後顯示整份計劃的回顧：比賽當天的紀錄與目標的差距、執行率、完成的課數、每週計劃與實際跑量、每堂課的完成狀態；設定下一場比賽前都看得到 |
| 匯出 | `.ics` 行事曆（Google 日曆、Apple 行事曆）與 CSV |

### 非比賽目標

左側「目標設定」的「目標類型」可以不選比賽。這時不填比賽日，改填「計劃結束日」：課表排到那一週為止，沒有減量與比賽週，到期後填新的結束日就開始下一期。跑量遞增、減量週、長跑上限、固定計劃、自動調整、挪課與推送都沿用上表的規則。

| 目標 | 課表 | 「訓練計劃」分頁上方的目標進度 |
|---|---|---|
| 提高 VO2max | 前 1–2 週打底，之後每週一堂 I 配速間歇（1 km／800 m／1.2 km 輪替）；每週跑 5 天以上再加一堂較短的閾值跑。週跑量最多約 +20% | 手錶的 VO2max（沒有時用 VDOT 估計）、目標（預設目前值 +2）、依近 8 週趨勢推估的結束日數值 |
| 5K／10K 成績 | 基礎 → 強化（閾值為主）→ 巔峰（間歇為主）；只排得下一堂品質課時隔週輪替。建議最高週跑量 5K 40 km、10K 50 km | 目前 VDOT 換算的成績、目標所需 VDOT、依趨勢推估的結束日成績 |
| 基礎耐力 | 全部輕鬆跑＋加速跑，逐週加到目標週跑量（預設目前的 1.5 倍、至少 30 km） | 近 4 週平均週跑量、近 8 週最長跑、計劃執行率 |
| 維持健康 | 週跑量固定、全部輕鬆強度，沒有減量週與測驗 | 每週跑步時間（對照 WHO 建議的 150 分鐘）、每週次數、靜止心率（近 7 天對比近 30 天）、TSB |

> 目標進度是依經驗法則的估計，不是保證；「維持健康」只是訓練上的參考，不是醫療評估。

## 賽事配速

「🏁 賽事配速」分頁把完賽時間分配到每一公里（計算在 `marathon_coach/pacing.py`）：

| 項目 | 說明 |
|---|---|
| 完賽時間 | 左側設定的目標時間、目前預測，或自訂（皆為涼爽天氣下的成績） |
| 天氣調整 | 輸入比賽日氣溫與相對濕度，算出露點，依「氣溫＋露點」經驗表（Hadley）放慢完賽時間（例如 20 °C／80% 約 +2%、28 °C／85% 約 +6%）；酷熱時提醒不要追成績。氣溫與濕度會存在設定裡 |
| 賽道爬升 | 輸入總爬升與總下降（大會高度圖、GPX 或往年跑者的紀錄），依坡度換算：爬升每公尺約多花平地配速的 0.25%（坡度 1% 約慢 2.5%，Daniels），緩下坡賺回一半，例如 3:45 的全馬、爬升／下降各 100 m 約 +40 秒；時間平均分攤到全程。每公里爬升 7 m 以上的賽道，策略建議會更保守 |
| 策略建議 | 預設「依我的資料建議」：看目標比預測快多少、近 8 週最長跑與週跑量、訓練量模型（Tanda）是否落後 VDOT、近期 60 分鐘以上長跑的心率漂移（有氧脫鉤，5% 以內為佳），以及天氣，計算後段掉速的風險，選出負分段／保守起跑＋負分段／保守起跑（放慢幅度隨風險加大），並列出每項理由；風險很高時建議放寬完賽時間 |
| 策略 | 也可以自選平均配速、保守起跑、負分段、兩者合併，或自訂比例；放慢的時間由之後的路段補回，總時間不變 |
| 手錶配速 | 手錶量到的距離通常比官方多 0.5–1%（沒辦法每個彎都切內線），另外算出手錶上應該看到的配速 |
| 輸出 | 配速走勢圖、每 5 km／半程／終點的檢查點、每公里分段與累計時間，可下載 CSV 做成配速手環 |

## 裝備（跑鞋里程）

「👟 裝備」分頁記錄每次跑步穿哪雙鞋、每雙鞋累計跑了多少公里（計算在 `marathon_coach/gear.py`）：

| 項目 | 說明 |
|---|---|
| 鞋子 | 新增跑鞋並填入開始記錄前已跑的里程；可以改名、修正里程、設為已退役或刪除 |
| 這次穿哪雙 | 列出近 30 天的跑步，選鞋子就自動存檔，里程馬上累計；記錯可以改選或取消 |
| 里程提醒 | 每雙鞋的累計里程與進度條；超過 500 km 提醒留意緩震，超過 800 km 建議換新 |
| 各雙鞋的紀錄 | 近 60 天每雙鞋的次數、距離、平均配速與平均心率 |
| 儲存 | 和其他設定存在一起（自己的 intervals.icu 或本機）；超過 60 天的紀錄結算進鞋子的里程 |

## 部署到 Streamlit Community Cloud（手機可用）

完整步驟見 [docs/雲端部署.md](docs/雲端部署.md)。重點：

- 部署你自己 Fork 的那一份，Branch 選 `main`。
- **Advanced settings → Secrets** 填 `INTERVALS_ATHLETE_ID`、`INTERVALS_API_KEY`、`APP_PASSWORD`、`TIMEZONE = "Asia/Taipei"`（選填 `HR_MAX`、`HR_REST`）。
- **公開 repo 部署的 App 預設任何人都能打開**：一定要設 `APP_PASSWORD`，或在 Share 設成只有指定的人可以看。部署後用無痕視窗確認看不到你的資料。
- 要給少數朋友短期試用，可另外部署一個 `MULTI_USER = true` 的 App（不放你的 Key，每個人輸入自己的）；不適合當公開服務經營，原因見 [SECURITY.md](SECURITY.md)。
- 有設定 Key 時，網頁上的設定（含固定的計劃與已結束週的課表）會存在 intervals.icu 行事曆 2020/1/1 的一則備註，電腦與手機共用；兩邊同時開著時只會寫回各自改過的項目，不同項目不會互相蓋掉；同一個項目（例如跑鞋紀錄或固定的計劃）兩邊都改時，後存的會取代先存的。不想同步可設 `SETTINGS_STORE = "local"`。
- Streamlit Cloud 的磁碟不會保留：部署新版或 App 休眠後第一次打開，要重新下載逐秒資料（有進度條），之後就會快。

### 設定項目一覽

| 名稱 | 說明 |
|---|---|
| `INTERVALS_API_KEY`、`INTERVALS_ATHLETE_ID` | intervals.icu 個人 API Key 與 Athlete ID（**機密**） |
| `HR_MAX`、`HR_REST` | 最大／靜止心率的預設值（選填） |
| `TIMEZONE` | 時區，預設 `Asia/Taipei`；雲端主機是 UTC，建議填 |
| `APP_PASSWORD` | 打開網頁要先輸入的密碼（**機密**；雲端部署請務必設定） |
| `MULTI_USER` | `true` 時每個人輸入自己的 Key，伺服器上的 Key 不給訪客用 |
| `OWNER_EMAIL`／`OWNER_TOKEN` | 多人模式下讓主人免輸入密碼與 Key（`OWNER_TOKEN` 是**機密**，等同密碼） |
| `SETTINGS_STORE` | `local` 時設定只存本機，不同步到 intervals.icu |
| `MARATHON_COACH_CACHE`、`MARATHON_COACH_SETTINGS` | 逐秒資料快取資料夾、設定檔路徑（選填） |

## 安全與隱私

- 沒有後端、沒有帳號系統；本程式自己不做任何追蹤，只連線到 intervals.icu，Streamlit 框架內建的使用統計也已關閉。
- API Key 只存在你自己的電腦或你自己的 Streamlit Secrets，不會進 git。
- 發現安全問題請用 GitHub 的 **Security → Report a vulnerability** 私下回報，不要開公開 issue。
- 完整說明（Key 外洩怎麼辦、各種部署模式誰看得到什麼、已知限制）：[SECURITY.md](SECURITY.md)。

## 測試

```bash
python -m pytest -q
```

全部測試使用模擬資料，不需要 API Key、不連網。

## 免責聲明

- 預測與訓練計劃依公開的訓練原則與經驗法則計算，**僅供參考，不是醫療或專業教練建議**。身體不適請停止訓練並諮詢專業人員；依本程式訓練的風險由使用者自行承擔。
- 本專案是個人的開源作品，與 Garmin、intervals.icu、Runna、RunningQuotient（RQ）、Streamlit、Jack Daniels 博士或 VDOT O2／The Run SMART Project **沒有任何關係，也未獲其背書**。文中提到的名稱與商標屬於各自的所有人；「VDOT」指 Daniels 與 Gilbert 發表的公式，本專案依公開公式自行實作。
- 使用 intervals.icu API 即受其 [API Terms and Conditions](https://forum.intervals.icu/t/intervals-icu-api-terms-and-conditions/114087) 與請求次數限制約束。intervals.icu 建議給多人使用的 App 改用 OAuth；本專案用的是個人 API Key，多人模式只供少數朋友試用，不適合經營公開服務。
- **Garmin 資料的標示**：依 intervals.icu 條款與 Garmin 的品牌規範，資料來自 Garmin 裝置時，頁面標題下方會自動顯示「資料來源：Garmin 〈型號〉」，匯出的檔案也會帶上。Fork 之後請保留這段標示。
- **Garmin 資料之後可能無法取得**：intervals.icu 於 2026 年 10 月公告，因 Garmin 條款更新，可能停止透過 API 提供 Garmin 裝置的資料。屆時 Garmin 使用者會讀不到新的跑步紀錄。以上三點的原文與細節見 [SECURITY.md](SECURITY.md) 的「第三方條款」。

## 授權

[MIT License](LICENSE)。歡迎 Fork、修改、再散布，請保留授權聲明。
