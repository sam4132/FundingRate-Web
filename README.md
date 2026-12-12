# Funding Rate AI Assistant

這是一個跨交易所加密貨幣資金費率聚合網站，並在原有網站上整合 Gemini AI 助理。Python Fetcher 從 Binance、Bybit、OKX、Bitget、Gate、KuCoin、MEXC 等交易所取得永續合約資金費率，將不同 API 格式統一整理後傳送至 Flask。網站提供費率搜尋、篩選、排序與資料視覺化；AI 助理則讓使用者以自然語言查詢指定幣種、比較交易所費率、掃描全市場或檢索套利知識。

此專案是面試展示用的 AI 分析 MVP，不會自動下單，也不保證套利獲利。

## 功能

- **跨交易所資料聚合：**透過 Python Fetcher 呼叫多家交易所 API，整理費率及結算時間等欄位，並依幣種合併資料。
- **Web 資費監控：**使用 Flask 提供資料 API，前端呈現各幣種的跨交易所費率與結算時間，支援搜尋、正／負費率篩選、套利篩選及依交易所費率排序。
- **資料接收與儲存：**手機端維持原有定期抓取與 HTTP POST 上傳流程；Flask 接收最新快照並使用 SQLite 儲存。
- **Binance 資費預測：**以歷史結算、5 分鐘 Premium Index、Index/Mark 價格與 37 項特徵預測下一次 Funding Rate，並於 `/predictions` 顯示模型回測與最新預測。
- 使用 Google Gemini 官方 Python SDK，透過 Function Calling 讓模型選擇後端工具。
- 自行實作有回合上限的 Agent Loop，將工具執行結果回傳 Gemini，再由模型整理回答。
- 使用 Gemini Embedding、ChromaDB 與 Markdown 知識文件建立 RAG 搜尋流程。
- 提供網頁聊天介面，對話紀錄保存在使用者瀏覽器的 `localStorage`。

## 系統架構

```mermaid
flowchart LR
    Exchanges[交易所 API] --> Fetcher[Python Fetcher<br/>並行抓取與格式統一]
    Fetcher -->|依幣種聚合後 POST| Flask[Flask Backend]
    Flask -->|原子更新最新快照| SQLite[(SQLite 資費資料庫)]
    Browser[Web 網站] -->|GET /api/rates| Flask
    Flask -->|JSON 費率資料| Browser
    Browser -->|POST /api/ai/chat| Flask
    Flask --> Agent[Gemini Agent Loop]
    Agent -->|Function Call| Tools[Python 工具]
    Tools -->|查詢／篩選| SQLite
    SQLite -->|費率資料| Tools
    Tools -->|RAG 搜尋| Chroma[(ChromaDB)]
    Docs[Markdown 知識文件] --> Embedding[Gemini Embedding]
    Embedding --> Chroma
    Chroma -->|相關知識段落| Tools
    Tools -->|Function Result| Agent
    Agent <-->|模型請求與回覆| Gemini[Gemini API]
    Agent -->|AI 回答| Flask
    Flask --> Browser
```

## 原有網站資料流程

1. 手機端 `fetchers.py` 定期並行呼叫各交易所 API；目前抓取週期設定為 60 秒，Fetcher 失敗時該交易所回傳空結果，不會阻止其他交易所完成抓取。
2. Python 依 `symbol` 合併資料，統一成每個幣種一筆的格式，例如 `binance_rate`、`binance_time`、`bybit_rate`、`bybit_time`。缺少該交易所資料時以空值表示。
3. 手機端將資料快照 POST 到 Flask 的 `/api/upload_data`。Flask 支援原有 JSON 上傳及 gzip 壓縮資料，並使用 `X-Api-Key` 驗證。
4. Flask 將每個幣種寫入 SQLite。前端透過 `/api/rates` 取得 JSON，更新費率表格、資料筆數及更新時間。
5. 網頁提供幣種搜尋、正／負費率篩選、套利篩選、點選交易所欄位排序及手動刷新。

手機端 Fetcher 負責取得交易所資料；Flask 負責接收、保存及提供資料。AI 功能直接使用 Flask 中的資料庫與知識庫，不會額外呼叫交易所 API。

## Binance Funding Rate 預測

預測資料收集、特徵、訓練與上線指令集中在 [`funding_prediction/README.md`](funding_prediction/README.md)。網站啟動後可由 `/predictions` 查看最新預測；執行 `python -m funding_prediction.ingest sync` 會增量更新資料、保存 Funding Rate 快照、配對已結算結果並嘗試產生新預測。Render 上請為預測模組設定持久化 PostgreSQL `DATABASE_URL`，本機 SQLite 可用 `funding_prediction.migrate_sqlite` 複製到該資料庫。

## Agent 工具

Gemini 會依使用者問題選擇工具。實際資料讀取與 Python 函式執行都在 Flask 後端完成，模型不會直接執行程式碼。

| 工具 | 功能 |
| --- | --- |
| `get_funding_rates` | 查詢指定幣種在各交易所的最新費率與結算時間。 |
| `compare_exchanges` | 比較指定幣種的最高費率、最低費率及費率價差。 |
| `query_all_symbols` | 從 SQLite 掃描全市場幣種，可依幣種、交易所、正負費率篩選與排序，並以分頁控制回傳量。 |
| `search_arbitrage_knowledge` | 從 ChromaDB 檢索套利策略、資金費率機制及交易風險相關內容。 |

Agent Loop 最多執行 3 回合工具呼叫，以限制單次請求的循環及延遲。工具目前以查詢和分析為主；專案沒有自動下單功能，也沒有完整手續費、滑價與歷史回測計算器。

## RAG 知識庫

知識文件位於 `knowledge_base/`：

- `01_funding_rate_arbitrage.md`：期現套利、跨交易所資費價差套利、結算時間差策略。
- `02_perpetual_funding_rate_mechanics.md`：永續合約與資金費率機制、結算週期及資料欄位。
- `03_crypto_derivatives_risk_and_execution.md`：衍生品套利風險、交易成本與執行管理。

第一次有問題觸發知識搜尋時，後端會讀取 Markdown、依標題與長度切分文字，使用 Gemini Embedding 建立向量，再儲存至 ChromaDB。查詢時會將問題轉成向量，取回相關段落並交給 Gemini 作答。Markdown 文件是知識來源，ChromaDB 是可重建的索引。

## 技術架構

- **Backend：** Python、Flask、Gunicorn
- **LLM 與 Embedding：** Google Gemini API、`google-genai`
- **Function Calling：** Gemini Function Calling + 自製 Agent Loop
- **RAG：** Markdown、Gemini Embedding、ChromaDB
- **資料庫：** SQLite（Python 內建 `sqlite3`）
- **Frontend：** HTML、CSS、JavaScript
- **資料來源：** 手機端程式抓取交易所 API，並將結果上傳至 Flask

### 原有網站與 AI 的分工

| 元件 | 負責工作 |
| --- | --- |
| Python Fetcher | 並行呼叫交易所 API、整理欄位、依幣種聚合並上傳快照。 |
| Flask | 提供網站頁面、接收手機端資料、提供費率查詢 API 與 AI 聊天 API。 |
| SQLite | 儲存最新一批幣種費率及資料更新資訊。 |
| JavaScript 前端 | 顯示費率表格、搜尋篩選與排序，並提供 AI 聊天介面。 |
| Gemini Agent | 判斷要使用的工具，將工具結果整理為自然語言回答。 |
| ChromaDB | 儲存並搜尋套利知識文件的向量索引。 |

## 專案結構

```text
flask-phone/
├── fetchers.py             # 手機端／本機執行的交易所資料 Fetcher 與聚合
├── flask_app.py            # Flask 頁面、資料 API 與 AI 聊天 API
├── rate_database.py        # SQLite 初始化、資料更新與查詢
├── funding_prediction/     # Binance 資金費率預測資料收集與資料庫
│   ├── binance_client.py   # Binance 公開市場資料 API
│   ├── ingest.py           # 市值快照交集、歷史回補、增量更新、完整性檢查
│   ├── database.py         # SQLite / PostgreSQL 資料表
│   ├── training_data.py    # 歷史與即時 37 項特徵
│   ├── model_training.py   # 時間序列驗證與模型訓練
│   ├── predictor.py        # 最新預測與結算結果更新
│   ├── migrate_sqlite.py   # 複製本機 SQLite 資料到 DATABASE_URL
│   ├── market_cap_snapshot.py # 使用者提供的市值排名與穩定幣排除清單
│   └── artifacts/          # Dashboard 使用的版本化模型
├── templates/
│   ├── index.html          # 跨交易所費率監控與 AI 聊天介面
│   └── predictions.html    # Binance Funding Rate 預測 Dashboard
├── ai_agent.py             # Gemini Agent、工具定義與 Agent Loop
├── rag_store.py            # Markdown chunking、Embedding、ChromaDB 搜尋
├── requirements.txt
└── knowledge_base/
    ├── 01_funding_rate_arbitrage.md
    ├── 02_perpetual_funding_rate_mechanics.md
    └── 03_crypto_derivatives_risk_and_execution.md
```

## 本機執行

建議使用 Python 3.10 以上版本。

```bash
cd flask-phone
python -m venv .venv
```

啟用虛擬環境後安裝依賴：

```bash
pip install -r requirements.txt
```

設定必要環境變數：

```text
GEMINI_API_KEY=你的 Google AI Studio API Key
API_SECRET=手機端上傳資料時使用的高強度隨機密鑰
```

選用設定：

| 環境變數 | 預設值 | 用途 |
| --- | --- | --- |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Gemini 文字模型。可依 Google AI Studio 中可用的模型設定。 |
| `GEMINI_EMBEDDING_MODEL` | `gemini-embedding-001` | RAG 使用的 Embedding 模型。 |
| `RATES_DB_PATH` | 系統暫存目錄中的 `funding_rates.sqlite3` | SQLite 檔案路徑。 |
| `CHROMA_DB_PATH` | 系統暫存目錄中的 `funding-rate-chroma` | ChromaDB 索引路徑。 |
| `AI_CHAT_LIMIT_PER_MINUTE` | `4` | 每個 Flask 程序每分鐘接受的 AI 請求數上限。 |

啟動本機 Flask 開發伺服器：

```bash
python flask_app.py
```

開啟 `http://127.0.0.1:5000`。若手機端 Fetcher 尚未上傳資料，網頁費率表和即時費率查詢工具會是空資料；可沿用原有手機端上傳流程提供資料。Fetcher 與 Flask 可分開執行，手機端程式中的上傳 URL 和驗證設定需指向目前 Flask 服務。

## API

### `POST /api/upload_data`

手機端上傳最新資料。需使用 `X-Api-Key` header，其值需與後端 `API_SECRET` 相同。可使用原本的 JSON 上傳格式，也支援 `Content-Encoding: gzip`。

### `GET /api/rates`

回傳目前 SQLite 中的費率資料、資料筆數、更新時間、狀態及交易所統計資訊。

### `POST /api/ai/chat`

請求範例：

```json
{
  "message": "比較目前 BTC 在不同交易所的資金費率",
  "history": []
}
```

成功時回傳 `answer` 與 `tool_calls`；額度限制時回傳 HTTP 429，Gemini 暫時無法服務時會回傳相應錯誤狀態。

## Render 部署

若 GitHub repository 根目錄就是本專案資料夾，Render 的 Build Command 設定為：

```bash
pip install -r requirements.txt
```

Start Command：

```bash
gunicorn --timeout 90 --bind 0.0.0.0:$PORT flask_app:app
```

在 Render Environment 設定 `GEMINI_API_KEY`、`API_SECRET` 和預測模組使用的持久化 PostgreSQL `DATABASE_URL`。Render Web Service 與 Termux 上的 `funding_prediction.ingest sync` 必須指向同一個資料庫。既有 SQLite 歷史資料可按 [`funding_prediction/README.md`](funding_prediction/README.md) 的遷移步驟複製；模型 bundle 已隨程式放在 `funding_prediction/artifacts/`。如果 `flask-phone` 是 repository 的子目錄，將 Render Root Directory 設為 `flask-phone`。

### Render 資料持久化注意事項

Render 免費 Web Service 使用暫存檔案系統，SQLite 與 ChromaDB 本機檔案可能在重啟、休眠或重新部署後消失。手機下一次上傳會重新填入最新費率快照；RAG 索引可從 GitHub 中的 Markdown 文件重建。若要保留本機資料庫檔案，需使用支援 Persistent Disk 的 Render 方案，並將 `RATES_DB_PATH`、`CHROMA_DB_PATH` 設為掛載磁碟下的路徑。詳見 [Render Free 計畫限制](https://render.com/docs/free) 與 [Persistent Disks](https://render.com/docs/disks)。

## 安全注意事項

- 不要將 Gemini API Key、`.env` 或任何個人憑證提交到 GitHub。
- 公開 repository 前，請確認手機端 `fetchers.py` 和 Flask Backend 沒有硬編碼的上傳密鑰。將現有密鑰輪替為高強度隨機值，並使用環境變數管理；若密鑰曾公開，應立即輪替。
- 手機端上傳使用 `X-Api-Key` 驗證。請確保手機端與 Render 環境變數設定一致。
- Gemini API Key 僅由 Flask Backend 使用，前端不會直接呼叫 Gemini API。

## 限制

- 本專案是資金費率資訊與知識檢索助理，不會自動交易或下單。
- 費率會隨時間改變；查詢結果以最近一次手機端成功上傳的資料為準。
- 費率價差不等於套利淨利。完整淨利仍需納入結算時點、部位名目價值、交易費、滑價、資金費變動及交易所規則。
- Gemini 免費額度、模型可用性與速率限制依 Google AI Studio 專案及當前政策為準。

## Disclaimer

本專案僅供學習、研究與技術展示，不構成投資建議。加密貨幣衍生品交易具有高風險，請自行確認交易所規則與風險。
