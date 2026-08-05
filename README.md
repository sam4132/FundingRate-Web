# YieldLens

YieldLens 是一個輕量化的跨交易所資費（Funding Rate）聚合系統，目標是將多家加密貨幣交易所的資費資料統一整理並呈現在 Web 儀表板與 API 介面中，方便使用者快速比對並找出潛在的套利機會。

## 功能特色

- 多交易所支援：支援 Binance、Bybit、OKX、Bitget、Gate、KuCoin、MEXC 等多家主流交易所。
- 併發抓取：透過多執行緒方式提高資料更新效率。
- 資料標準化：將不同交易所的交易對命名、資費欄位與結算時間統一化處理。
- 即時儀表板：透過前端頁面快速顯示各幣種在不同交易所的資費差異。
- API 輸出：可直接透過 JSON API 取得整理後的資料。

## 專案結構

```text
.
├── core/
│   ├── app.py         # Flask 主程式
│   ├── config.py      # 環境變數與系統設定
│   ├── fetchers.py    # 各交易所 API 擷取邏輯
│   └── worker.py      # 背景抓取與上傳工作程式
├── web/
│   └── templates/
│       └── index.html # Web 儀表板模板
├── requirements.txt   # Python 依賴套件
└── README.md          # 專案說明文件
```

## 快速開始

### 1. 安裝依賴

```bash
pip install -r requirements.txt
```

### 2. 建立環境變數設定

可以在專案根目錄建立 `.env` 檔，內容可參考以下範例：

```env
PORT=5000
API_SECRET=your_super_secret_key
UPLOAD_URL=http://localhost:5000/api/upload_data
MAX_WORKERS=8
UPDATE_INTERVAL=120
ACTIVE_EXCHANGES=binance,bybit,okx,bitget
BITRUE_API_KEY=
BITRUE_API_SECRET=
```

### 3. 啟動 Web 服務

```bash
python core/app.py
```

啟動後可以在瀏覽器中開啟：

```text
http://localhost:5000
```

### 4. 啟動背景 Worker

如果你需要定時抓取並上傳資料，可額外啟動 worker：

```bash
python core/worker.py
```

## API 說明

### 取得資費資料

端點：

```http
GET /api/rates
```

回傳範例：

```json
{
  "count": 150,
  "updated_at": "12:00:00",
  "status": "updated",
  "exchange_stats": {
    "binance": 160,
    "okx": 120,
    "bybit": 130
  },
  "data": [
    {
      "symbol": "BTC",
      "binance_rate": 0.0001,
      "okx_rate": 0.00015,
      "bybit_rate": 0.0001,
      "binance_time": "12:00:00",
      "okx_time": "12:00:00",
      "bybit_time": "12:00:00"
    }
  ]
}
```

## 主要設定項目

- `PORT`：Web 伺服器埠號
- `API_SECRET`：API 驗證金鑰
- `UPLOAD_URL`：Worker 上傳資料的目標 URL
- `MAX_WORKERS`：並行抓取的最大執行緒數
- `UPDATE_INTERVAL`：主程式更新間隔（秒）
- `ACTIVE_EXCHANGES`：啟用的交易所清單

## 使用情境

這個專案適合以下使用場景：

- 監控多家交易所的 Funding Rate 變化
- 建立跨所比較儀表板
- 對資費差異做快速篩選與分析
- 作為加密貨幣衍生性商品套利研究的資料來源

## 注意事項

- 若要使用部分交易所 API，可能需要額外的環境或網路權限。
- 某些交易所的 API 回傳格式可能會因更新而變動，請視實際情況調整 fetcher 邏輯。
- 目前專案以 Flask 為基礎，適合用於本機開發或輕量型服務部署。