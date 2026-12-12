"""Public Binance market-data client plus the user's saved rank snapshot."""

from __future__ import annotations

import time
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


SPOT_BASE = "https://api.binance.com"
FUTURES_BASE = "https://fapi.binance.com"
def _session() -> requests.Session:
    retry = Retry(
        total=5,
        connect=5,
        read=5,
        backoff_factor=1,
        status_forcelist=(418, 429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        respect_retry_after_header=True,
    )
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=retry))
    session.headers.update({"User-Agent": "multi-crypto-funding-prediction/0.1"})
    return session


class BinanceClient:
    def __init__(self, session: requests.Session | None = None, pause_seconds: float = 0.08):
        self.session = session or _session()
        self.pause_seconds = pause_seconds

    def _get(self, base: str, path: str, params: dict[str, Any] | None = None) -> Any:
        response = self.session.get(f"{base}{path}", params=params, timeout=(10, 30))
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict) and "code" in data and int(data.get("code", 0)) < 0:
            raise RuntimeError(f"Binance API error {data.get('code')}: {data.get('msg')}")
        if self.pause_seconds:
            time.sleep(self.pause_seconds)
        return data

    def spot_exchange_info(self) -> list[dict[str, Any]]:
        return self._get(SPOT_BASE, "/api/v3/exchangeInfo").get("symbols", [])

    def futures_exchange_info(self) -> list[dict[str, Any]]:
        return self._get(FUTURES_BASE, "/fapi/v1/exchangeInfo").get("symbols", [])

    def spot_klines(self, symbol: str, start_ms: int, end_ms: int, limit: int = 1000):
        return self._get(SPOT_BASE, "/api/v3/klines", {
            "symbol": symbol, "interval": "1h", "startTime": start_ms,
            "endTime": end_ms, "limit": limit,
        })

    def futures_klines(self, symbol: str, start_ms: int, end_ms: int, limit: int = 1000):
        return self._get(FUTURES_BASE, "/fapi/v1/klines", {
            "symbol": symbol, "interval": "1h", "startTime": start_ms,
            "endTime": end_ms, "limit": limit,
        })

    def funding_history(self, symbol: str, start_ms: int, end_ms: int, limit: int = 1000):
        return self._get(FUTURES_BASE, "/fapi/v1/fundingRate", {
            "symbol": symbol, "startTime": start_ms,
            "endTime": end_ms, "limit": limit,
        })

    def premium_index_klines(self, symbol: str, start_ms: int, end_ms: int,
                             interval: str = "5m", limit: int = 1500):
        return self._get(FUTURES_BASE, "/fapi/v1/premiumIndexKlines", {
            "symbol": symbol, "interval": interval, "startTime": start_ms,
            "endTime": end_ms, "limit": limit,
        })

    def index_price_klines(self, symbol: str, start_ms: int, end_ms: int,
                           interval: str = "1h", limit: int = 1500):
        return self._get(FUTURES_BASE, "/fapi/v1/indexPriceKlines", {
            "pair": symbol, "interval": interval, "startTime": start_ms,
            "endTime": end_ms, "limit": limit,
        })

    def mark_price_klines(self, symbol: str, start_ms: int, end_ms: int,
                          interval: str = "1h", limit: int = 1500):
        return self._get(FUTURES_BASE, "/fapi/v1/markPriceKlines", {
            "symbol": symbol, "interval": interval, "startTime": start_ms,
            "endTime": end_ms, "limit": limit,
        })

    def current_funding_rates(self):
        """Current API rate and next funding time, for display with predictions."""
        return self._get(FUTURES_BASE, "/fapi/v1/premiumIndex")


def market_cap_top(limit: int | None = 50) -> list[dict[str, Any]]:
    """Return the user's supplied market-cap snapshot, with stablecoins removed."""
    from .market_cap_snapshot import market_cap_top as get_snapshot

    return get_snapshot(limit)
