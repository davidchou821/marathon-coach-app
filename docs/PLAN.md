# Marathon Coach 規劃書

> 版本：v0.1（2026-10-03）
> 目標：根據 Garmin Connect 的訓練資料**推算馬拉松完賽成績**，並依使用者設定的**比賽日期**與**完賽目標**，產生並持續調整賽前訓練計劃。

---

## 0. 摘要（TL;DR）

| 議題 | 結論 |
|---|---|
| 官方 API | Garmin Connect Developer Program（Health / Activity / Training API）**只開放給法人並需審核**，個人應用會被拒；且 2026 年已**暫停受理新申請**。個人專案無法依賴。 |
| 最穩定的資料來源 | ① 使用者上傳 **FIT 檔**／Garmin「匯出您的資料」ZIP（官方、零風險）② **intervals.icu** 免費 API（Garmin 官方合作夥伴，可自動同步 Garmin，提供個人 API Key）。 |
| 非官方直連 | `python-garminconnect` 0.3.x（模擬 Garmin Android App 的 SSO，支援 MFA）目前可用，但 2026/03 Garmin 改版認證時曾整批失效（`garth` 因此停止維護）。列為**可選、僅限自架個人使用**的轉接器。 |
| 成績預測 | **Daniels VDOT 為核心**，Tanda 訓練量模型修正耐力不足的偏差，Garmin 預測僅作對照；再做氣溫／爬升修正，輸出**區間**而非單一數字。 |
| 訓練計劃 | 以 Daniels VDOT 配速區間 + 週期化（基礎→強化→巔峰→減量）生成；以 CTL/ATL/TSB、ACWR、單調度、HRV 準備度評估並每週自動調整。 |

---

## 決策紀錄

| 日期 | 決策 |
|---|---|
| 2026-10-03 | 資料來源採用 **intervals.icu API**（個人 API Key，以環境變數 `INTERVALS_API_KEY` / `INTERVALS_ATHLETE_ID` 設定，不寫進程式碼或版控）。FIT 匯入為備援；Garmin 非官方直連暫不實作。 |
| 2026-10-03 | 只給自己使用；介面先用 **Streamlit**；預測需同時支援**半馬與全馬**（半馬不適用 Tanda，改以最長跑做耐力修正）。 |
| 2026-10-03 | 新增心率推估 VDOT（%HRR ≈ %VO2R，類似 RQ 跑力），與全力區段 VDOT 並列，預測可選擇來源。 |
| 2026-10-03 | Phase 2 訓練計劃：規則式產生器（週期化 + Daniels 配速與品質課上限），含計劃評估與 .ics / CSV 匯出；推送到 intervals.icu 行事曆（同步至 Garmin 手錶）列為下一步。 |
| 2026-10-09 | 支援**每週 3 天**的訓練排法；3–4 天制每週 1 堂品質課，以閾值跑為主（理由見 4.2）。 |
| 2026-10-09 | 心率推估 VDOT 預設改用**活動摘要**（Garmin 移動配速與平均心率，與 RQ 輸入相同），逐秒資料版本保留為選項；以 5K 全力測驗結果決定最終採用哪一種。 |
| 2026-10-09 | 計劃可排入 **5K 全力測驗**校正 VDOT 與心率設定；課表可推送到 intervals.icu 行事曆並同步至 Garmin 手錶。 |
| 2026-11-15 | 依 intervals.icu API 條款 1.1 與 Garmin API Brand Guidelines，資料來自 Garmin 裝置時在標題下方標示「Garmin 〈型號〉」（`analysis.garmin_devices`）；多人模式定位為少數朋友短期試用（官方建議多人 App 用 OAuth）。 |
| 2026-11-14 | 課表改為**自動調整**（每週依上一週實際執行結果調整之後的週，已過去的週不改寫；可關閉回到「只提建議」）；目標可行性改為**目標達成預測**（VDOT 趨勢＋執行率 → 比賽日成績、達標機率，見 `marathon_coach/outlook.py`）。 |
| 2026-10-03 | 預測與配速核心採用 **Daniels VDOT**。不做七模型集成，改為「VDOT 為主 + Tanda 訓練量修正 + Garmin 預測對照」（見 2.4）。 |

---

## 1. 資料來源研究

### 1.1 官方 Garmin Connect Developer Program

- 包含 **Health API**（每日睡眠、步數、心率、壓力、HRV…）、**Activity API**（活動摘要與原始 FIT 檔）、**Training API**（推送課表到手錶）、Courses API。
- 採用 push/ping 架構（Garmin 主動回呼你的伺服器），OAuth 授權使用者帳號。
- **限制**：
  - 申請者須為法人（公司、大學、醫院、研究機構），個人用途會被拒絕。
  - 需人工審核；部分指標（如 beat-to-beat 間隔）商業使用需授權費。
  - 2026 年 Garmin 已**暫停接受新申請**，既有整合不受影響。
- **結論**：若日後成立公司、要上架商業服務才考慮；MVP 不依賴。

### 1.2 帳號完整匯出（Garmin「匯出您的資料」/ GDPR Export）

- 路徑：Garmin 帳戶管理中心 → 資料管理 → 匯出您的資料。Garmin 會寄送下載連結（可能需等待數小時到數天）。
- 內容為一個大 ZIP，主要結構（實際檔名需以使用者匯出檔實測確認）：

| 資料夾 | 內容 | 本專案用途 |
|---|---|---|
| `DI_CONNECT/DI-Connect-Fitness/` | `*_summarizedActivities.json`：所有活動摘要（距離、時間、平均/最大心率、配速、爬升、訓練效果、訓練負荷…） | 歷史訓練量、最佳成績 |
| `DI_CONNECT/DI-Connect-Uploaded-Files/` | 內含多個 ZIP，裡面是每次活動的**原始 FIT 檔** | 逐秒資料，計算最佳區段、心率漂移 |
| `DI_CONNECT/DI-Connect-Metrics/` | 最大攝氧量（VO2max）歷史、比賽預測、訓練狀態等 | 對照基準 |
| `DI_CONNECT/DI-Connect-Wellness/` | 睡眠、靜止心率、身體能量、HRV 等每日資料 | 恢復/準備度 |
| `DI_CONNECT/DI-Connect-User/` | 個人資料、心率區間、裝置設定 | 心率區間、最大心率 |

- **優點**：官方、完整、一次取得全部歷史。**缺點**：手動、非即時，適合「初次匯入」。

### 1.3 單筆活動匯出

Garmin Connect 網頁版每筆活動可匯出：

| 格式 | 說明 |
|---|---|
| **FIT（原始檔）** | 二進位、資訊最完整。訊息類型：`file_id`、`session`（整場摘要）、`lap`（分段）、`record`（逐秒：時間、經緯度、海拔、心率、步頻、速度、功率、溫度）、`hrv`（R-R 間隔，需開啟記錄）、`event`、`device_info`。Python 可用 `fitdecode` / `fitparse` 解析，Garmin 也提供官方 FIT SDK。 |
| TCX | XML，含圈數、軌跡點、心率、步頻；缺少部分 Garmin 擴充欄位。 |
| GPX | 只有軌跡點（擴充欄位可帶心率）。 |
| CSV | 活動清單或分段表，欄位隨語系不同。 |

→ 系統以 **FIT 為主要格式**，TCX/GPX 為備援。

### 1.4 非官方函式庫：`python-garminconnect`

- 0.3.x 起不再使用已停止維護的 `garth`，改用與官方 Android App 相同的 mobile SSO 流程（`sso.garmin.com` 登入 → `diauth.garmin.com` 換 Bearer Token，會自動更新），支援 MFA 回呼，Token 存在 `~/.garminconnect/garmin_tokens.json`。
- 提供 150 個以上方法，本專案用得到的：
  - 活動：`get_activities`、`get_activities_by_date`、`get_activity_splits`、`download_activity(..., ORIGINAL)`（取得 FIT）
  - 表現：`get_race_predictions`、`get_max_metrics`（VO2max）、`get_training_status`、`get_training_readiness`、`get_lactate_threshold`、`get_endurance_score`、`get_personal_record`
  - 恢復：`get_hrv_data`、`get_sleep_data`、`get_rhr_day`、`get_body_battery`
  - 課表：上傳 / 排程 workout（可把計劃推回手錶）
- **風險**：
  - 非官方，可能違反 Garmin 服務條款；Garmin 改版即可能失效（2026/03 Garmin 加入 Cloudflare TLS 指紋檢查並更改認證，整個生態系曾全面中斷）。
  - 需保存使用者帳密或 Token，安全責任高。
  - 有頻率限制，大量請求可能被暫時封鎖。
- **定位**：實作成**可選轉接器**，只建議自架、自己的帳號使用；不能作為多使用者 SaaS 的基礎。

### 1.5 第三方中繼平台

| 平台 | 說明 | 評估 |
|---|---|---|
| **intervals.icu** | 免費訓練分析平台，為 Garmin 官方合作夥伴，可自動同步 Garmin 活動與健康資料。提供 REST API，使用者在設定頁產生**個人 API Key**（Basic Auth）即可存取活動、原始 FIT、逐秒資料、wellness（HRV、靜止心率、睡眠）以及它算好的 CTL/ATL；也能把課表寫回並同步到 Garmin 手錶。 | ⭐ **推薦作為自動同步主要管道**：合法、穩定、免費。 |
| Strava API | Garmin 可自動同步到 Strava；OAuth 取得活動與 streams。 | 頻率限制較嚴；2024 年起 API 條款限制把資料提供給第三方，也限制用於 AI/模型。僅作備援。 |
| Terra / Rook 等聚合商 | 付費的健康資料聚合 API，代為處理 Garmin 官方授權。 | 商業化階段再評估（費用）。 |

### 1.6 資料來源建議架構

```
            ┌──────────────────────┐
            │  Ingestion Adapters  │
            ├──────────────────────┤
 FIT/ZIP ──▶│ FileImportAdapter    │  (Phase 1, 官方/零風險)
 intervals ▶│ IntervalsIcuAdapter  │  (Phase 1, 自動同步)
 Garmin  ──▶│ GarminConnectAdapter │  (Phase 2, 可選/自架)
            └─────────┬────────────┘
                      ▼
            統一資料模型 (Activity / Stream / DailyWellness)
```

---

## 2. 完賽成績評估（預測）方法

### 2.1 前處理：從資料萃取「有效表現」

1. **自動偵測最佳區段**：從 FIT 逐秒資料以滑動視窗找出 1 km、3 km、5 km、10 km、半馬、30 km 最佳時間（不必是正式比賽）。
2. **努力程度判斷**：以平均心率 / 最大心率（或乳酸閾值心率）判斷是否接近全力（例如 5 km 區段 > 90% HRmax 才視為有效最大努力）。
3. **環境修正**：用 GAP（坡度修正配速）處理爬升；記錄氣溫（FIT `temperature` 或天氣 API）。
4. **時間衰減加權**：近 6–8 週的表現權重最高。

### 2.2 預測模型

| 方法 | 公式 / 原理 | 優點 | 限制 |
|---|---|---|---|
| **Riegel 公式** | `T₂ = T₁ × (D₂ / D₁)^1.06` | 簡單、只需一個成績 | 由短距離推全馬，對訓練量少的跑者過度樂觀（全馬建議指數用 1.07–1.08，或依週跑量調整） |
| **Daniels VDOT** | 由比賽成績反推 VDOT：<br>`VO₂(v) = -4.60 + 0.182258·v + 0.000104·v²`（v：m/min）<br>`%max(t) = 0.8 + 0.1894393·e^(-0.012778·t) + 0.2989558·e^(-0.1932605·t)`（t：min）<br>`VDOT = VO₂(v) / %max(t)`，再解出全馬時間 | 業界標準，同時產生訓練配速（E/M/T/I/R） | 同樣假設有足夠耐力訓練 |
| **Critical Speed（臨界速度）** | 用 3–20 分鐘多組最佳成績擬合 `D = CS·t + D′`；全馬配速約為 CS 的 80–90%（依訓練程度） | 物理意義清楚，可從日常訓練最佳區段估算 | 需多個不同時長的最大努力資料 |
| **Tanda 模型（2011）** | `全馬配速(s/km) = 17.1 + 140.0·e^(-0.0053·K) + 0.55·P`<br>K：賽前 8 週平均週跑量（km）、P：同期平均訓練配速（s/km） | **只用訓練資料**，不需要比賽成績；直接反映訓練量 | 原始樣本為 2:47–3:36 完賽的跑者（22 人、46 場），估計標準誤約 4 分鐘；超出此範圍誤差變大 |
| **Vickers & Vertosick（2016）** | 以半馬（或 10K）成績 + 週跑量的迴歸模型，修正 Riegel 對低跑量跑者的偏差 | 比 Riegel 準 | 需有近期比賽成績 |
| **Garmin / Firstbeat 內建預測** | Garmin 依 VO2max 與近期訓練給出 5K/10K/半馬/全馬預測 | 免費取得、可作對照 | 黑箱；常被認為全馬過度樂觀 |
| **心率效率指標** | 固定心率下配速的趨勢（Efficiency Factor = 速度 / 心率）；長跑**有氧脫鉤（Pa:HR decoupling）** < 5% 代表有氧耐力足夠 | 評估「撐不撐得住全馬」 | 屬輔助指標，不直接給時間 |
| **機器學習（後期）** | 以公開資料集（例如大量跑者的訓練 + 比賽紀錄）訓練迴歸 / 梯度提升模型；特徵：週跑量、最長跑、VDOT、心率效率、年齡、性別 | 可學習非線性關係 | 需資料集與驗證；放 Phase 3 |

### 2.3 修正因子

- **氣溫**：比賽日預報溫度高於約 10–12°C 後成績明顯下降（Ely et al., 2007），慢的跑者受影響更大；依溫度/露點套用修正係數。
- **賽道**：總爬升、海拔（可匯入賽道 GPX）。
- **耐力不足懲罰**：若最長跑 < 28 km 或 8 週平均週跑量偏低，將 Riegel 指數調高或降低短距離模型權重。

### 2.4 採用方案：VDOT 為主（已決定）

2.2 的模型不全部實作，依角色分為三層：

| 角色 | 模型 | 說明 |
|---|---|---|
| **核心** | Daniels VDOT | 由近期最佳努力（比賽或 FIT 中偵測到的 5K/10K/半馬最佳區段）算出目前 VDOT → 換算全馬時間；同一個 VDOT 也產生訓練配速（E/M/T/I/R），預測與課表用同一套標準。 |
| **修正** | Tanda 訓練量模型 | VDOT 只看「速度能力」，不看「耐力準備」，跑量不足時會過度樂觀。用賽前 8 週週跑量與平均配速算出 Tanda 預測；若明顯慢於 VDOT，把預測往 Tanda 方向拉，並給出警示（例如「週跑量不足，建議增加長跑」）。 |
| **對照** | Garmin / intervals.icu 的預測與 VO2max | 只顯示、不參與計算，讓使用者比較。 |

暫不實作：Riegel、Vickers（與 VDOT 一樣是「用一個成績推全馬」，功能重複）、Critical Speed（需要多組全力資料）、機器學習（Phase 4 再評估）。心率效率 / 有氧脫鉤保留為**耐力準備度指標**，不直接產生時間。

```
VDOT_now   = max(近 6–8 週各有效最佳努力的 VDOT，依時間衰減)
T_vdot     = VDOT → 全馬時間
T_tanda    = Tanda(週跑量K, 平均配速P)
T_pred     = T_vdot                           若 T_tanda ≤ T_vdot × 1.03
           = 依差距加權往 T_tanda 調整          否則
T_final    = T_pred × 氣溫/爬升修正係數
輸出：預測時間 + 區間 + 全馬建議配速 + 信心等級 + 各模型原始值
```
權重與門檻之後以使用者實際比賽成績回測校正。

---

## 3. 訓練計劃評估方法

### 3.1 訓練負荷量化

| 指標 | 計算 | 備註 |
|---|---|---|
| **TRIMP（Banister）** | `時間 × ΔHR比例 × 0.64·e^(1.92·ΔHR比例)`（男性係數，女性 0.86/1.67） | 只需心率 |
| **sRPE（Foster）** | 主觀費力度（RPE 1–10）× 分鐘 | 無心率時可用 |
| **rTSS / hrTSS** | `時長(h) × IF² × 100`，IF = 標準化配速 / 閾值配速 | 跟 TrainingPeaks 相容，方便理解 |
| **Garmin 訓練負荷（EPOC）** | 直接從 Garmin / intervals.icu 讀取 | 對照用 |

### 3.2 體能–疲勞模型（Banister Impulse–Response / PMC）

- **CTL（慢性負荷、體能）**：42 天指數移動平均
- **ATL（急性負荷、疲勞）**：7 天指數移動平均
- **TSB（狀態）= CTL − ATL**
- 用途：
  - 規劃每週 CTL 增加幅度（一般建議每週 +3～+7 TSS/天）
  - 比賽日目標 TSB 約 +5～+25（減量期設計依據）
  - TSB < −30 持續多日 → 過度訓練警示

### 3.3 受傷風險與單調度

- **ACWR（急慢性負荷比）** = 7 天負荷 / 28 天負荷；0.8–1.3 視為合理區間，> 1.5 提高警示（Gabbett, 2016；此指標學界有爭議，只當警示，不當硬性規則）。
- **訓練單調度（Foster）** = 週平均日負荷 / 標準差；> 2.0 且負荷高時易過度訓練。**Strain** = 週負荷 × 單調度。
- **週跑量遞增**：每週增加不超過約 10%（經驗法則），每 3–4 週安排一次減量週（−20～30%）。
- **長跑上限**：不超過週跑量的 25–30%，時間上限約 3 小時。

### 3.4 強度分布

- 依 Daniels VDOT 計算 **E（輕鬆）/ M（馬拉松配速）/ T（閾值）/ I（間歇）/ R（反覆）** 配速，或以乳酸閾值心率劃分心率區間。
- 檢查實際強度分布：**80/20 極化訓練**（Seiler）或金字塔型分布；若中強度（Zone 3）過多則提出警示。

### 3.5 週期化架構

| 階段 | 比例（以 16–20 週為例） | 重點 |
|---|---|---|
| 基礎期 | ~30% | 增加有氧跑量、長跑漸進、少量快步 |
| 強化期 | ~30% | 加入閾值跑、間歇 |
| 巔峰期（專項期） | ~25% | 馬拉松配速長跑、模擬賽 |
| 減量期 | 2–3 週 | 跑量減 40–60%、維持強度與頻率（Bosquet et al., 2007 統合分析） |

參考體系：Daniels Running Formula、Pfitzinger《Advanced Marathoning》、Hansons Method、Lydiard。

### 3.6 目標可行性評估

1. 由目標完賽時間反推**目標 VDOT**，與目前 VDOT 比較。
2. 依剩餘週數與目前訓練量估算可達成的進步幅度（經驗參考：初跑者進步快，有經驗跑者約每 4–6 週 +1 VDOT；此為啟發式規則，需以使用者資料校正）。
3. 輸出分級：**可達成 / 具挑戰 / 不切實際**，並提供替代建議（調整目標時間或比賽）。

### 3.7 準備度與動態調整

- **HRV**：7 天平均 rMSSD 相對 60 天基準線，跌出正常範圍 → 降低當日強度。
- 靜止心率升高、睡眠分數低、Garmin Training Readiness 低分 → 自動把高強度課表換成輕鬆跑。
- **計劃執行率**：計劃 vs 實際（距離、負荷、配速完成度），每週重新評估並重新排程剩餘週數。

---

## 4. 理論依據（已實作規則）

本節說明目前程式實際採用的每條規則，以及它的依據。依據強度標示：

- 🔬 有研究直接支持
- 📘 經典教練體系或業界共識
- 🔧 本專案自訂的經驗值，集中在 `marathon_coach/plan.py`、`marathon_coach/predict.py` 檔案上方，之後以實際比賽與訓練回饋校正

### 4.1 能力評估

| 規則 | 理論 | 來源 | 強度 |
|---|---|---|---|
| VDOT 計算 | 跑步攝氧成本公式，加上「持續 t 分鐘可維持的 VO2max 比例」曲線，由比賽或全力區段反推有效 VO2max | Daniels & Gilbert（1979）；Daniels《Running Formula》 | 🔬📘 |
| E/M/T/I/R 訓練配速 | 依 VDOT 換算各強度，分別對應有氧基礎、比賽專項、乳酸閾值、最大攝氧量、跑步經濟性 | Daniels《Running Formula》 | 📘 |
| 心率推估 VDOT | 儲備心率比例 ≈ 儲備攝氧比例（%HRR ≈ %VO2R），由次最大強度的配速與心率反推 VO2max；預設使用 Garmin 活動摘要的移動配速與平均心率（與 RQ 相同輸入） | Karvonen 等（1957）提出儲備心率；Swain & Leutholtz（1997）以 63 位成人的**腳踏車**測驗顯示 %HRR 對應 %VO2R。後續研究指出長時間運動的心血管漂移會使 %HRR 上升多於 %VO2R，因此長跑時推估值可能偏低 | 🔬（個人誤差大，需以全力測驗校正） |
| 全力區段判定（平均心率 ≥ 最大心率 85%） | 排除非全力的區段，避免低估 | 自訂門檻 | 🔧 |
| 全馬耐力修正 | 以賽前 8 週週跑量與平均訓練配速預測全馬 | Tanda（2011）：22 位跑者、46 場全馬 | 🔬（樣本完賽 2:47–3:36，範圍外誤差較大） |
| 半馬耐力修正（最長跑未達 16 km，每少 1 km +1%，上限 5%） | — | 自訂 | 🔧 |
| 目標可行性（有經驗跑者約每 4–6 週 +1 VDOT） | — | 常見教練說法 | 🔧 |

### 4.2 計劃架構

| 規則 | 理論 | 來源 | 強度 |
|---|---|---|---|
| 基礎期 → 強化期 → 巔峰期 → 減量期 | 先建立有氧基礎，再加入專項強度，賽前減量 | Lydiard & Gilmour《Run to the Top》；Daniels 四階段；Bompa & Haff《Periodization》 | 📘 |
| 各階段週數比例（基礎 ≤ 6 週、約 35%／35%／30%） | — | 自訂 | 🔧 |
| 大部分跑量為輕鬆跑 | 耐力選手的訓練約 80% 為低強度、20% 為高強度（以訓練次數計）。Stöggl & Sperlich 以 48 位訓練有素的耐力選手、9 週隨機分組，極化訓練對 VO2peak 等指標的改善最大 | Seiler（2010）；Stöggl & Sperlich（2014） | 🔬（受試者為訓練有素的選手） |
| 3–4 天制只排 1 堂品質課，並以閾值跑為主 | 跑量低、天數少時先發展乳酸閾值，避免高強度過於密集 | Daniels | 📘 |
| 半馬優先練閾值，間歇其次 | Joyner & Coyle 指出耐力表現由 VO2max、乳酸閾值、效率（跑步經濟性）共同決定，VO2max 與乳酸閾值一起決定可持續的攝氧量。「半馬以閾值為優先」是本專案依此做的教練推論，不是論文本身的結論。Helgerud 等以 40 位中等訓練男性、8 週比較 4 種訓練，高強度間歇對 VO2max 的提升明顯大於乳酸閾值訓練與長距離慢跑 | Joyner & Coyle（2008）；Helgerud 等（2007） | 🔬＋🔧（推論） |
| 巔峰期隔週長跑最後一段用比賽配速 | 專項性原則 | Pfitzinger & Douglas《Advanced Marathoning》；Daniels | 📘 |
| 基礎期與減量週加入 20 秒加速跑 | 維持速度感、改善跑步經濟性 | Daniels | 📘 |
| 個人化起點（跑量趨勢上升時從近 2 週水準接續、跑步日沿用習慣） | 從實際能承受的負荷開始，提高執行率 | 自訂 | 🔧 |

### 4.3 負荷控制

| 規則 | 理論 | 來源 | 強度 |
|---|---|---|---|
| 每週跑量增加 ≤ 10% | 漸進超負荷。業界常用，但研究證據不強：Buist 等（2008）的隨機對照試驗中，依 10% 規則漸進的 13 週計劃與 8 週標準計劃受傷率幾乎相同（20.8% vs 20.3%）；Nielsen 等（2014）的探索性世代研究中，整體受傷率在各組間無顯著差異，僅「距離相關傷害」在 **2 週內**增加超過 30% 時有偏高趨勢（HR 1.59，未達統計顯著），作者建議以隨機試驗驗證。Daniels 本人也不用 10% 規則，而是建議每次跑步每週最多增加約 1 英里（1.6 km），並在新跑量維持數週 | Buist 等（2008）；Nielsen 等（2014）；Daniels | 📘（證據弱） |
| 低跑量時每週最多 +2.5 km | 避免 10% 在低跑量時過於保守；以每週 3 次跑步計，仍低於 Daniels「每次跑步 +1.6 km」的上限 | 自訂 | 🔧 |
| 每 4 週一次減量週（−20%） | 3:1 負荷週期，讓身體吸收訓練刺激 | 教練界常用 | 📘 |
| 品質課上限：T ≤ 週跑量 10%、I ≤ 8% | 單堂課的高強度總量上限（Daniels 另有 R ≤ 5%） | Daniels | 📘 |
| M 配速 ≤ 週跑量 15% | Daniels 建議 M 配速為週跑量 20% 或約 29 km（18 英里）取較少者；本專案取較保守的 15% | Daniels；自訂收緊 | 📘🔧 |
| 長跑 ≤ 週跑量 50%、≤ 3 小時 | Daniels 建議：週跑量約 64 km 以上時，長跑取「週跑量 25%」與「150 分鐘」較少者；週跑量較低時約 30%。本專案為低跑量跑者放寬 | Daniels；自訂放寬 | 📘🔧 |
| 起始長跑至少保留近期最長跑的 85% | 已能完成的距離不大幅倒退 | 自訂 | 🔧 |
| 巔峰跑量建議值（半馬 2:00 約 45 km） | — | 自訂經驗值，非必要條件 | 🔧 |

### 4.4 賽前減量

| 規則 | 理論 | 來源 | 強度 |
|---|---|---|---|
| 減量 1–3 週、降低跑量、保留強度與頻率 | 統合分析（27 篇研究）：減量約 2 週、跑量以指數方式減少 41–60%、維持強度與頻率，效果最佳 | Bosquet 等（2007） | 🔬 |
| 半馬各週減量比例（75% → 50%）、全馬（80% → 65% → 45%） | 依上述範圍設定 | Bosquet 等（2007）；自訂 | 🔬🔧 |
| 賽前刺激安排在比賽前 3–4 天 | 維持神經肌肉的速度感，又保留恢復時間 | 教練界常用 | 📘 |

### 4.5 補給與補水（使用者諮詢時的參考依據，未寫入排課規則）

| 項目 | 依據 | 來源 | 強度 |
|---|---|---|---|
| 運動中碳水補充：約 1 小時以內少量或含漱即可；1–2.5 小時每小時 30–60 g；更長時間最多約 90 g（需多種醣類） | 補充量受腸胃吸收與氧化速率限制；Jeukendrup 明確指出建議量**與體重、訓練程度無關** | Thomas, Erdman & Burke（2016）；Jeukendrup（2014） | 🔬 |
| 肝醣存量約 500 g（肝臟約 100 g、肌肉約 300–700 g，依訓練與飲食而異） | 「約可支撐 90 分鐘」是常見經驗說法，來自肝醣超補法的運動時間設定，並非直接測量 | 肝醣代謝綜述 | 📘（90 分鐘為經驗值） |
| 運動中體重流失避免超過 2%，補水量依個人流汗率 | 建議以跑前後體重差自行測量流汗率 | Sawka 等（2007） | 🔬 |

### 4.6 尚未納入

- 依恢復狀態動態調整（HRV、靜止心率、睡眠、執行率），見 3.7
- 體能與疲勞模型（CTL／ATL，Banister）：介面有顯示 intervals.icu 的數值，排課尚未使用
- 肌力訓練、天氣與溫度修正

> 文獻已於 2026-10 逐篇以線上資料庫（PubMed、出版社頁面、Semantic Scholar 等）查證書目與主要結論，見第 9 節。多數僅查閱摘要與二手摘要，未取得全文者已在第 9 節註明。

## 5. 系統設計

### 5.1 技術選型（建議）

| 層 | 選擇 | 理由 |
|---|---|---|
| 後端 / 分析 | Python 3.12、FastAPI | 運動科學計算、`fitdecode`、`pandas`、`numpy`、`scipy` 生態完整 |
| 資料庫 | SQLite（MVP）→ PostgreSQL | 逐秒資料量大時可加 TimescaleDB 或 Parquet |
| 前端 | MVP：Streamlit（快速驗證）→ 正式版：Next.js + 圖表套件 | 先驗證模型再投資 UI |
| 排程 | APScheduler / cron | 定期同步 intervals.icu / Garmin |
| 匯出 | iCal（.ics）、FIT workout、intervals.icu 行事曆 | 計劃同步到行事曆與手錶 |

### 5.2 模組

```
marathon_coach/
├── ingestion/        # FileImport (FIT/ZIP/TCX/GPX)、IntervalsIcu、GarminConnect 轉接器
├── models/           # Activity, Stream, Lap, DailyWellness, Race, Plan, Workout
├── analytics/
│   ├── efforts.py    # 最佳區段、GAP、努力程度判斷
│   ├── load.py       # TRIMP / rTSS / CTL / ATL / TSB / ACWR / 單調度
│   ├── predict/      # riegel, vdot, critical_speed, tanda, ensemble, adjustments
│   └── readiness.py  # HRV / RHR / 睡眠
├── planner/
│   ├── feasibility.py
│   ├── generator.py  # 週期化 + 週結構 + 每日課表
│   └── adapter.py    # 依實際執行與準備度動態調整
├── api/              # FastAPI routes
└── ui/               # Streamlit / Web
```

### 5.3 計劃生成演算法（概要）

輸入：比賽日期、目標時間、每週可訓練天數、偏好長跑日、可接受最高週跑量、目前體能（CTL、近期週跑量、VDOT）。

1. 計算剩餘週數 → 切分階段（不足 12 週時壓縮基礎期；不足 8 週時只做維持 + 減量並提示風險）。
2. 決定起始週跑量（= 近 4 週平均）與巔峰週跑量（依目標時間與使用者上限）。
3. 產生每週跑量曲線：漸進 + 每 3–4 週減量週 + 減量期。
4. 依階段配置關鍵課表（長跑、品質課 1–2 次/週），其餘填輕鬆跑；配速用**目前 VDOT**（非目標 VDOT），隨進步更新。
5. 以 CTL/TSB、ACWR、長跑佔比、單調度等規則驗證；違規則自動修正。
6. 每週（或每次同步後）重新預測成績並重新排程剩餘課表。

---

## 6. 開發路線圖

| 階段 | 時程（估） | 內容 | 驗收 |
|---|---|---|---|
| **Phase 0：研究驗證** | 1 週 | 取得實際 Garmin 匯出 ZIP 與 FIT 樣本，確認欄位；建立 intervals.icu API 原型 | 能解析樣本並列出欄位對照表 |
| **Phase 1：MVP 預測** | 2–3 週 | FIT/ZIP 匯入、intervals.icu 同步、最佳區段偵測、Riegel/VDOT/Tanda/CS 預測與集成、Streamlit 儀表板 | 輸入個人資料可得預測區間；與 Garmin 預測及歷史賽事對照 |
| **Phase 2：訓練計劃** | 3–4 週 | 可行性評估、計劃生成、PMC 圖、iCal 匯出、可選 Garmin 直連 | 輸入比賽日期 + 目標可產生完整計劃並通過規則檢查 |
| **Phase 3：動態調整** | 3 週 | 執行率追蹤、HRV 準備度、每週自動重排、課表推送到手錶（intervals.icu / Garmin） | 模擬「漏練 / 生病」情境計劃會合理調整 |
| **Phase 4：進階** | 持續 | 氣溫/賽道修正、ML 模型、多使用者、正式 Web 前端 | 回測誤差（MAE）低於單一 Riegel 模型 |

---

## 7. 風險與對策

| 風險 | 對策 |
|---|---|
| 非官方 Garmin API 失效 / 違反條款 | 轉接器架構；以 FIT 匯入 + intervals.icu 為主，Garmin 直連為可選 |
| **intervals.icu 可能停止透過 API 提供 Garmin 來源的資料**（2026-10 開發者於論壇表示 Garmin 更新條款，「很可能很快就得封鎖」） | 使用者自行上傳的 FIT 檔不受影響：(1) 實作 FIT／Garmin 匯出 ZIP 匯入作為備援資料源；(2) 或改為把 FIT 檔上傳到 intervals.icu；(3) 關注論壇公告，可用活動的 `device_name` 判斷資料是否來自 Garmin |
| 帳密 / Token 安全 | 只存 Token、加密儲存、不記錄帳密；建議使用 intervals.icu API Key |
| 預測不準 | 輸出區間 + 信心等級；以實際賽事回測校正 |
| 訓練建議造成受傷 | ACWR / 跑量遞增上限 / 準備度警示；介面加註「非醫療建議」 |
| 個人健康資料隱私 | 預設本機/自架；遵循最小蒐集原則 |

---

## 8. 待確認事項（請回覆）

1. **使用情境**：只給自己用（自架）還是要做成多人服務？→ 決定能否使用非官方 Garmin 直連。
2. **介面形式**：Web、手機 App、CLI，還是先用 Streamlit 快速驗證？
3. 是否已有 / 願意使用 **intervals.icu** 帳號？
4. 是否能提供一份 Garmin 匯出 ZIP 或幾個 FIT 檔作為開發樣本？
5. 計劃是否需要推送到手錶（Garmin 課表）或只需行事曆？
6. 介面語言：繁體中文為主，是否需要英文？

---

## 9. 參考資料

查證日期：2026-10。✅ 已核對書目與主要結論；📄 僅核對書目或二手摘要，未取得全文。

### 資料來源與 API

- Garmin Connect Developer Program 協議：<https://www8.garmin.com/en-US/GARMINCONNECTDEVELOPERPROGRAMAGREEMENT/GARMINCONNECTDEVELOPERPROGRAMAGREEMENT_EN.pdf>
- Terra：Garmin Connect Developer Program 暫停申請說明：<https://tryterra.co/blog/garmin-connect-developer-program-pause>
- Rook：Garmin Connect API Access in 2026：<https://tryrook.io/blog/garmin-connect-api-access>
- python-garminconnect：<https://github.com/cyberjunky/python-garminconnect>
- garth（已停止維護）：<https://github.com/matin/garth>
- Garmin 認證變更討論：<https://github.com/cyberjunky/python-garminconnect/issues/332>
- Garmin FIT SDK：<https://developer.garmin.com/fit/>
- intervals.icu API 文件（Swagger UI）：<https://intervals.icu/api/v1/docs/swagger-ui/index.html>
- intervals.icu API 存取說明（論壇）：<https://forum.intervals.icu/t/api-access-to-intervals-icu/609>
- intervals.icu API 使用條款：<https://forum.intervals.icu/t/intervals-icu-api-terms-and-conditions/114087>
- intervals.icu OAuth 支援：<https://forum.intervals.icu/t/intervals-icu-oauth-support/2759>

### 成績預測

- ✅ Daniels, J., & Gilbert, J. (1979). *Oxygen Power: Performance Tables for Distance Runners*. 自費出版。VDOT 公式常數經多個二手來源比對一致（原書未取得）。
- ✅ Daniels, J. (2022). *Daniels' Running Formula* (4th ed.). Human Kinetics.
- ✅ Riegel, P. S. (1981). Athletic records and human endurance. *American Scientist*, 69(3), 285–290.
- ✅ Tanda, G. (2011). Prediction of marathon performance time on the basis of training indices. *Journal of Human Sport and Exercise*, 6(3), 511–520. doi:10.4100/jhse.2011.63.05
- ✅ Vickers, A. J., & Vertosick, E. A. (2016). An empirical study of race times in recreational endurance runners. *BMC Sports Science, Medicine and Rehabilitation*, 8, 26. doi:10.1186/s13102-016-0052-y（Riegel 公式會低估全馬完賽時間，即預測過快）
- ✅ Karvonen, M. J., Kentala, E., & Mustala, O. (1957). The effects of training on heart rate; a longitudinal study. *Annales Medicinae Experimentalis et Biologiae Fenniae*, 35(3), 307–315. PMID 13470504
- ✅ Swain, D. P., & Leutholtz, B. C. (1997). Heart rate reserve is equivalent to %VO2 reserve, not to %VO2max. *Medicine & Science in Sports & Exercise*, 29(3), 410–414.
- ✅ Ely, M. R., Cheuvront, S. N., Roberts, W. O., & Montain, S. J. (2007). Impact of weather on marathon-running performance. *Medicine & Science in Sports & Exercise*, 39(3), 487–493. doi:10.1249/mss.0b013e31802d3aba（WBGT 由 5 升到 25 °C 時成績逐漸變慢，較慢的跑者影響較大）

### 訓練理論與負荷

- ✅ Joyner, M. J., & Coyle, E. F. (2008). Endurance exercise performance: the physiology of champions. *The Journal of Physiology*, 586(1), 35–44. doi:10.1113/jphysiol.2007.143834
- ✅ Helgerud, J., et al. (2007). Aerobic high-intensity intervals improve VO2max more than moderate training. *Medicine & Science in Sports & Exercise*, 39(4), 665–671. doi:10.1249/mss.0b013e3180304570
- 📄 Seiler, S. (2010). What is best practice for training intensity and duration distribution in endurance athletes? *International Journal of Sports Physiology and Performance*, 5(3), 276–291. doi:10.1123/ijspp.5.3.276
- ✅ Stöggl, T., & Sperlich, B. (2014). Polarized training has greater impact on key endurance variables than threshold, high intensity, or high volume training. *Frontiers in Physiology*, 5, 33. doi:10.3389/fphys.2014.00033
- 📄 Banister, E. W., Calvert, T. W., Savage, M. V., & Bach, T. (1975). A systems model of training for athletic performance. *Australian Journal of Sports Medicine*, 7(3), 57–61.
- ✅ Foster, C. (1998). Monitoring training in athletes with reference to overtraining syndrome. *Medicine & Science in Sports & Exercise*, 30(7), 1164–1168.
- ✅ Gabbett, T. J. (2016). The training–injury prevention paradox: should athletes be training smarter and harder? *British Journal of Sports Medicine*, 50(5), 273–280. doi:10.1136/bjsports-2015-095788
- ✅ Buist, I., et al. (2008). No effect of a graded training program on the number of running-related injuries in novice runners: a randomized controlled trial. *American Journal of Sports Medicine*, 36(1), 33–39. doi:10.1177/0363546507307505
- ✅ Nielsen, R. O., et al. (2014). Excessive progression in weekly running distance and risk of running-related injuries: an association which varies according to type of injury. *Journal of Orthopaedic & Sports Physical Therapy*, 44(10), 739–747. doi:10.2519/jospt.2014.5164
- ✅ Bosquet, L., Montpetit, J., Arvisais, D., & Mujika, I. (2007). Effects of tapering on performance: a meta-analysis. *Medicine & Science in Sports & Exercise*, 39(8), 1358–1365. doi:10.1249/mss.0b013e31806010e0
- ✅ Bompa, T. O., & Haff, G. G. (2009). *Periodization: Theory and Methodology of Training* (5th ed.). Human Kinetics.
- ✅ Pfitzinger, P., & Douglas, S. (2019). *Advanced Marathoning* (3rd ed.). Human Kinetics.
- 📄 Lydiard, A., & Gilmour, G. (1962). *Run to the Top*（初版出版社各來源不一）；新版 *Running to the Top*（Meyer & Meyer Sport, 2020）。

### 營養與補水

- ✅ Thomas, D. T., Erdman, K. A., & Burke, L. M. (2016). American College of Sports Medicine Joint Position Statement. Nutrition and Athletic Performance. *Medicine & Science in Sports & Exercise*, 48(3), 543–568. doi:10.1249/MSS.0000000000000852（另有勘誤：49(1), 222, 2017）
- ✅ Jeukendrup, A. (2014). A step towards personalized sports nutrition: carbohydrate intake during exercise. *Sports Medicine*, 44(Suppl 1), S25–S33. doi:10.1007/s40279-014-0148-z
- 📄 Sawka, M. N., et al. (2007). American College of Sports Medicine position stand. Exercise and fluid replacement. *Medicine & Science in Sports & Exercise*, 39(2), 377–390. doi:10.1249/mss.0b013e31802ca597（2% 體重流失門檻經二手摘要確認）
