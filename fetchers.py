bitrue_key = "f84e74f9da65e6b78c73f1c36767e8fcd569db820397ba6190f064e596459703"

bitrue_secret = "4159b10f20c75e03d73160353e84c74c1ecda3778c6ee50f047386578da7b20c"
import hmac
import hashlib
import time
import requests
import logging
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

# ===================== 設定區 =====================
RENDER_UPLOAD_URL = "https://flask-b3p2.onrender.com/api/upload_data"  # 改成你的網址
API_SECRET        = "4132"        # 跟 Render 設定一樣
UPDATE_INTERVAL   = 60            # 秒，每輪間隔
MAX_WORKERS       = 6             # 同時跑幾個交易所（手機建議 4~8）
# ==================================================

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s',
    datefmt='%H:%M:%S'
)
logger = logging.getLogger("Worker")


# ─── 共用工具 ──────────────────────────────────────────────────────────────────

def get_tw_time(ts_ms=None):
    if not ts_ms:
        return '-'
    try:
        dt = datetime.fromtimestamp(int(ts_ms) / 1000, timezone.utc) + timedelta(hours=8)
        return dt.strftime('%H:%M:%S')
    except:
        return '-'

def strip_usdt(symbol: str) -> str:
    for sep in ['/', '-', '_']:
        if sep in symbol:
            return symbol.split(sep)[0]
    return symbol[:-4] if symbol.endswith('USDT') else symbol

def safe_get(url, params=None, timeout=12, headers=None):
    try:
        r = requests.get(url, params=params, timeout=timeout, headers=headers)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        logger.warning(f"GET {url} → {e}")
        return None

def next_8h_ts_ms():
    now = time.time() * 1000
    eight = 8 * 3600 * 1000
    return (int(now) // eight + 1) * eight

def parallel(fn_list, workers=20):
    """執行一批 (callable, arg) → [result, ...]，過濾 None"""
    results = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(fn, arg): arg for fn, arg in fn_list}
        for f in as_completed(futures):
            r = f.result()
            if r is not None:
                results.append(r)
    return results


# ─── 各交易所 Fetcher ──────────────────────────────────────────────────────────

from datetime import datetime, timezone, timedelta
import time
import requests
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

logger = logging.getLogger("Fetcher")

# --- Helper Functions ---

def get_tw_time(ts_ms=None):
    if not ts_ms: return '-'
    try:
        # Phemex 有時會給超長奈秒，這裡做截斷處理
        ts_str = str(ts_ms)
        if len(ts_str) > 13: ts_ms = int(ts_str[:13])
        
        ts_sec = int(ts_ms) / 1000
        dt_utc = datetime.fromtimestamp(ts_sec, timezone.utc)
        dt_tw = dt_utc + timedelta(hours=8)
        return dt_tw.strftime('%H:%M:%S')
    except:
        return '-'

def strip_usdt(symbol: str) -> str:
    if not symbol: return "UNKNOWN"
    symbol = symbol.upper()
    
    # 優先處理 OrangeX 或常見的 -PERP / -PERPETUAL 後綴
    for long_suffix in ['-USDT-PERP', '-USDT-PERPETUAL', '-PERP', '-PERPETUAL', '.PERP','_PERP']:
        if symbol.endswith(long_suffix):
            symbol = symbol[:-len(long_suffix)]
            
    # 再處理標準的 USDT 後綴
    for suffix in ['-USDT-SWAP', '-SWAP-USDT', '_USDT', '/USDT', 'USDTM', '-USDT', 'USDT']:
        if symbol.endswith(suffix):
            return symbol[:-len(suffix)]
            
    return symbol
def safe_get(url, params=None, timeout=15, headers=None, verify=True):
    try:
        r = requests.get(url, params=params, timeout=timeout, headers=headers, verify=verify)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        logger.warning(f"GET {url} failed → {e}")
        return None

def parallel(fn_list, workers=20):
    results = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(fn, arg): arg for fn, arg in fn_list}
        for f in as_completed(futures):
            r = f.result()
            if r is not None:
                results.append(r)
    return results
def calc_next_funding_time_by_interval(interval_hours):
    """根據結算週期（小時）計算下一個整點結算時間"""
    if not interval_hours or interval_hours <= 0:
        interval_hours = 8  # 預設 8 小時
    
    now_ms = time.time() * 1000
    interval_ms = interval_hours * 3600 * 1000
    # 計算邏輯：當前時間除以週期，無條件進位到下一個週期
    next_ms = (int(now_ms // interval_ms) + 1) * interval_ms
    return get_tw_time(next_ms)
class BaseFetcher:
    name = ''
    def fetch(self, top_symbols=None):
        """
        所有 Fetcher 的基礎 fetch 方法。
        top_symbols: 一個包含標準化幣種名稱的列表, e.g., ['BTC', 'ETH']
        """
        raise NotImplementedError
# --- Exchange Fetcher Classes ---

class BinanceFetcher(BaseFetcher):
    name = 'binance'
    def fetch(self, top_symbols=None):
        data = safe_get("https://fapi.binance.com/fapi/v1/premiumIndex")
        if not data: return []
        return [
            {'symbol': strip_usdt(item.get('symbol', '')), 'rate': float(item['lastFundingRate']), 'time': get_tw_time(item.get('nextFundingTime'))}
            for item in data if item.get('symbol', '').endswith('USDT') and item.get('lastFundingRate') is not None
        ]

class BybitFetcher(BaseFetcher):
    name = 'bybit'
    def fetch(self, top_symbols=None):
        data = safe_get("https://api.bybit.com/v5/market/tickers", params={'category': 'linear'})
        if not data or data.get('retCode') != 0: return []
        return [
            {'symbol': strip_usdt(item.get('symbol', '')), 'rate': float(item['fundingRate']), 'time': get_tw_time(item.get('nextFundingTime'))}
            for item in data['result']['list'] if item.get('symbol', '').endswith('USDT') and item.get('fundingRate') not in [None, '']
        ]

class BitgetFetcher(BaseFetcher):
    name = 'bitget'
    def fetch(self, top_symbols=None):
        data = safe_get("https://api.bitget.com/api/v2/mix/market/tickers", params={'productType': 'USDT-FUTURES'})
        if not data or data.get('code') != '00000': return []
        # Bitget API doesn't provide next funding time in this endpoint, calculate it based on 8-hour cycle
        next_funding_ts = (int(time.time() / (8 * 3600)) + 1) * (8 * 3600) * 1000
        return [
            {'symbol': strip_usdt(item.get('symbol', '')), 'rate': float(item['fundingRate']), 'time': get_tw_time(next_funding_ts)}
            for item in data.get('data', []) if item.get('symbol', '').endswith('USDT') and item.get('fundingRate') is not None
        ]

class GateFetcher(BaseFetcher):
    name = 'gate'
    def fetch(self, top_symbols=None):
        data = safe_get("https://api.gateio.ws/api/v4/futures/usdt/contracts")
        if not data: return []
        return [
            {'symbol': strip_usdt(item.get('name', '')), 'rate': float(item['funding_rate']), 'time': get_tw_time(int(item.get('funding_next_apply', 0)) * 1000)}
            for item in data if item.get('name', '').endswith('_USDT') and item.get('funding_rate') is not None
        ]

class OKXFetcher(BaseFetcher):
    name = 'okx'
    def fetch(self, top_symbols=None):
        # OKX requires fetching funding rates for each instrument, but we can get all instruments first.
        # This is one of the few that cannot be done in a single tickers call.
        instruments_data = safe_get("https://www.okx.com/api/v5/public/instruments", params={'instType': 'SWAP'})
        if not instruments_data or instruments_data.get('code') != '0': return []
        
        inst_ids = [item['instId'] for item in instruments_data.get('data', []) if item['instId'].endswith('-USDT-SWAP')]
        
        # Then fetch funding rates in a batch-like manner
        # The public/funding-rate endpoint is the correct one.
        def get_rate(inst_id):
            rate_data = safe_get("https://www.okx.com/api/v5/public/funding-rate", params={'instId': inst_id})
            if rate_data and rate_data.get('code') == '0' and rate_data.get('data'):
                d = rate_data['data'][0]
                return {'symbol': strip_usdt(d['instId']), 'rate': float(d['fundingRate']), 'time': get_tw_time(d.get('nextFundingTime'))}
            return None
        
        return parallel([(get_rate, iid) for iid in inst_ids], workers=25)


class MEXCFetcher(BaseFetcher):
    name = 'mexc'
    def fetch(self, top_symbols=None):
        # CHANGE: 從批量型改為單點查詢型
        if not top_symbols: return []

        def one(symbol):
            # API 格式: BTC_USDT
            api_symbol = f"{symbol}_USDT"
            # API URL 格式: .../funding_rate/{symbol}
            url = f"https://api.mexc.com/api/v1/contract/funding_rate/{api_symbol}"
            data = safe_get(url)
            
            if data and data.get('success') is True:
                item = data.get('data')
                if not item: return None
                try:
                    return {
                        'symbol': strip_usdt(item['symbol']),
                        'rate': float(item['fundingRate']),
                        'time': get_tw_time(item.get('nextSettleTime'))
                    }
                except (ValueError, TypeError, KeyError):
                    pass
            return None
        
        return parallel([(one, s) for s in top_symbols], workers=5)
class KuCoinFetcher(BaseFetcher):
    name = 'kucoin'
    def fetch(self, top_symbols=None):
        data = safe_get("https://api-futures.kucoin.com/api/v1/contracts/active")
        if not data or data.get('code') != '200000': return []
        return [
            {'symbol': strip_usdt(item.get('symbol', '')), 'rate': float(item['fundingFeeRate']), 'time': get_tw_time(item.get('nextFundingRateDateTime'))}
            for item in data.get('data', []) if item.get('symbol', '').endswith('USDTM') and item.get('fundingFeeRate') is not None
        ]

class BingXFetcher(BaseFetcher):
    name = 'bingx'
    def fetch(self, top_symbols=None):
        data = safe_get("https://open-api.bingx.com/openApi/swap/v2/quote/premiumIndex")
        if not data or data.get('code') != 0: return []
        return [
            {'symbol': strip_usdt(item.get('symbol', '')), 'rate': float(item['lastFundingRate']), 'time': get_tw_time(item.get('nextFundingTime'))}
            for item in data.get('data', []) if item.get('symbol', '').endswith('-USDT') and item.get('lastFundingRate') is not None
        ]

class XTFetcher(BaseFetcher):
    name = 'xt'
    def fetch(self, top_symbols=None):
        if not top_symbols: return []

        def one(symbol):
            # API 格式: btc_usdt
            api_symbol = f"{symbol.lower()}_usdt"
            data = safe_get("https://fapi.xt.com/future/market/v1/public/q/funding-rate", params={'symbol': api_symbol})
            
            # 根據你提供的結構，資料在 result -> items 列表裡
            if data and str(data.get('returnCode')) == '0' and data.get('result'):
                res_obj = data.get('result')
                # 有些返回 result 直接是物件，有些在 items 裡
                item = res_obj['items'][0] if 'items' in res_obj else res_obj
                
                try:
                    # 獲取週期並計算時間
                    interval = item.get('collectionInternal', 8)
                    calc_time = calc_next_funding_time_by_interval(interval)
                    
                    return {
                        'symbol': strip_usdt(item['symbol']),
                        'rate': float(item['fundingRate']),
                        'time': calc_time
                    }
                except (ValueError, TypeError, KeyError):
                    pass
            return None
            
        return parallel([(one, s) for s in top_symbols], workers=5)

class LBankFetcher(BaseFetcher):
    name = 'lbank'
    def fetch(self, top_symbols=None):
        # FIX: 使用新的 Base URL
        base_url = "https://lbkperp.lbank.com"
        endpoint = "/cfd/openApi/v1/pub/marketData"
        data = safe_get(f"{base_url}{endpoint}", verify=False)
        print(data)
        if not data or not isinstance(data, list): return []
        out = []
        for item in data:
            rate = item.get('prePositionFeeRate')
            if rate is not None:
                try:
                    out.append({
                        'symbol': strip_usdt(item.get('symbol', '')),
                        'rate': float(rate),
                        'time': '-'
                    })
                except (ValueError, TypeError):
                    pass
        return out

class WEEXFetcher(BaseFetcher):
    name = 'weex'
    def fetch(self, top_symbols=None):
        # FIX: 更新到 v3 API，可以直接獲取全部行情
        data = safe_get("https://api-contract.weex.com/capi/v3/market/premiumIndex")
        if not data or not isinstance(data, list): 
            return []
        
        out = []
        for item in data:
            if not item.get('symbol', '').endswith('USDT'): continue
            rate = item.get('forecastFundingRate')
            if rate is None: continue
            try:
                out.append({
                    'symbol': strip_usdt(item['symbol']),
                    'rate': float(rate),
                    'time': get_tw_time(item.get('nextFundingTime'))
                })
            except (ValueError, TypeError):
                pass
        return out
        
class ToobitFetcher(BaseFetcher):
    name = 'toobit'
    def fetch(self, top_symbols=None):
        # CHANGE: 改為單點查詢邏輯
        if not top_symbols: return []

        def one(symbol):
            # API 格式: BTC-SWAP-USDT
            api_symbol = f"{symbol}-SWAP-USDT"
            data = safe_get("https://api.toobit.com/api/v1/futures/fundingRate", params={'symbol': api_symbol})
            if data and isinstance(data, list) and len(data) > 0:
                item = data[0]
                try:
                    return {'symbol': strip_usdt(item['symbol']), 'rate': float(item['rate']), 'time': get_tw_time(item.get('nextFundingTime'))}
                except (ValueError, TypeError, KeyError):
                    pass
            return None
        
        return parallel([(one, s) for s in top_symbols], workers=5)

class BitunixFetcher(BaseFetcher):
    name = 'bitunix'
    def fetch(self, top_symbols=None):
        # FIX: 改為單點查詢，使用 /api/v1/futures/market/funding_rate
        if not top_symbols: return []
        def one(symbol):
            api_symbol = f"{symbol}USDT"
            data = safe_get("https://fapi.bitunix.com/api/v1/futures/market/funding_rate", params={'symbol': api_symbol})
            #print(data)
            if data and data.get('code') == 0 and data.get('data'):
                # Bitunix 的 data 是一個列表
                item = data['data']
                return {'symbol': strip_usdt(item['symbol']), 'rate': float(item['fundingRate'])/100, 'time': get_tw_time(item.get('nextFundingTime'))}
            return None
        return parallel([(one, s) for s in top_symbols], workers=5)

class PhemexFetcher(BaseFetcher):
    name = 'phemex'
    def fetch(self, top_symbols=None):
        url = "https://api.phemex.com/contract-biz/public/real-funding-rates"
        # 增加 pageSize 確保抓到所有幣種
        data = safe_get(url, params={'pageSize': 1000})
        
        if not data:
            return []

        # --- 修正後的結構解析邏輯 ---
        items = []
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            # 根據 Log，結構是 data -> data -> rows
            inner_data = data.get('data')
            if isinstance(inner_data, dict):
                items = inner_data.get('rows', [])
            elif isinstance(inner_data, list):
                items = inner_data
            
            # 備用方案：如果上面沒抓到，嘗試 result 欄位
            if not items:
                items = data.get('result', [])

        # 安全檢查：確保 items 最終是一個列表
        if not items or not isinstance(items, list):
            return []
            
        out = []
        for item in items:
            # 再次檢查 item 是否為字典，防止意外
            if not isinstance(item, dict):
                continue
                
            sym = item.get('symbol', '')
            # Phemex 的符號通常是 BTCUSDT，沒有底線或橫槓
            if not sym.endswith('USDT'): 
                continue
            
            rate_raw = item.get('fundingRate')
            if rate_raw is not None:
                try:
                    out.append({
                        'symbol': strip_usdt(sym),
                        # 確保將字串型態的費率轉為浮點數
                        'rate': float(rate_raw),
                        # 欄位名稱是 nextfundingTime
                        'time': get_tw_time(item.get('nextfundingTime'))
                    })
                except (ValueError, TypeError):
                    pass
        return out

class WhiteBITFetcher(BaseFetcher):
    name = 'whitebit'
    def fetch(self, top_symbols=None):
        # FIX: 根據文件，解析 result 列表
        data = safe_get("https://whitebit.com/api/v4/public/futures")
        if not data or not data.get('success') or 'result' not in data: return []
        out = []
        for item in data['result']:
            if item.get('product_type') != 'Perpetual': continue
            rate = item.get('funding_rate')
            if rate:
                out.append({
                    'symbol': strip_usdt(item['ticker_id']),
                    'rate': float(rate),
                    'time': get_tw_time(item.get('next_funding_rate_timestamp'))
                })
        return out

class HTXFetcher(BaseFetcher):
    name = 'htx'

    def fetch(self, top_symbols=None):
        # 如果沒有傳入 top_symbols，直接回傳空列表
        if not top_symbols: return []

        def one(symbol):
            # HTX 合約格式通常為: BTC-USDT
            api_symbol = f"{symbol}-USDT"
            
            # 使用你提供的預測費率 K 線接口 (Estimated Rate Kline)
            url = "https://api.hbdm.com/index/market/history/linear_swap_estimated_rate_kline"
            params = {
                'contract_code': api_symbol,
                'period': '1min',
                'size': 1
            }
            
            data = safe_get(url, params=params, verify=False)
            
            if data and data.get('status') == 'ok':
                data_list = data.get('data')
                if data_list and isinstance(data_list, list) and len(data_list) > 0:
                    item = data_list[0]
                    try:
                        return {
                            'symbol': symbol,  # 保持原始 symbol 格式 (如 BTC)
                            'rate': float(item['close']),  # K線的收盤價即為最新的預測資費
                            'time': get_tw_time(data.get('ts'))  # 使用伺服器回傳的響應時間
                        }
                    except (ValueError, TypeError, KeyError):
                        pass
            return None
        
        # HTX 的限頻非常寬鬆 (800次/秒)，workers 可以設得比 toobit 稍高來加快速度
        return parallel([(one, s) for s in top_symbols], workers=10)

class PionexFetcher(BaseFetcher):
    name = 'pionex'
    def fetch(self, top_symbols=None):
        # 使用最新的 /api/v1/market/indexes 接口
        url = "https://api.pionex.com/api/v1/market/indexes"
        data = safe_get(url)
        #print(data)
        if data and data.get('result') is True and data.get('data'):
            # 取得 indexes 列表
            items = data['data'].get('indexes', [])
            out = []
            for item in items:
                # Pionex 格式為 "BTC_USDT_PERP"
                raw_symbol = item.get('symbol', '')
                if not raw_symbol.endswith('_USDT_PERP'):
                    continue
                
                rate = item.get('nextFundingRate')
                if rate is not None:
                    try:
                        # 處理幣種名稱：先移除 _PERP 再交給 strip_usdt 處理
                        clean_symbol = strip_usdt(raw_symbol.replace('_PERP', ''))
                        out.append({
                            'symbol': clean_symbol,
                            'rate': float(rate),
                            'time': get_tw_time(item.get('nextFundingTime'))
                        })
                    except (ValueError, TypeError):
                        pass
            return out
        return []

class DeepcoinFetcher(BaseFetcher):
    name = 'deepcoin'
    def fetch(self, top_symbols=None):
        # CHANGE: 改為單點查詢邏輯。API文件說instId可為空查所有，但遵從你的要求做單點查詢。
        if not top_symbols:
            # 我們依然可以嘗試一次性獲取全部
            data = safe_get("https://api.deepcoin.com/deepcoin/trade/fund-rate/current-funding-rate", params={'instType': 'SwapU'})
            if not data or data.get('code') != '0' or not data.get('data', {}).get('current_fund_rates'):
                return []
            return [
                {'symbol': strip_usdt(item.get('instrumentId')), 'rate': float(item['fundingRate']), 'time': '-'}
                for item in data['data']['current_fund_rates'] if 'USDT' in item.get('instrumentId', '')
            ]

        # 如果提供了 top_symbols，則執行單點查詢
        def one(symbol):
            # API 格式: BTCUSDT
            api_symbol = f"{symbol}USDT"
            # 單點查詢似乎要用 instId
            data = safe_get("https://api.deepcoin.com/deepcoin/trade/fund-rate/current-funding-rate", params={'instType': 'SwapU', 'instId': api_symbol})
            if data and data.get('code') == '0' and data.get('data', {}).get('current_fund_rates'):
                item = data['data']['current_fund_rates'][0]
                try:
                    return {'symbol': strip_usdt(item['instrumentId']), 'rate': float(item['fundingRate']), 'time': '-'}
                except (ValueError, TypeError, KeyError):
                    pass
            return None

        return parallel([(one, s) for s in top_symbols], workers=5)
class OrangeXFetcher(BaseFetcher):
    name = 'orangex'
    def fetch(self, top_symbols=None):
        # FIX: 更新 API URL 和解析邏輯
        data = safe_get("https://api.orangex.com/api/v1/public/cmc_contracts")
        if not data or not data.get('result'): return []
        out = []
        for item in (data.get('result') or []):
            # 篩選永續合約 (Perpetual)
            if 'perpetual' not in item.get('product_type', '').lower(): continue
            rate = item.get('funding_rate')
            if rate is not None:
                try:
                    out.append({
                        'symbol': strip_usdt(item.get('ticker_id', '')),
                        'rate': float(rate),
                        'time': get_tw_time(item.get('next_funding_rate_timestamp'))
                    })
                except (ValueError, TypeError):
                    pass
        return out


class BitMartFetcher(BaseFetcher):
    name = 'bitmart'
    def fetch(self, top_symbols=None):
        # FIX: 更新 API URL 和解析邏輯
        data = safe_get("https://api-cloud-v2.bitmart.com/contract/public/details")
        if not data or data.get('code') != 1000: return []
        out = []
        for item in (data.get('data', {}).get('symbols') or []):
            if not item.get('symbol', '').endswith('USDT'): continue
            rate = item.get('expected_funding_rate')
            if rate is not None:
                try:
                    # BitMart API 未直接提供下次結算時間，需要根據 funding_interval_hours 自行計算
                    # 簡化起見，暫時標為 '-'
                    out.append({
                        'symbol': strip_usdt(item.get('symbol', '')),
                        'rate': float(rate),
                        'time': '-'
                    })
                except (ValueError, TypeError):
                    pass
        return out
class HotcoinFetcher(BaseFetcher):
    name = 'hotcoin'

    def fetch(self, top_symbols=None):
        base_url = "https://api-ct.hotcoin.fit"
        endpoint = "/api/v1/perpetual/public/contracts"
        
        # 建議加上 verify=False 避免部分環境 SSL 問題
        data = safe_get(f"{base_url}{endpoint}")
        
        # 測試時印出，確認是否有抓到資料
        # print(f"DEBUG Hotcoin raw data: {data}")

        # 修正 1: 強制轉為字串比較 code，避免 "200" vs 200 的問題
        if not data or str(data.get('code')) != '200' or not data.get('data'):
             return []
        
        out = []
        for item in data['data']:
            # 修正 2: 欄位名稱應為 nextFundingRate
            rate = item.get('nextFundingRate')
            
            # 如果 nextFundingRate 是空的，嘗試抓取現有的 fundingRate
            if rate is None:
                rate = item.get('fundingRate')

            if rate is not None:
                try:
                    # 處理 symbol: EUL_USDT -> EUL
                    raw_symbol = item.get('tickerId', '')
                    clean_symbol = strip_usdt(raw_symbol.replace('_', ''))
                    
                    out.append({
                        'symbol': clean_symbol,
                        'rate': float(rate),
                        'time': get_tw_time(item.get('nextFundingRateTimestamp'))
                    })
                except (ValueError, TypeError):
                    pass
        
        # 如果有傳入 top_symbols，進行過濾
        if top_symbols:
            # 將傳入的 list 轉為大寫集合加速比對
            targets = set(s.upper() for s in top_symbols)
            out = [x for x in out if x['symbol'].upper() in targets]
            
        return out
        
class ZoomexFetcher(BaseFetcher):
    name = 'zoomex'
    def fetch(self, top_symbols=None):
        # FIX: 更新 API URL (-v2.bitmart.com/contract/public/details)
        data = safe_get("https://openapi.zoomex.com/cloud/trade/v3/market/tickers", params={'category': 'linear'})
        if not data or data.get('retCode') != 0: return []
        return [
            {'symbol': strip_usdt(item.get('symbol', '')), 'rate': float(item['fundingRate']), 'time': get_tw_time(item.get('nextFundingTime'))}
            for item in data.get('result', {}).get('list', []) if item.get('symbol', '').endswith('USDT') and item.get('fundingRate') not in [None, '']
        ]
        
class BitrueFetcher(BaseFetcher):
    name = 'bitrue'
    
    def _get_headers(self, method, path, body=""):
        """實作 Bitrue 的簽章邏輯"""
        timestamp = str(int(time.time() * 1000))
        # 簽章對象：timestamp + method + requestPath + body
        sig_str = f"{timestamp}{method}{path}{body}"
        
        signature = hmac.new(
            bitrue_secret.encode('utf-8'),
            sig_str.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()
        
        return {
            "X-CH-APIKEY": bitrue_key,
            "X-CH-TS": timestamp,
            "X-CH-SIGN": signature,
            "Content-Type": "application/json"
        }

    def fetch(self, top_symbols=None):
        path = "/fapi/v1/premiumIndex"
        url = f"https://fapi.bitrue.com{path}"
        
        # 獲取簽章 Headers
        headers = self._get_headers("GET", path)
        
        # 使用 safe_get，並傳入自定義 headers
        data = safe_get(url, headers=headers)
        
        if not data:
            return []
            
        # 如果返回的是字典且包含 code，代表 API 回傳錯誤
        if isinstance(data, dict) and data.get('code') is not None and data.get('code') != 0:
            logger.warning(f"Bitrue API Error: {data.get('msg')}")
            return []

        # Bitrue 的 premiumIndex 通常直接回傳列表
        if not isinstance(data, list):
            return []

        out = []
        for item in data:
            symbol = item.get('symbol', '')
            if not symbol.endswith('USDT'):
                continue
            
            rate = item.get('lastFundingRate')
            if rate is not None:
                try:
                    out.append({
                        'symbol': strip_usdt(symbol),
                        'rate': float(rate),
                        'time': get_tw_time(item.get('nextFundingTime'))
                    })
                except (ValueError, TypeError):
                    pass
        return out

class BloFinFetcher(BaseFetcher):
    name = 'blofin'
    def fetch(self, top_symbols=None):
        # FIX: 獲取全部資費
        data = safe_get("https://openapi.blofin.com/api/v1/market/funding-rate")
        if not data or data.get('code') != '0' or 'data' not in data: return []
        return [{'symbol': strip_usdt(i['instId']), 'rate': float(i['fundingRate']), 'time': get_tw_time(i.get('fundingTime'))}
                for i in data['data']]
class BYDFiFetcher(BaseFetcher):
    name = 'bydfi'
    def fetch(self, top_symbols=None):
        if not top_symbols: return []
        def one(s):
            # 請求地址
            d = safe_get("https://api.bydfi.com/api/v1/fapi/market/funding_rate", params={'symbol': f"{s}-USDT"})
            
            # 根據日誌修正：d['code'] 是 200，且 d['data'] 是字典
            if d and d.get('code') == 200 and d.get('data'):
                item = d['data'] # 這裡是字典 {'symbol': '...', 'lastFundingRate': '...'}
                try:
                    return {
                        'symbol': strip_usdt(item['symbol']),
                        'rate': float(item['lastFundingRate']),
                        'time': get_tw_time(item.get('nextFundingTime'))
                    }
                except (KeyError, TypeError, ValueError):
                    pass
            return None
        return parallel([(one, s) for s in top_symbols], workers=5)

class CoinExFetcher(BaseFetcher):
    name = 'coinex'
    def fetch(self, top_symbols=None):
        # FIX: 獲取全部市場 (Coinex V2 或特定路徑)
        data = safe_get("https://api.coinex.com/v2/futures/funding-rate")
        # 註：如果 v2 不通，請嘗試 https://api.coinex.com/v1/market/ticker/all
        if not data or data.get('code') != 0 or 'data' not in data: 
            # 備用 V1 邏輯或嘗試直接請求全部
            data = safe_get("https://api.coinex.com/futures/funding-rate")
        
        if not data or 'data' not in data: return []
        return [{'symbol': strip_usdt(i['market']), 'rate': float(i['latest_funding_rate']), 'time': get_tw_time(i.get('next_funding_time'))}
                for i in data['data'] if 'latest_funding_rate' in i]
        
class FlipsterFetcher(BaseFetcher):
    name = 'flipster'
    def fetch(self, top_symbols=None):
        data = safe_get("https://api.flipster.io/api/v1/markets")
        if not data: return []
        markets = data if isinstance(data, list) else data.get('data', [])
        return [
            {'symbol': strip_usdt(item.get('symbol','')), 'rate': float(item.get('funding_rate')), 'time': get_tw_time(item.get('next_funding_time'))}
            for item in markets if 'USDT' in item.get('symbol','') and item.get('funding_rate') is not None
        ]

class CoinWFetcher(BaseFetcher):
    name = 'coinw'
    def fetch(self, top_symbols=None):
        data = safe_get("https://futures.coinw.com/api/swap/v2/market/tickers")
        if not data or str(data.get('errno','')) != '0': return []
        return [
            {'symbol': strip_usdt(item.get('symbol','')), 'rate': float(item['fundingRate']), 'time': get_tw_time(item.get('nextFundingTime'))}
            for item in (data.get('data') or []) if item.get('symbol','').endswith('USDT') and item.get('fundingRate') is not None
        ]

class BTCCFetcher(BaseFetcher):
    name = 'btcc'
    def fetch(self, top_symbols=None):
        data = safe_get("https://api.btcc.com/api/v1/public/futures/tickers")
        if not data or data.get('code') != 0: return []
        return [
            {'symbol': strip_usdt(item.get('symbol','')), 'rate': float(item['fundingRate']), 'time': get_tw_time(item.get('nextFundingTime'))}
            for item in (data.get('data') or []) if 'USDT' in item.get('symbol','').upper() and item.get('fundingRate') is not None
        ]


# --- Registry ---
ALL_FETCHERS = [
    BinanceFetcher(), BybitFetcher(), BitgetFetcher(), GateFetcher(), OKXFetcher(), MEXCFetcher(),
    KuCoinFetcher(), BingXFetcher()
    
]
''', XTFetcher(), WEEXFetcher(), ToobitFetcher(),
    BitunixFetcher(), PhemexFetcher(), WhiteBITFetcher(), HTXFetcher(), DeepcoinFetcher(),
    OrangeXFetcher(), BitMartFetcher(), HotcoinFetcher(), ZoomexFetcher(), BloFinFetcher(),
    BYDFiFetcher(), CoinExFetcher(),PionexFetcher()
    , FlipsterFetcher(), BTCCFetcher(), LBankFetcher(),BitrueFetcher()'''


SINGLE_QUERY_FETCHERS = [f for f in ALL_FETCHERS if f.name in ['toobit', 'xt', 'mexc', 'bitunix', 'bydfi', 'htx']]
BULK_FETCHERS = [f for f in ALL_FETCHERS if f.name not in [f.name for f in SINGLE_QUERY_FETCHERS] and f.name != 'binance']
BINANCE_FETCHER = next((f for f in ALL_FETCHERS if f.name == 'binance'), None)
EXCHANGE_IDS = sorted([f.name for f in ALL_FETCHERS])


# ─── 聚合 ──────────────────────────────────────────────────────────────────────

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
    lst.sort(key=lambda x: x.get('binance_rate') if x.get('binance_rate') is not None else 999)
    return lst


# ─── 主迴圈 ────────────────────────────────────────────────────────────────────

def main():
    logger.info(f"Worker 啟動，共 {len(ALL_FETCHERS)} 個交易所，上傳目標: {RENDER_UPLOAD_URL}")

    while True:
        try:
            logger.info("=== 開始抓取 ===")
            raw = {}

            def run_fetcher(fetcher):
                try:
                    data = fetcher.fetch()
                    logger.info(f"  [{fetcher.name}] {len(data)} 筆")
                    return fetcher.name, data
                except Exception as e:
                    logger.error(f"  [{fetcher.name}] 失敗: {e}")
                    return fetcher.name, []

            with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
                futures = {ex.submit(run_fetcher, f): f for f in ALL_FETCHERS}
                for future in as_completed(futures):
                    name, data = future.result()
                    raw[name] = data

            final_list = aggregate(raw)
            stats = {ex: len(raw.get(ex, [])) for ex in EXCHANGE_IDS}
            total = len(final_list)
            logger.info(f"=== 聚合完成: {total} 幣種 ===")

            # ── 上傳到 Render ──
            payload = {
                "updated_at": datetime.now().strftime('%H:%M:%S'),
                "data": final_list,
                "exchange_stats": stats
            }
            try:
                res = requests.post(
                    RENDER_UPLOAD_URL,
                    json=payload,
                    headers={'X-Api-Key': API_SECRET},
                    timeout=30
                )
                if res.status_code == 200:
                    logger.info(f"✅ 上傳成功 ({total} 筆)")
                else:
                    logger.error(f"❌ 上傳失敗: {res.status_code} {res.text[:200]}")
            except Exception as e:
                logger.error(f"❌ 上傳錯誤: {e}")

        except Exception as e:
            logger.error(f"主迴圈崩潰: {e}")

        logger.info(f"休息 {UPDATE_INTERVAL} 秒...\n")
        time.sleep(UPDATE_INTERVAL)


if __name__ == "__main__":
    main()
