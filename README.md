# Funding Rate AI Assistant

跨交易所資金費率監控網站，提供 Gemini AI 助理與 Binance Funding Rate 預測。手機端程式收集交易所費率並上傳至 Flask；預測資料收集器則整理 Binance 歷史市場資料、產生特徵並預測下一次實際結算資費。

## 功能

- **跨交易所費率監控：**顯示多家交易所的資金費率與結算時間，支援搜尋、排序、正負資費篩選及套利價差篩選。
- **Gemini AI 助理：**透過 Function Calling 查詢費率、比較交易所及掃描市場；以 ChromaDB 搜尋套利知識文件。
- **Funding Rate 預測：**使用 Binance 歷史結算、Premium Index、現貨與永續合約資料，預測下一次實際結算 Funding Rate。
- **預測 Dashboard：**顯示追蹤幣種、最新預測、模型測試集指標、歷史實際資費及預測與結算結果比較。

## 系統架構

```mermaid
flowchart LR
    Exchanges[交易所 API] --> Phone[Termux worker.py]
    Phone -->|POST /api/upload_data| Flask[Flask 網站]
    Flask --> RatesDB[(SQLite 最新費率快照)]
    Browser[瀏覽器] --> Flask

    Binance[Binance 公開 API] --> Ingest[funding_prediction.ingest]
    Ingest -->|歷史資料與快照| PredictionDB[(PostgreSQL 或 SQLite)]
    Ingest -->|可選：POST 預測請求| Flask
    Flask -->|固定版本模型| Predictor[預測服務]
    Predictor --> PredictionDB

    Flask --> Gemini[Gemini API]
    Flask --> Chroma[ChromaDB 知識索引]
```

## 網站資料流程

1. `worker.py` 透過 `fetchers.py` 呼叫已啟用的交易所 Fetcher、合併各交易所資料。
2. worker 定期將快照送到 Flask 的 `POST /api/upload_data`，以 `X-Api-Key` 驗證；支援 JSON 與 gzip 資料。
3. Flask 將最新快照寫入 SQLite，網站透過 `GET /api/rates` 顯示費率與更新時間。
4. Gemini Agent 依問題選擇後端工具，查詢現有資料或檢索知識文件；工具不會直接下單。

## Funding Rate 預測

### 收集資料

資料來源為 Binance 官方公開 API。程式依市值排名清單篩除穩定幣，再保留同時具有 Binance 現貨與 USDⓈ-M USDT 永續合約的資產；符合數量會隨排名清單和 Binance 上架狀態變動。

- 最近六個月的 1 小時現貨與永續合約 OHLCV K 線。
- 5 分鐘 Premium Index K 線。
- 1 小時 Index Price 與 Mark Price。
- 官方歷史實際 Funding Rate。
- 當下 Funding Rate API 回應快照，獨立保存並記錄快照時間、下次結算時間。Binance `lastFundingRate` 欄位會保留原始語義，不當成已確認的下一期結算值。

資料表包括 `tracked_symbols`、`spot_klines`、`futures_klines`、`premium_index_klines`、`index_price_klines`、`mark_price_klines`、`funding_history`、`funding_snapshots`、`predictions` 及 `model_evaluations`。K 線、結算、快照以時間與幣種鍵值避免重複寫入。

### 特徵與模型

特徵共 37 項，包含近期實際資費及其平均與波動度、Premium Index 與現貨／永續價格基差、1／4／8 小時報酬率、波動度、成交量變化，以及 BTC／ETH 市場背景。特徵只使用預測時間點以前已完成的資料；標籤是該時間點之後的下一筆實際結算 Funding Rate。

比較 Previous Funding Rate baseline、Linear Regression、Random Forest 與 Gradient Boosting，並評估跨幣種共用模型和個別幣種模型。資料按時間切分為訓練、驗證與測試區間，不使用隨機切分；以 MAE、RMSE、R² 和 Median Absolute Error 比較結果。模型 bundle 位於 `funding_prediction/artifacts/funding_model.joblib`，服務端模型版本需與訓練模型所用版本一致。

### 訓練與更新模型

在已收集歷史資料的環境，設定對應資料庫後執行：

```bash
python -m funding_prediction.training_data
python -m funding_prediction.model_training
```

訓練摘要與模型先寫入 `instance/models/`。檢查測試集指標及 baseline 後，若新模型表現較好，再將 `instance/models/funding_model.joblib` 複製至 `funding_prediction/artifacts/funding_model.joblib` 並重新部署。不要只因為訓練完成就替換線上模型。

### 增量更新與預測

```bash
python -m funding_prediction.ingest init-db
python -m funding_prediction.ingest backfill
python -m funding_prediction.ingest check
python -m funding_prediction.ingest sync
```

`backfill` 下載最近六個月資料；`sync` 增量更新市場資料與快照、更新已結算預測的實際值、產生新預測，並清除六個月以前的時序與預測資料。可單獨執行清理：

```bash
python -m funding_prediction.ingest cleanup
```

模型推論可在同步程式的執行環境進行；若設定 `FUNDING_PREDICTION_URL`，同步完成後會呼叫該服務的 `/api/funding/predict`，由 Flask 使用服務端模型版本產生預測。請同時設定相同的 `API_SECRET`。此方式可讓 Termux 不必載入與模型版本不相符的 scikit-learn 套件。

### Dashboard 與預測 API

- `/predictions`：Funding Rate 預測頁面。
- `GET /api/funding/overview`：追蹤幣種、資料時間與模型評估摘要。
- `GET /api/funding/predictions`：最新預測。
- `GET /api/funding/evaluations`：模型測試集指標。
- `GET /api/funding/history?symbol=BTCUSDT`：實際資費與已結算預測比較。
- `POST /api/funding/predict`：產生最新預測，需使用 `X-Api-Key`，金鑰與 `API_SECRET` 相同。

### PostgreSQL 與備份

設定 `DATABASE_URL` 可將預測資料存入 PostgreSQL；本機預設使用 `instance/funding_prediction_day1.sqlite3`（若不存在則使用 `instance/funding_prediction.sqlite3`）。上線環境應使用持久化 PostgreSQL，而不是將唯一副本存放在服務的暫存檔案系統。

可將本機 SQLite 資料遷移至 `DATABASE_URL` 指定的 PostgreSQL：

```bash
python -m funding_prediction.migrate_sqlite --source instance/funding_prediction_day1.sqlite3
```

建立 PostgreSQL 壓縮備份需安裝 `pg_dump`，並設定 direct/unpooled 連線字串：

```bash
python -m funding_prediction.backup_postgres --keep 4
```

備份檔預設放在使用者家目錄下的 `funding_prediction_backups`，保留最近四份。請另存到執行裝置以外的位置。

## Gemini Agent 與知識檢索

Gemini 透過 Function Calling 選擇 Flask 後端工具，Agent Loop 最多執行三回合工具呼叫：

| 工具 | 功能 |
| --- | --- |
| `get_funding_rates` | 查詢指定幣種在各交易所的費率與結算時間。 |
| `compare_exchanges` | 比較交易所間的最高、最低費率與價差。 |
| `query_all_symbols` | 搜尋、篩選與排序目前市場快照。 |
| `search_arbitrage_knowledge` | 從套利知識庫檢索相關內容。 |

知識文件位於 `knowledge_base/`。首次需要檢索時，後端使用 Gemini Embedding 建立或更新 ChromaDB 索引；索引可由 Markdown 文件重建。聊天紀錄保存在使用者瀏覽器的 `localStorage`。

## 專案結構

```text
flask-phone/
├── flask_app.py
├── fetchers.py
├── worker.py
├── rate_database.py
├── ai_agent.py
├── rag_store.py
├── requirements.txt
├── funding_prediction/
│   ├── binance_client.py
│   ├── ingest.py
│   ├── database.py
│   ├── training_data.py
│   ├── model_training.py
│   ├── predictor.py
│   ├── migrate_sqlite.py
│   ├── backup_postgres.py
│   ├── market_cap_snapshot.py
│   └── artifacts/funding_model.joblib
├── templates/
│   ├── index.html
│   └── predictions.html
└── knowledge_base/
    ├── 01_funding_rate_arbitrage.md
    ├── 02_perpetual_funding_rate_mechanics.md
    └── 03_crypto_derivatives_risk_and_execution.md
```

## 本機執行

建議使用 Python 3.10 以上版本。建立虛擬環境並安裝相依套件：

```bash
python -m venv .venv
pip install -r requirements.txt
```

設定環境變數：

```text
GEMINI_API_KEY=Google AI Studio API Key
API_SECRET=手機上傳及預測 API 使用的驗證密鑰
DATABASE_URL=選用；PostgreSQL 連線字串
FUNDING_PREDICTION_URL=選用；部署後的 /api/funding/predict 網址
```

可選設定：

| 環境變數 | 用途 |
| --- | --- |
| `GEMINI_MODEL` | Gemini 文字模型。 |
| `GEMINI_EMBEDDING_MODEL` | RAG Embedding 模型。 |
| `RATES_DB_PATH` | 原網站 SQLite 快照資料庫路徑。 |
| `FUNDING_CACHE_DB_PATH` | 預測頁面本地 SQLite 快取路徑；預設位於系統暫存目錄，快取可由 PostgreSQL 重建。 |
| `CHROMA_DB_PATH` | ChromaDB 索引路徑。 |
| `AI_CHAT_LIMIT_PER_MINUTE` | 每個 Flask 程序的 AI 請求上限。 |
| `FUNDING_MODEL_PATH` | 覆寫預設 Funding Rate 模型檔路徑。 |

啟動網站：

```bash
python flask_app.py
```

開啟 `http://127.0.0.1:5000`。本機 Flask 與手機 worker 可分開執行；worker 的上傳網址需指向 Flask 服務。

## Render 部署

Render Web Service 設定：

**Build Command**

```bash
pip install -r requirements.txt
```

**Start Command**

```bash
gunicorn --timeout 90 --bind 0.0.0.0:$PORT flask_app:app
```

在 Render Environment 設定 `API_SECRET`、`DATABASE_URL`，以及使用 Gemini 功能時的 `GEMINI_API_KEY`。資料收集器與 Flask 服務必須使用同一個 `DATABASE_URL`。Render 免費 Web Service 的檔案系統是暫存的；預測歷史應存到 PostgreSQL。原網站首頁只保存最新一批 SQLite 快照，服務重啟後會由手機下一次上傳重新填入。

## 安全與使用範圍

- 不要將 Gemini API Key、資料庫連線字串或其他私人憑證提交至 GitHub。
- 手機上傳與預測請求使用 `X-Api-Key` 驗證；Render 的 `API_SECRET` 必須與請求端設定一致。
- 本網站提供市場資訊與模型預測，不會自動下單。套利價差未包含完整手續費、滑價、部位與交易所風險計算。
