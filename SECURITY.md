# 安全說明 / Security

Marathon Coach 是個人做的開源小工具，沒有後端資料庫，也沒有帳號系統。它會用到的機密只有幾項，這份文件說明它們放在哪裡、Fork 與部署時要注意什麼，以及怎麼回報安全問題。

## 回報安全問題 / Reporting a vulnerability

**請不要開公開 issue。** 到本 repo 的 **Security → Report a vulnerability**（GitHub 私下回報）提交；請附上重現步驟，不要附真實的 Key 或個人資料。這是業餘專案，會盡量在兩週內回覆。

Please **do not open a public issue** for security problems. Use **Security → Report a vulnerability** (GitHub private vulnerability reporting) on this repository, with steps to reproduce and no real credentials. This is a hobby project maintained on a best-effort basis.

只支援 `main` 分支的最新版本。

## 這個程式會碰到哪些機密

| 項目 | 是什麼 | 外洩的後果 |
|---|---|---|
| `INTERVALS_API_KEY` ＋ `INTERVALS_ATHLETE_ID` | intervals.icu 個人 API Key | 可讀取你全部的訓練與健康資料（活動、心率、體重、睡眠…），也可以**寫入**你的行事曆／推課表到手錶 |
| `APP_PASSWORD` | 打開網頁要先輸入的密碼 | 別人可以進到網頁（單人模式下等於看到你的資料） |
| `OWNER_TOKEN` | 主人專用連結 `?owner=…` 的密語 | **等同你的 API Key 的使用權**：拿到的人可以看你的資料、推課表 |
| `OWNER_EMAIL` | 你登入 Streamlit 的 email | 不是機密，但屬於個資 |

程式本身**不會**把這些值寫進 git、log 或網頁內容。API Key 只會送到 `https://intervals.icu`。

### 它們存在哪裡

| 執行方式 | 存放位置 |
|---|---|
| 本機（`start.sh`／`start.bat`） | `.streamlit/secrets.toml` 或 `.env`；兩者都在 `.gitignore`。`start.sh` 建立的檔案權限為 600；`start.bat` 會用 `icacls` 把權限限制為目前的 Windows 使用者（這一段沒有在 Windows 上實測過，請自行確認）。在 Windows 輸入 Key 時畫面上看得到 |
| Streamlit Community Cloud | App 的 **Settings → Secrets**（存在 Streamlit 的伺服器，不在 repo） |
| 多人模式的訪客 | Key 只在該次連線的記憶體中，關掉網頁或按「登出」就清除，不寫入磁碟（下載的逐秒資料會暫存在主機磁碟，見下方；按「登出」會一併刪除） |

其他會寫到磁碟的資料：

- `user_settings.json`：網頁上的設定（比賽日期與賽道、氣溫設定、各種目標、心率、排課、固定的計劃與已結束週的課表、手動挪過的課、你填的 RQ 跑力，以及跑鞋紀錄：鞋名、里程、每次跑步的活動 ID 與日期），**不含 Key**；已在 `.gitignore`。
- `~/.cache/marathon-coach/streams/<Athlete ID>/`：每次跑步的逐秒資料快取（時間、距離、心率，**不含 GPS 位置**），資料夾權限 700。多人模式下訪客的逐秒資料也會快取在主機磁碟，每個 Athlete ID 各自一個資料夾，訪客按「登出」時刪除（直接關掉網頁則留到 App 重啟或架站者清除）；程式只會讀取「用目前這組 Key 向 intervals.icu 成功取得的活動清單」裡的活動，所以沒有該帳號有效的 Key 就讀不到它的快取。架站者本人（能登入主機的人）看得到這些檔案。Streamlit Cloud 的磁碟在 App 重啟後會清空。
- intervals.icu 行事曆 2020/1/1 的一則備註「Marathon Coach 設定（請勿刪除）」：同一份設定的雲端備份，存在**使用者自己的** intervals.icu。

## Fork 之前／之後的檢查清單

- [ ] **絕對不要提交** `.streamlit/secrets.toml`、`.env`、`user_settings.json`。提交前用 `git status` 確認；`.gitignore` 已經擋掉，但 `git add -f` 仍然加得進去。
- [ ] 不小心提交了 Key：**立刻到 intervals.icu → Settings → Developer Settings 重新產生 Key**（舊的馬上失效）。光是再 commit 一次把它刪掉沒有用，歷史紀錄裡還在，而且公開 repo 可能已經被抓走。
- [ ] 到你 Fork 的 repo **Settings → Code security** 打開 **Secret scanning** 與 **Push protection**（公開 repo 免費）。
- [ ] 貼 issue、截圖、分享畫面前，確認沒有 Key、主人連結（`?owner=…`）或你不想公開的訓練資料。
- [ ] API Key 是整個帳號的權限，intervals.icu 目前沒有唯讀 Key。不用了或懷疑外洩就重新產生。

## 部署到雲端時的存取控制

**從公開 repo 部署的 Streamlit App，預設任何人拿到網址都能打開。** 請依用途選一種設定（詳細步驟見 [docs/雲端部署.md](docs/雲端部署.md)）：

| 用途 | Secrets 設定 | 誰能看到你的資料 |
|---|---|---|
| 只有自己用（建議） | 你的 Key ＋ **`APP_PASSWORD`**，或在 Streamlit 的 **Share** 設成只有指定的人可以看 | 知道密碼／被邀請的人 |
| 給朋友試用（多人模式） | `MULTI_USER = true` ＋ `APP_PASSWORD`，**不放你的 Key** | 每個人只看得到自己的資料 |
| 多人模式＋自己免輸入 | 上面再加你的 Key ＋ `OWNER_TOKEN`（或私人 App 用 `OWNER_EMAIL`） | 只有持有主人連結／用主人帳號登入的人 |

⚠️ **最常見的錯誤**：Secrets 放了自己的 Key，卻沒有設 `APP_PASSWORD`、也沒有 `MULTI_USER`，App 又是公開的——這樣任何人打開網址就能看到你的訓練資料，還能推課表到你的手錶。

### 已知的限制（請自行評估）

- **密碼與主人密語的錯誤次數全站一起計算。** 比對採用常數時間比較；輸入錯誤（密碼欄、主人登入欄、網址的 `?owner=`）會延遲 1 秒回應，而且**所有連線合計** 10 分鐘內錯 20 次，就暫停驗證到最舊的一次錯誤滿 10 分鐘（這段期間連正確的密碼與主人連結也先不接受；已記住主人的裝置不受影響）。沒設 `OWNER_TOKEN` 時，帶 `?owner=` 的請求也一樣延遲，外人無法從回應快慢判斷你有沒有設。這只是拖慢猜測，安全性仍取決於密語的長度：請用夠長的亂數（`OWNER_TOKEN` 建議 24 個字元以上，`APP_PASSWORD` 至少 12 個字元、不要用常用字），例如 `python3 -c "import secrets; print(secrets.token_urlsafe(24))"`。太短時，主人畫面的側邊欄會出現提醒（訪客看不到）。
- **主人連結把密語放在網址裡**，會留在瀏覽器紀錄，也可能出現在截圖或分享的連結中。被認出一次後，裝置會存一個由密語推導的 cookie（不是密語本身；因為由前端寫入，無法設成 HttpOnly）。借用別人的裝置後請按側邊欄的「這台裝置不再記住主人」；懷疑外洩就換一組 `OWNER_TOKEN`，所有裝置同時失效。
- **多人模式下，訪客的 API Key 會經過架站者的伺服器。** 程式只把它放在記憶體並送往 intervals.icu，但訪客必須信任架站的人（以及對方實際部署的程式碼是否與本 repo 相同）。架站者有責任告知訪客；訪客試用後建議重新產生 Key。不放心就只用「模擬資料」。
- **同一台主機上的使用者共用運算資源與快取。** 記憶體中的快取以 API Key ＋ Athlete ID 為鍵（活動與分析結果每種最多 32 組、課表回饋最多 3000 筆，各自有保存期限），磁碟上的逐秒資料快取依 Athlete ID 分資料夾，沒有有效的 Key 讀不到別人的資料。「重新抓取資料」只會讓按的那個帳號重新下載（唯一的例外：累計有 1000 個不同帳號按過之後，這張紀錄表會清空一次，所有人各多下載一次），不影響其他人。intervals.icu 的健康資料（wellness）只保留程式用得到的欄位（日期、體能／疲勞、靜止心率、VO2max），體重、睡眠、HRV、備註等一下載就丟掉，不進快取。多人模式訪客按「登出」時，記憶體快取會整個清空（其他人下次載入時重新下載一次）。磁碟快取沒有容量上限。多人模式沒有流量限制，不適合開放給不認識的人。
- **`start.sh`／`start.bat` 只在 `localhost` 開放；直接執行 `streamlit run app.py` 則不是。** Streamlit 預設會對區域網路上的所有裝置開放，同一個 Wi-Fi 的人都連得進來。手動執行請加上 `--server.address localhost`（README 的指令已經加了）；真的要對外開放時務必設 `APP_PASSWORD`，並注意 Streamlit 本身不提供 HTTPS。
- **設定有疑義時程式會停下來，而不是降級執行。** `MULTI_USER` 的值無法辨識（例如打成 `ture`）、`APP_PASSWORD` 只有空白、或 `secrets.toml` 存在卻讀不出來時，網頁只會顯示設定錯誤。這是為了避免打錯一個字就變成「沒有密碼的單人模式」，把伺服器上的 Key 給了所有訪客。
- **存檔內容視為不可信。** 存在 intervals.icu 備註或 `user_settings.json` 的設定，載入時會檢查型別與範圍，不合格的值會被丟掉、改用預設值。
- **程式出錯時網頁只顯示錯誤類型**（`.streamlit/config.toml` 的 `showErrorDetails = "type"`），完整的錯誤追蹤只寫在伺服器 log。開發時想在網頁上看完整內容，可以暫時改成 `"full"`。
- **macOS 的 `Marathon Coach.command` 每次啟動會先 `git pull`**，自動更新到你 clone 的來源的最新版。這代表你信任那個 repo 之後推送的任何程式碼（它會在你的電腦上、和你的 Key 一起執行）。不想自動更新，把檔案裡的 `AUTO_UPDATE` 改成 `0`。`start.sh` 每次啟動也會依 `requirements.txt` 的版本範圍安裝套件；本專案沒有提供鎖定雜湊值的 lock 檔。

## 第三方條款：intervals.icu 與 Garmin

以下依 2026-11-15 讀到的原文整理；條款會更新，Fork 或架站前請自己再看一次。

**intervals.icu [API Terms and Conditions](https://forum.intervals.icu/t/intervals-icu-api-terms-and-conditions/114087)（2025-10-23 生效）**

- 授權範圍很寬：可用於任何合法用途（包含商業用途），由 API 取得的資料產生的結果可以自由整合、修改、散布。
- 義務：遵守法律、不得用於非法或有害用途、**不得濫用 API**；違反時 intervals.icu 可以停權。
- **第 1.1 條 Garmin 標示**：App 顯示的資訊若來自 Garmin 裝置的資料，必須依 Garmin 的品牌規範標示 Garmin。本程式已內建（見下）。

**個人 API Key 與 OAuth**（[API access 說明](https://forum.intervals.icu/t/api-access-to-intervals-icu/609)，不是條款本身）

- 原文：「Apps intended to be used by more than one person should use OAuth and Bearer tokens.」個人 Key 是給「個人使用」的。條款沒有禁止別的 App 使用你的個人 Key，但這是 intervals.icu 明確建議的做法。
- **每個人各自 Fork、用自己的 Key 跑自己的資料**，就是個人 Key 的原本用途。
- **多人模式（`MULTI_USER`）不符合上面的建議**：訪客把自己的個人 Key 交給架站者的伺服器，本專案也沒有實作 OAuth。它只適合讓少數認識的朋友短期試用。**不要用它經營公開服務**；要長期給別人用，請對方自己 Fork 部署，或自行改成 OAuth（向 intervals.icu 申請 client）。
- 請求上限：個人 Key 每日 5000 次、每 15 分鐘 2500 次，另外每個 IP 每秒 10 次。本程式快取活動清單 1 小時、逐秒資料永久快取（沒有逐秒資料的活動 6 小時後才會再問一次），正常使用不會接近上限；多人模式下所有訪客共用架站主機的 IP。

**Garmin 資料的標示**（[Garmin API Brand Guidelines](https://developer.garmin.com/downloads/brand/Garmin-Developer-API-Brand-Guidelines.pdf)，2025-06-30 版）

- 規範要求：顯示 Garmin 裝置來源的資料時，要在資料畫面的標題旁標示「Garmin [裝置型號]」，不能放在註腳、提示或可收合的區塊；由這些資料推算出來的結果，也要標明 Garmin 是資料來源之一；匯出的資料要保留標示。
- 本程式的做法：只要跑步紀錄裡有 Garmin 裝置（intervals.icu 的 `device_name` 含 "garmin"），頁面標題正下方會顯示「資料來源：Garmin 〈型號〉…成績預測與訓練計劃部分依據 Garmin 裝置的資料推算」，「跑步紀錄」表有裝置欄，下載的 `.ics`／CSV 也帶同一段文字。沒有 Garmin 裝置的資料時不會顯示。
- **Fork 之後請不要拿掉這段標示。** 分享含有 Garmin 資料的截圖時，請保留畫面上方的標示。本程式沒有使用 Garmin 的商標圖形。

**Garmin 資料之後可能無法從 API 取得**

- intervals.icu 在 2026-10-09 公告：Garmin 更新了條款，「很可能必須在近期停止透過 API 提供 Garmin 的資料」；2026-10-14 補充：這次修訂是 Garmin Connect Developer Program 重新開放計畫的一部分，之後個人與 App 會有較簡單的途徑取得 Garmin 裝置的資料。
- 若真的停止，本程式對 Garmin 使用者會讀不到新的跑步資料（其他品牌的手錶不受影響）。這不在本專案能控制的範圍，請留意 intervals.icu 的公告。

## 資料與隱私

- 本程式自己沒有任何分析、追蹤或遙測。Streamlit 框架內建的使用統計已在 `.streamlit/config.toml` 關閉（`gatherUsageStats = false`），本機與雲端部署都會套用。部署在 Streamlit Community Cloud 時，平台本身仍可能記錄存取與使用情形，這部分依 Streamlit 的條款，不在本程式的控制範圍。
- 程式只連線到 intervals.icu。Garmin 等手錶資料是由 intervals.icu 依你在該網站的授權同步的，本程式不會直接連 Garmin。
- 預測與訓練計劃依經驗法則計算，**不是醫療建議**。
