import time
import json
import os
import inspect
import requests
import logging
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from fetchers import EXCHANGE_IDS, ALL_FETCHERS

try:
    from fetchers import BULK_FETCHERS, SINGLE_QUERY_FETCHERS, BINANCE_FETCHER
except ImportError:
    # Older fetchers.py versions expose ALL_FETCHERS but not the grouped lists.
    # They still work by running all non-Binance fetchers through the bulk path.
    BINANCE_FETCHER = next((item for item in ALL_FETCHERS if item.name == "binance"), None)
    SINGLE_QUERY_FETCHERS = []
    BULK_FETCHERS = [item for item in ALL_FETCHERS if item is not BINANCE_FETCHER]

# ===================== 設定區 =====================

RENDER_UPLOAD_URL = "https://flask-b3p2.onrender.com/api/upload_data"  # 改成你的網址
API_SECRET        = "4132"  
MAX_WORKERS       = 8             
# ==================================================

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s [%(name)s] %(message)s',
    datefmt='%H:%M:%S'
)
worker_logger = logging.getLogger("Worker")
fetcher_logger = logging.getLogger("Fetcher")

def aggregate(raw: dict) -> list:
    agg = {}
    for exchange, items in raw.items():
        for item in items:
            sym = item['symbol']
            if sym not in agg:
                agg[sym] = {'symbol': sym}
                for ex in EXCHANGE_IDS:
                    agg[sym][f'{ex}_rate'] = None
                    agg[sym][f'{ex}_time'] = '-'
            agg[sym][f'{exchange}_rate'] = item['rate']
            agg[sym][f'{exchange}_time'] = item.get('time', '-')
    
    lst = list(agg.values())
    lst.sort(key=lambda x: x.get('binance_rate') if x.get('binance_rate') is not None else float('inf'))
    return lst


def call_fetcher(fetcher, symbols=None):
    """Call both older fetchers.fetch() and newer fetch(top_symbols=...) APIs."""
    fetch_method = fetcher.fetch
    if symbols is not None and "top_symbols" in inspect.signature(fetch_method).parameters:
        return fetch_method(top_symbols=symbols)
    return fetch_method()

import zlib  # 引入 zlib

def upload_to_render(payload: dict):
    try:
        # 1. 將字典轉為 JSON 字串，再轉成 bytes
        json_data = json.dumps(payload).encode('utf-8')
        # 2. 使用 gzip 壓縮
        compressed_data = zlib.compress(json_data)
        
        worker_logger.info(f"原始大小: {len(json_data)} bytes, 壓縮後: {len(compressed_data)} bytes")

        res = requests.post(
            RENDER_UPLOAD_URL,
            data=compressed_data,  # 注意這裡改用 data 傳送 bytes
            headers={
                'X-Api-Key': API_SECRET,
                'Content-Encoding': 'gzip',  # 告訴伺服器這是壓縮過的
                'Content-Type': 'application/json'
            },
            timeout=60 # 推送大資料建議增加 timeout
        )
        if res.status_code == 200:
            worker_logger.info(f"✅ 上傳成功 ({len(payload['data'])} 筆)")
        else:
            worker_logger.error(f"❌ 上傳失敗: {res.status_code} {res.text[:200]}")
    except Exception as e:
        worker_logger.error(f"❌ 上傳錯誤: {e}")

def get_sleep_seconds():
    """計算距離下一個目標分鐘 (:05, :10, ..., :55) 的秒數，跳過 :00"""
    now = datetime.now()
    current_minute = now.minute
    
    # 目標分鐘清單 (5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55)
    target_minutes = [6, 12, 18, 24, 30, 36, 42, 47, 52, 55]
    
    next_target = None
    for tm in target_minutes:
        if tm > current_minute:
            next_target = tm
            break
            
    if next_target is None:
        # 如果當前已經超過 55 分，則目標是「下一小時」的 05 分 (跳過 00)
        next_run = now.replace(minute=5, second=0, microsecond=0) + timedelta(hours=1)
    else:
        next_run = now.replace(minute=next_target, second=0, microsecond=0)
        
    wait_seconds = (next_run - now).total_seconds()
    return wait_seconds, next_run.strftime('%H:%M:%S')

def main():
    if not RENDER_UPLOAD_URL or not API_SECRET:
        worker_logger.error("請先設定 RENDER_UPLOAD_URL 與 API_SECRET 環境變數。")
        return
    if not BINANCE_FETCHER:
        worker_logger.error("錯誤：在 fetchers.py 中找不到 BinanceFetcher。")
        return

    worker_logger.info(f"Worker (定時抓取版) 啟動，抓取時間點: 每小時的 05, 10...55 分 (跳過 00 分)")

    while True:
        try:
            # 1. 計算休眠時間
            sleep_time, next_time_str = get_sleep_seconds()
            worker_logger.info(f"等待中... 下一次抓取時間預計為: {next_time_str} (約 {int(sleep_time)} 秒後)")
            
            # 如果計算出來要休息的時間太短(例如剛跑完不到1秒)，強制休息一下避免死循環
            if sleep_time < 1: sleep_time = 1
            

            worker_logger.info(f"=== 時間到 ({datetime.now().strftime('%H:%M:%S')})，開始抓取 ===")
            raw_data = {}
            
            # --- 步驟 1: 抓取 Binance ---
            binance_data = BINANCE_FETCHER.fetch()
            raw_data[BINANCE_FETCHER.name] = binance_data
            
            # --- 步驟 2: 分析 Top 5 ---
            top_5_symbols = []
            if binance_data:
                negative_rates = sorted(
                    [item for item in binance_data if item.get('rate', 0) < 0],
                    key=lambda x: x['rate']
                )
                top_5_symbols = [item['symbol'] for item in negative_rates[:5]]
            worker_logger.info(f"  分析完成，Top 5 負費率: {top_5_symbols}")

            # --- 步驟 3: 並行抓取其他交易所 ---
            def run_fetcher(fetcher, symbols=None):
                try:
                    data = call_fetcher(fetcher, symbols)
                    return fetcher.name, data
                except Exception as e:
                    fetcher_logger.error(f"  [{fetcher.name}] 失敗: {e}")
                    return fetcher.name, []

            with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
                futures = {}
                for f in BULK_FETCHERS:
                    futures[executor.submit(run_fetcher, f)] = f.name
                for f in SINGLE_QUERY_FETCHERS:
                    futures[executor.submit(run_fetcher, f, top_5_symbols)] = f.name
                
                for future in as_completed(futures):
                    name, data = future.result()
                    raw_data[name] = data

            # --- 聚合與上傳 ---
            final_list = aggregate(raw_data)
            stats = {ex: len(raw_data.get(ex, [])) for ex in EXCHANGE_IDS}
            
            payload = {
                "updated_at": datetime.now().strftime('%H:%M:%S'),
                "data": final_list,
                "exchange_stats": stats
            }
            upload_to_render(payload)
            time.sleep(sleep_time)
        except Exception as e:
            worker_logger.error(f"主迴圈發生嚴重錯誤: {e}", exc_info=True)
            time.sleep(10) # 發生錯誤休息 10 秒再重試

if __name__ == "__main__":
    main()
