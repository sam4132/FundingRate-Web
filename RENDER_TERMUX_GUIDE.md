# Render + Termux 上線教學（照步驟操作）

這份教學採用 **Render Free Web Service + Neon Free PostgreSQL + 手機 Termux**，不使用會在 30 天後到期的 Render Free PostgreSQL。

Neon 目前列出的免費額度為每個專案 1 GB 儲存、每月 100 CU-hours；閒置 5 分鐘後運算縮到零，下次連線再喚醒，資料保留。[Neon Free plan FAQ](https://neon.com/faqs) [Neon 1 GB 公告](https://neon.com/blog/category/changelog) Render Free Web Service 閒置 15 分鐘會休眠；手機 worker 持續上傳時會喚醒／維持服務，但手機程序若停止，網站下一次收到請求才會再啟動。[Render Free 限制](https://render.com/docs/free)

目前本機預測 SQLite 約 290 MiB，Neon 的 1 GB 初期有機會容納，但不是無限容量。資料每小時增加，現有收集程式尚未清除六個月以前的 Premium Index 歷史；如果要長期維持免費額度，必須在確認上線後加上保留最近六個月的清理流程，並定期備份。沒有服務商能保證免費方案永久不變或提供免費 SLA。

這份教學把專案拆成兩條資料流程，先部署網站與資料庫，再設定手機。

1. `worker.py` 每隔幾分鐘抓取多家交易所費率，送到 Flask 的 `/api/upload_data`，供原本首頁使用。
2. `python -m funding_prediction.ingest sync` 從 Binance 收集預測專案所需的歷史／增量資料、快照，並產生最新預測。它直接連到 PostgreSQL，不會呼叫 `/api/upload_data`。

若 Termux 的 ML 套件安裝成功，可在手機上維持兩個工作，同時更新首頁和 `/predictions`。若 ML 套件裝不起來，首頁仍可由手機更新，預測資料同步需改在有完整 Python 環境的電腦或雲端執行。Termux 可以盡量常駐，但 Android 廠商的省電管理仍可能殺掉程序；它不是 100% 保證的伺服器。

## 0. 上線前先處理憑證

目前 `worker.py`、`fetchers.py` 有硬編碼的上傳設定；`fetchers.py` 也含有交易所 API 金鑰。不要把這些現有憑證推到公開 GitHub。

1. 到相關交易所撤銷已寫在程式碼中的 API 金鑰並重新建立；若只是抓公開行情，盡可能不要建立需要私鑰的金鑰。若交易所金鑰必須使用，關閉提幣／下單權限並限制 IP。
2. 為 Flask 上傳建立一組新的長隨機 `API_SECRET`（例如密碼管理器產生 32 bytes 以上隨機值）。不要再用目前程式裡的短密碼。
3. 在 GitHub 公開或交給 Render 前，先清除原有明文憑證；只把新的值放在 Render Environment 與手機本機環境變數。`.gitignore` 忽略 `.env`，但仍要確認沒有把密鑰留在其他追蹤檔案中。

## 1. 把程式放到 GitHub

Render 會從 GitHub 取得程式碼。這個資料夾目前不含 `.git`，所以要先建立 GitHub repository，再把專案推上去。可以使用 GitHub Desktop：

1. 先完成上面的憑證輪替與程式碼清理。
2. 在 GitHub 建立 repository。若希望原始碼不公開，選 **Private**。
3. GitHub Desktop 選 **Add an Existing Repository**，選這個專案資料夾；若它提示不是 Git repository，選 **Create a Repository**。
4. 檢查變更清單沒有 `instance/`、SQLite 資料庫、模型訓練暫存檔、`.env` 或任何 API key，再 Commit、Publish repository。

不要上傳本機 `instance/funding_prediction_day1.sqlite3`。這份歷史資料稍後透過遷移程式送到 PostgreSQL。

## 2. 建立 Neon PostgreSQL

1. 開啟 [Neon Console](https://console.neon.tech/)，建立帳號與 PostgreSQL 專案。
2. 選離 Render Web Service 最近的可用 Region。建立後按 **Connect**，選資料庫與使用者，複製 Neon 提供的 PostgreSQL connection string。
3. 將 connection string 當成密碼保管；不要貼到聊天、GitHub 或程式檔。Neon 連線字串有時會提供 pooled 與 direct 版本；這個專案流量低，先用 Console 提供的 pooled connection string。
4. Neon 的 1 GB 是容量上限。遷移後檢查使用量；若資料加上索引快接近上限，需刪除六個月以前的 Premium Index 資料、備份後再評估，不要等資料庫拒絕寫入。

## 3. 建立 Render Web Service

1. Render 選 **New → Web Service**，連接剛才的 GitHub repository。
2. 設定：
   - **Root Directory**：若 repository 根目錄直接就是本專案，留空；若專案在子資料夾，填該子資料夾名稱（例如 `flask-phone`）。
   - **Runtime**：Python 3。
   - **Build Command**：`pip install -r requirements.txt`
   - **Start Command**：`gunicorn --timeout 90 --bind 0.0.0.0:$PORT flask_app:app`
   - **Instance Type**：選 **Free**。它閒置 15 分鐘會休眠，手機 worker 定期 POST 會讓它醒來。若手機也停了，第一位訪客需要等待 Render 啟動。[Render Free 限制](https://render.com/docs/free)
3. 在 **Environment** 加入：

   | Key | Value |
   | --- | --- |
   | `API_SECRET` | 第 0 步產生的新長隨機密鑰 |
   | `DATABASE_URL` | Neon Console 複製的 PostgreSQL connection string |
   | `GEMINI_API_KEY` | 若要使用原網站 AI 助理，填自己的 Gemini API key |

   `API_SECRET` 必須與手機 worker 使用的值完全相同。不要加引號，也不要在 value 前後加空白。
4. 按 **Create Web Service**，等部署完成。若 Build 失敗，先在 Render 的 **Logs → Build Logs** 查看第一個錯誤。
5. 在服務頁複製 Render 網址，例如 `https://你的服務名稱.onrender.com`。先用瀏覽器打開：
   - `https://你的服務名稱.onrender.com/`：原網站首頁。
   - `https://你的服務名稱.onrender.com/predictions`：資費預測 Dashboard。
   - `https://你的服務名稱.onrender.com/api/funding/overview`：應回傳 JSON。沒有歷史資料時可能是空資料，不代表網頁壞掉。

### Render 暫存檔注意事項

預測資料以 `DATABASE_URL` PostgreSQL 為正式資料來源；預測頁面讀取 Render 本地 SQLite 快取。服務啟動後會在背景從 PostgreSQL 建立快取，手機每次更新資料並呼叫 `/api/funding/predict` 後也會觸發背景重建。快取重建失敗時會保留上次資料，不讓網頁請求等待 Neon。Render 免費服務的本地檔案可能在重啟／重新部署後消失，因此快取會重新建立；若建立期間首次開啟預測頁，頁面會短暫重試。`FUNDING_CACHE_DB_PATH` 可指定快取檔案位置，但免費服務沒有持久磁碟時，指定路徑也不會讓資料跨重啟保存。[Render 檔案系統說明](https://render.com/docs/free)

原首頁跨交易所快照也仍以 SQLite 寫在本機暫存目錄，Render 重啟／重新部署後會消失，但手機下次成功上傳會重新填入。這表示首頁資料不是歷史保存。若要保存每次首頁快照，需再將 `rate_database.py` 改為 PostgreSQL。

## 4. 把本機 6 個月預測資料遷移到 Render

在 Windows 電腦的 PowerShell 操作，工作目錄切到專案資料夾：

```powershell
cd G:\code\flask-main\flask-phone
```

在 Neon Console 按 **Connect** 複製 connection string。在 PowerShell 設定環境變數，下面網址請直接替換為你複製的值；不要把它存進程式碼：

```powershell
$env:DATABASE_URL = "貼上 Neon PostgreSQL connection string"
& 'C:\Users\sam\anaconda3\python.exe' -m funding_prediction.migrate_sqlite --source instance/funding_prediction_day1.sqlite3
```

成功後會列出各資料表新增筆數。若遇到連線錯誤，確認 Neon connection string 正確、電腦網路可連線。遷移工具可重跑，已有主鍵資料會略過。

## 5. 安裝 Termux 與準備程式

建議從 Termux 官方列出的來源安裝 Termux；若安裝 Termux:Boot，也必須由相同來源安裝。安裝後先開啟 Termux 一次。[Termux:Boot 官方說明](https://github.com/termux/termux-boot)

在 Termux 逐行執行：

```sh
pkg update
pkg upgrade
pkg install python git nano tmux
python -m pip install --upgrade pip
python -m pip install requests
```

接著取得 GitHub 專案：

```sh
cd ~
git clone 你的 GitHub repository 網址 flask-phone
cd ~/flask-phone
```

若 repository 是 Private，照 GitHub 指示登入；不要把 Personal Access Token 寫進指令歷史或分享截圖。

**Termux 不要執行 `pip install -r requirements.txt`。**那份清單是 Render 網站和 ML 環境用的，包含大型依賴；原本的 `worker.py` 只需要 Python 標準庫與 `requests`。`fetchers.py` 本身是 worker 匯入的抓取模組，不要另啟動它的主迴圈，避免重複抓取與上傳。

## 6. 設定手機上傳網址與密鑰

只用 `worker.py` 作為執行入口；它會匯入 `fetchers.py` 中的交易所抓取器。請將目前專案最新版的 `worker.py` 複製到手機並覆蓋舊檔：最新版會從環境變數讀取上傳網址與密鑰，也相容舊版只提供 `ALL_FETCHERS` 的 `fetchers.py`。不要單獨啟動 `fetchers.py` 的主迴圈，以免重複抓取上傳。

`RENDER_UPLOAD_URL` 是 Render 服務網址加上 `/api/upload_data`，例如 `https://你的服務名稱.onrender.com/api/upload_data`。不要把真的密鑰留在 Python 程式檔。

在 Termux 設定環境變數（把值替換成自己的）：

```sh
echo 'export RENDER_UPLOAD_URL="https://你的服務名稱.onrender.com/api/upload_data"' >> ~/.bashrc
echo 'export API_SECRET="你的新長隨機密鑰"' >> ~/.bashrc
source ~/.bashrc
```

確認不是空值，但不要把輸出截圖公開：

```sh
test -n "$RENDER_UPLOAD_URL" && echo URL_OK
test -n "$API_SECRET" && echo SECRET_OK
```

Render 的 `API_SECRET` 必須和 Termux 完全一致。若曾經把密鑰放進 GitHub，先撤銷並換新，不能只刪除文字後繼續用舊密鑰。

## 7. 先前景測試，再背景常駐

先在 Termux 前景執行：

```sh
cd ~/flask-phone
python -u worker.py
```

等一輪，看到 `上傳成功`。剛部署或剛重啟時服務可能仍在啟動；若第一次上傳失敗，等下一輪重試。用瀏覽器重新整理 Render 首頁，確認費率資料與更新時間出現。按 `Ctrl+C` 停止測試。

開啟 Termux 的省電豁免：Android 設定 → 應用程式 → Termux → 電池（名稱依手機品牌不同）→ 設為「不受限制／允許背景執行」。若安裝 Termux:Boot，也對它允許背景啟動。不要開 Android 的省電模式來測常駐。

啟動長時間工作：

```sh
cd ~/flask-phone
termux-wake-lock
tmux new -s uploader
python -u worker.py
```

看到上傳成功後，按 `Ctrl+B` 再按 `D`，即可離開終端但保留 tmux 工作。重新連回工作：

```sh
tmux attach -t uploader
```

手機重開機後，tmux 工作不會自動恢復。需要開機自動啟動的話，安裝並開啟 Termux:Boot 一次，再建立開機腳本：

```sh
mkdir -p ~/.termux/boot
nano ~/.termux/boot/start-uploader
```

放入以下內容（Termux 預設目錄是 `/data/data/com.termux/files/home`）：

```sh
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
cd /data/data/com.termux/files/home/flask-phone
export RENDER_UPLOAD_URL="https://你的服務名稱.onrender.com/api/upload_data"
export API_SECRET="你的新長隨機密鑰"
# 預測資料同步時，手機透過 Neon pooled URL 寫資料：
export DATABASE_URL="Neon pooled connection string"
# 手機同步完成後，呼叫 Render 上的模型產生預測：
export FUNDING_PREDICTION_URL="https://你的服務名稱.onrender.com/api/funding/predict"
# 若在手機排程備份，才需要 Neon direct/unpooled URL：
export BACKUP_DATABASE_URL="Neon direct connection string"
tmux new-session -d -s uploader 'python -u worker.py >> worker.log 2>&1'
```

存檔後設定執行權限：

```sh
chmod +x ~/.termux/boot/start-uploader
```

若已手動開著名為 `uploader` 的 tmux session，開機腳本啟動時可能看到 session 已存在；先停止舊工作或重新開機測試。查看開機後的上傳紀錄：

```sh
tail -n 50 ~/flask-phone/worker.log
```

Termux:Boot 只能在手機重新開機後、使用者解鎖裝置並允許啟動後執行；特定品牌仍可能限制背景程序。若 log 停止更新，先開 Termux 確認程序是否還在，再檢查電池設定與網路。[Termux:Boot](https://github.com/termux/termux-boot) 說明如何從開機腳本啟動程序。

## 8. 同步 Funding Rate 預測資料

`worker.py` 不會收集 ML 預測所需的 Binance 歷史資料。要更新預測資料，另外執行 `funding_prediction.ingest sync`，並設定 Neon `DATABASE_URL`。手機同步完成後，會呼叫 Render 的 `/api/funding/predict`；模型在 Render 上以訓練時固定的 scikit-learn 版本載入。此端點使用與 `/api/upload_data` 相同的 `API_SECRET` 驗證。

### 設定手機同步與遠端預測

在 Neon Console 按 **Connect** 複製 pooled connection string，然後在 Termux 設定下列環境變數（Render 網址與密鑰換成自己的）：

```sh
echo 'export DATABASE_URL="貼上 Neon PostgreSQL connection string"' >> ~/.bashrc
echo 'export FUNDING_PREDICTION_URL="https://你的服務名稱.onrender.com/api/funding/predict"' >> ~/.bashrc
# API_SECRET 已在前面設定過時不要重複新增；它必須與 Render 完全相同。
source ~/.bashrc
```

安裝資料同步需要的 Python 套件：

```sh
python -m pip install requests SQLAlchemy 'psycopg[binary]'
```

Termux 不需要安裝 Pandas 或 scikit-learn 來產生預測；那些套件和模型都在 Render 上執行。這也避免手機端 sklearn 版本與已訓練 joblib 模型不相容。

測試：

```sh
cd ~/flask-phone
python -c 'import requests, sqlalchemy, psycopg; print("SYNC_DEPS_OK")'
python -m funding_prediction.ingest check
python -m funding_prediction.ingest sync
```

成功時應看到 Binance 增量資料與快照更新，接著出現 Render 模型預測結果和 `prediction_count`。若手機已裝了不同版本的 scikit-learn，並不影響遠端預測；不必在手機載入模型。

初次遷移後，Neon DB 已有六個月歷史資料；之後每小時執行 `python -m funding_prediction.ingest sync` 即可增量更新並產生預測。這項命令會連線 Binance 並寫入 Neon PostgreSQL，不需要透過 Flask 上傳 API。

另外開一個 Termux 分頁／tmux 工作排程每小時執行：

```sh
cd ~/flask-phone
tmux new -s funding-sync
while true; do
  python -m funding_prediction.ingest sync >> funding_sync.log 2>&1
  sleep 3600
done
```

用 `Ctrl+B` 再按 `D` 離開 tmux。查看結果：

```sh
tail -n 50 ~/flask-phone/funding_sync.log
```

要開機自動執行，可在第 7 節開機腳本加入一行：

```sh
tmux new-session -d -s funding-sync 'while true; do cd /data/data/com.termux/files/home/flask-phone; python -m funding_prediction.ingest sync >> funding_sync.log 2>&1; sleep 3600; done'
```

開機自動執行時，確保 Termux:Boot 腳本也 export `DATABASE_URL` 和 `FUNDING_PREDICTION_URL`。若同步發生套件或 Neon 連線錯誤，再將同步排程移到電腦或雲端 Linux 環境，並設定相同 `DATABASE_URL`。

### 每週備份 Neon PostgreSQL

備份使用 Neon 的 **direct / unpooled** connection string，不能用 Render 或 Neon 的 pooled URL。Neon 的 `pg_dump` 備份說明也要求使用 direct connection。[Neon pg_dump 備份說明](https://neon.com/docs/manage/backup-pg-dump)

1. Termux 安裝 PostgreSQL 命令列工具，啟用 Android 共用儲存空間：

   ```sh
   pkg install postgresql
   termux-setup-storage
   ```

2. 從 Neon Console 複製 direct/unpooled connection string，設定在 Termux（勿使用 `-pooler` 主機名）：

   ```sh
   echo 'export BACKUP_DATABASE_URL="貼上 Neon direct connection string"' >> ~/.bashrc
   source ~/.bashrc
   pg_dump --version
   ```

3. 先手動建立一份備份，輸出到 Android 共用文件夾；程式會保留最近四份：

   ```sh
   python -m funding_prediction.backup_postgres --directory ~/storage/shared/Documents/funding-prediction-backups --keep 4
   ```

4. 手動成功後，才啟動每週備份工作：

   ```sh
   tmux new -s funding-backup
   while true; do
     python -m funding_prediction.backup_postgres --directory ~/storage/shared/Documents/funding-prediction-backups --keep 4 >> ~/funding-backup.log 2>&1
     sleep 604800
   done
   ```

   按 `Ctrl+B` 再按 `D` 離開。要讓它重開機後也開始，可把同一個 `tmux new-session -d ...` 命令加到 Termux:Boot 腳本；不要在已存在的 session 重複啟動。每週檢查 `~/funding-backup.log`，並定期把備份檔複製到電腦或另一個雲端位置。備份只留在手機，無法防止手機遺失或故障。

## 9. 手機重開機後快速恢復三個常駐工作

重開機會結束所有 tmux 工作。手機重新開機並解鎖後，打開 Termux，確認 `.bashrc` 已設定 `API_SECRET`、`DATABASE_URL`、`FUNDING_PREDICTION_URL` 和 `BACKUP_DATABASE_URL`，再一次啟動三個 tmux 工作階段：

```sh
termux-wake-lock
cd ~/FundingRate-Web
source ~/.bashrc

tmux has-session -t uploader 2>/dev/null || tmux new-session -d -s uploader 'cd ~/FundingRate-Web; python -u worker.py >> worker.log 2>&1'
tmux has-session -t funding-sync 2>/dev/null || tmux new-session -d -s funding-sync 'cd ~/FundingRate-Web; while true; do python -m funding_prediction.ingest sync >> funding_sync.log 2>&1; sleep 3600; done'
tmux has-session -t funding-backup 2>/dev/null || tmux new-session -d -s funding-backup 'cd ~/FundingRate-Web; while true; do python -m funding_prediction.backup_postgres --directory ~/storage/shared/Documents/funding-prediction-backups --keep 4 >> ~/funding-backup.log 2>&1; sleep 604800; done'

tmux ls
```

三個工作分別是：`uploader` 上傳跨交易所費率、`funding-sync` 每小時更新 Binance 資料並請 Render 產生預測、`funding-backup` 每週備份 Neon。`tmux has-session` 會略過已存在的工作，避免重複開啟。

`tmux ls` 應列出這三個 session。查看各工作紀錄：

```sh
tail -n 30 ~/FundingRate-Web/worker.log
tail -n 30 ~/FundingRate-Web/funding_sync.log
tail -n 30 ~/funding-backup.log
```

若有 Termux:Boot 腳本已自動啟動 `uploader`，上述指令會保留它並只啟動缺少的工作。若 shell 回報 `FundingRate-Web` 找不到，先用 `ls ~` 確認專案資料夾名稱，並把指令中的路徑改成實際位置。

## 10. 重新訓練模型的頻率

不要跟著每小時的 `sync` 一起訓練。建議先累積至少 1 個月的線上預測與實際結算配對，再每月檢查一次；若實際 MAE 持續惡化，或市場狀態明顯改變，再提早訓練。重新訓練使用最近六個月資料，仍走時間順序驗證，只有新模型在未參與訓練的測試區間勝過目前模型和 Previous Funding Rate baseline 時才替換。

在 Anaconda base 的 PowerShell、已設定 Neon `DATABASE_URL` 的情況下執行：

```powershell
$env:DATABASE_URL = "貼上 Neon PostgreSQL connection string"
& 'C:\Users\sam\anaconda3\python.exe' -m funding_prediction.training_data
& 'C:\Users\sam\anaconda3\python.exe' -m funding_prediction.model_training
```

檢查 `instance/models/training_summary.json` 的測試指標與 baseline，再將新模型複製到 `funding_prediction/artifacts/funding_model.joblib`，提交 GitHub 讓 Render 重新部署。保留舊模型檔作為回退版本。模型表現穩定時不必為了排程而硬換新模型。

## 11. 上線驗收清單

- Render Deploy Logs 顯示 Gunicorn 啟動，沒有缺少環境變數或資料庫錯誤。
- `/` 與 `/predictions` 都能開啟。
- Termux `worker.py` log 顯示上傳成功；Render 首頁資料更新時間跟著變。
- `/api/funding/overview` 回傳追蹤幣種數與資料更新時間。
- 在設定了相同 PostgreSQL 的地方執行一次 `ingest sync` 後，Dashboard 出現最新預測。
- 手機重新開機後，檢查 `worker.log` 是否再次更新；等一小時後確認 Funding sync 也有成功執行。
- Neon 使用量低於 1 GB，並已將資料定期匯出到自己的電腦或其他儲存位置。

## 12. 常見錯誤

| 現象 | 優先檢查 |
| --- | --- |
| 上傳回 401 | Render 與 Termux 的 `API_SECRET` 不完全一致，或 Render 仍在跑舊部署。 |
| 上傳回 404 | URL 忘記加 `/api/upload_data`，或用錯 Render service 網址。 |
| Render 服務休眠／第一次很慢 | 這是 Free Web Service 閒置後的正常行為；等待喚醒，worker 下一輪會重新上傳。 |
| 網站重啟後首頁短暫空白 | 原首頁快照目前用暫存 SQLite；手機成功上傳後會重建。 |
| `/predictions` 沒有即時預測 | `ingest sync` 尚未排程、Termux 沒有 `DATABASE_URL`，或資料庫 URL 指錯。 |
| Termux 一段時間後停止 | 解除 Termux／Termux:Boot 電池最佳化，確認手機廠商背景限制；重開後查看 log。 |
| 手機同步成功但沒有產生新預測 | 確認 Render 已部署包含 `/api/funding/predict` 的新版，並確認 Termux 有 `FUNDING_PREDICTION_URL`、`API_SECRET`；看 Render Logs 中的預測錯誤。 |

