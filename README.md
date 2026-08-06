# FundingRate web

跨交易所資費聚合，將多家加密貨幣交易所的資費資料統一整理並呈現在 Web 。
支援 Binance、Bybit、OKX、Bitget、Gate、KuCoin、MEXC 等多家主流交易所。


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



### 1. 安裝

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
或是造訪託管於Render的網站(為節省資源已關閉大部分交易所的資費獲取)
```text
https://flask-b3p2.onrender.com/
```
### 4. 啟動背景 Worker

如果你需要定時抓取並上傳資料，可額外啟動 worker：

```bash
python core/worker.py
```


## 注意事項

- 若要使用部分交易所 API，可能需要額外的環境或網路權限。
- 某些交易所的 API 回傳格式可能會因更新而變動，請視實際情況調整 fetcher 邏輯。
- 目前專案以 Flask 為基礎，適合用於本機開發或輕量型服務部署。
