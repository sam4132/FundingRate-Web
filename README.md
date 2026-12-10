# Funding Rate AI Assistant

以跨交易所加密貨幣資金費率聚合網站為基礎，加入 Gemini AI 助理。使用者可以用自然語言查詢指定幣種、比較交易所費率、掃描全市場資料，或檢索資金費率套利知識。

此專案是面試展示用的 AI 分析 MVP，不會自動下單，也不保證套利獲利。

## 功能

- 聚合多家交易所永續合約資金費率，統一資料格式並提供網頁查詢、搜尋、篩選及排序。
- 使用 SQLite 儲存最新幣種資料快照，手機端維持原有定期抓取與 HTTP POST 上傳流程。
- 使用 Google Gemini 官方 Python SDK，透過 Function Calling 讓模型選擇後端工具。
- 自行實作有回合上限的 Agent Loop，將工具執行結果回傳 Gemini，再由模型整理回答。
- 使用 Gemini Embedding、ChromaDB 與 Markdown 知識文件建立 RAG 搜尋流程。
- 提供網頁聊天介面，對話紀錄保存在使用者瀏覽器的 `localStorage`。

## 系統架構

```mermaid
flowchart LR
    Phone[手機端 Fetch] -->|POST 最新快照| Flask[Flask Backend]
    Flask --> SQLite[(SQLite 資金費率資料庫)]
    Browser[Web 前端] -->|聊天問題| Flask
    Flask --> Agent[Gemini Agent Loop]
    Agent -->|Function Call| Tools[Python 工具]
    Tools --> SQLite
    Tools --> RAG[RAG 搜尋工具]
    RAG --> Chroma[(ChromaDB)]
    Docs[Markdown 知識文件] --> Embedding[Gemini Embedding]
    Embedding --> Chroma
    Chroma --> RAG
    Tools -->|Function Result| Agent
    Agent --> Gemini[Gemini API]
    Gemini --> Agent
    Agent --> Flask
    Flask --> Browser
```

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

## 專案結構

```text
flask-phone/
├── ai_agent.py             # Gemini Agent、工具定義與 Agent Loop
├── flask_app.py            # Flask 頁面與 API routes
├── rate_database.py        # SQLite 初始化、資料更新與查詢
├── rag_store.py            # Markdown chunking、Embedding、ChromaDB 搜尋
├── fetchers.py             # 原有手機端資料抓取程式
├── requirements.txt
├── templates/
│   └── index.html          # 費率網站與 AI 聊天介面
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

開啟 `http://127.0.0.1:5000`。手機端資料上傳後，網頁費率表及 AI 查詢才會有最新資料。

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

在 Render Environment 設定 `GEMINI_API_KEY` 和 `API_SECRET`。如果 `flask-phone` 是 repository 的子目錄，將 Render Root Directory 設為 `flask-phone`。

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
