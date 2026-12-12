"""Idempotent history backfill and incremental updates."""

from __future__ import annotations

import argparse
import calendar
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any

import requests
from sqlalchemy import delete, func, select, update

from .binance_client import BinanceClient, market_cap_top
from .database import (
    FundingHistory,
    FundingSnapshot,
    FuturesKline,
    IndexPriceKline,
    MarkPriceKline,
    PremiumIndexKline,
    Prediction,
    SpotKline,
    TrackedSymbol,
    initialize_database,
    insert_ignore,
    make_session,
)


logger = logging.getLogger("funding_prediction.ingest")
HOUR_MS = 60 * 60 * 1000
FIVE_MIN_MS = 5 * 60 * 1000
PAGE_SIZE = 1000
MARKET_KLINE_PAGE_SIZE = 1500


def utc_now_ms() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def six_months_ago_ms(now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    month_index = now.year * 12 + now.month - 1 - 6
    year, month0 = divmod(month_index, 12)
    month = month0 + 1
    day = min(now.day, calendar.monthrange(year, month)[1])
    start = now.replace(year=year, month=month, day=day)
    return int(start.timestamp() * 1000)


def match_tradable_symbols(
    rankings: list[dict[str, Any]],
    spot_info: list[dict[str, Any]],
    futures_info: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    spot_bases = {
        item.get("baseAsset", "").upper()
        for item in spot_info
        if item.get("status") == "TRADING" and item.get("quoteAsset") == "USDT"
        and item.get("isSpotTradingAllowed", True)
    }
    futures_by_base: dict[str, str] = {}
    for item in futures_info:
        if (item.get("status") == "TRADING" and item.get("contractType") == "PERPETUAL"
                and item.get("quoteAsset") == "USDT"):
            futures_by_base.setdefault(item.get("baseAsset", "").upper(), item.get("symbol", ""))

    output = []
    seen: set[str] = set()
    for entry in rankings:
        base = str(entry.get("symbol", "")).upper()
        if not base or base in seen or base not in spot_bases or base not in futures_by_base:
            continue
        symbol = futures_by_base[base]
        output.append({
            "symbol": symbol,
            "base_asset": base,
            "quote_asset": "USDT",
            "coingecko_id": "",
            "market_cap_source": str(entry.get("source", "user-pasted-market-cap-list")),
            "market_cap_rank": int(entry.get("market_cap_rank") or len(output) + 1),
        })
        seen.add(base)
    return output


def sync_universe(client: BinanceClient | None = None) -> list[str]:
    client = client or BinanceClient()
    ranking = market_cap_top(None)
    matched = match_tradable_symbols(
        ranking, client.spot_exchange_info(), client.futures_exchange_info()
    )[:50]
    if not matched:
        raise RuntimeError("市值前 50 名中沒有符合 Binance 現貨與 USDⓈ-M 永續條件的幣種")
    if len(matched) < 50:
        logger.warning(
            "目前提供的排名清單只找到 %d 個符合 Binance 現貨與永續條件的幣種；"
            "清單目前到第 87 名，需要更多排名才能補足 50 個",
            len(matched),
        )

    now_ms = utc_now_ms()
    with make_session() as session, session.begin():
        session.execute(update(TrackedSymbol).values(is_active=False))
        for row in matched:
            old = session.get(TrackedSymbol, row["symbol"])
            if old:
                old.base_asset = row["base_asset"]
                old.quote_asset = row["quote_asset"]
                old.coingecko_id = row["coingecko_id"]
                old.market_cap_source = row["market_cap_source"]
                old.market_cap_rank = row["market_cap_rank"]
                old.last_seen_at = now_ms
                old.is_active = True
            else:
                session.add(TrackedSymbol(
                    **row, spot_enabled=True, futures_enabled=True,
                    first_seen_at=now_ms, last_seen_at=now_ms, is_active=True,
                ))
    logger.info("追蹤幣種 %d 個：%s", len(matched), ", ".join(r["symbol"] for r in matched))
    return [row["symbol"] for row in matched]


def _kline_records(symbol: str, rows: list[list[Any]]) -> list[dict[str, Any]]:
    return [{
        "symbol": symbol,
        "open_time": int(row[0]),
        "close_time": int(row[6]),
        "open": float(row[1]), "high": float(row[2]), "low": float(row[3]),
        "close": float(row[4]), "volume": float(row[5]),
    } for row in rows]


def _funding_records(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{
        "symbol": row["symbol"],
        "funding_time": int(row["fundingTime"]),
        "funding_rate": float(row["fundingRate"]),
        "mark_price": float(row["markPrice"]) if row.get("markPrice") else None,
    } for row in rows]


def _download_pages(client, method_name: str, model, symbol: str,
                    start_ms: int, end_ms: int, funding: bool = False) -> int:
    inserted = 0
    cursor = start_ms
    method = getattr(client, method_name)
    while cursor <= end_ms:
        rows = method(symbol, cursor, end_ms, PAGE_SIZE)
        if not rows:
            break
        records = _funding_records(rows) if funding else _kline_records(symbol, rows)
        with make_session() as session, session.begin():
            inserted += insert_ignore(session, model, records)
        last_time = int(rows[-1]["fundingTime"] if funding else rows[-1][0])
        if last_time < cursor:
            raise RuntimeError(f"{symbol} {method_name} API 時間游標沒有前進")
        cursor = last_time + 1
        if len(rows) < PAGE_SIZE:
            break
    return inserted


def _latest_time(model, symbol: str, column) -> int | None:
    with make_session() as session:
        return session.scalar(select(func.max(column)).where(model.symbol == symbol))


def update_symbol_history(client: BinanceClient, symbol: str, start_ms: int, end_ms: int,
                          force_backfill: bool = False) -> dict[str, int]:
    # Closed candles only: Binance includes the currently forming candle in klines.
    candle_end_ms = end_ms // HOUR_MS * HOUR_MS - 1
    spot_latest = _latest_time(SpotKline, symbol, SpotKline.open_time)
    futures_latest = _latest_time(FuturesKline, symbol, FuturesKline.open_time)
    funding_latest = _latest_time(FundingHistory, symbol, FundingHistory.funding_time)
    premium_latest = _latest_time(PremiumIndexKline, symbol, PremiumIndexKline.open_time)
    index_latest = _latest_time(IndexPriceKline, symbol, IndexPriceKline.open_time)
    mark_latest = _latest_time(MarkPriceKline, symbol, MarkPriceKline.open_time)
    spot_start = start_ms if force_backfill else max(
        start_ms, spot_latest + HOUR_MS if spot_latest is not None else start_ms
    )
    futures_start = start_ms if force_backfill else max(
        start_ms, futures_latest + HOUR_MS if futures_latest is not None else start_ms
    )
    funding_start = start_ms if force_backfill else max(
        start_ms, funding_latest + 1 if funding_latest is not None else start_ms
    )

    premium_start = start_ms if force_backfill else max(
        start_ms, premium_latest + FIVE_MIN_MS if premium_latest is not None else start_ms
    )
    index_start = start_ms if force_backfill else max(
        start_ms, index_latest + HOUR_MS if index_latest is not None else start_ms
    )
    mark_start = start_ms if force_backfill else max(
        start_ms, mark_latest + HOUR_MS if mark_latest is not None else start_ms
    )
    counts = {
        "spot_klines": _download_pages(client, "spot_klines", SpotKline, symbol, spot_start, candle_end_ms),
        "futures_klines": _download_pages(client, "futures_klines", FuturesKline, symbol, futures_start, candle_end_ms),
        "funding_history": _download_pages(client, "funding_history", FundingHistory, symbol, funding_start, end_ms, funding=True),
        "premium_index_klines": _download_market_klines(
            client, "premium_index_klines", PremiumIndexKline, symbol, premium_start,
            end_ms // FIVE_MIN_MS * FIVE_MIN_MS - 1, "5m", "ohlc",
        ),
        "index_price_klines": _download_market_klines(
            client, "index_price_klines", IndexPriceKline, symbol, index_start,
            candle_end_ms, "1h", "close",
        ),
        "mark_price_klines": _download_market_klines(
            client, "mark_price_klines", MarkPriceKline, symbol, mark_start,
            candle_end_ms, "1h", "close",
        ),
    }
    return counts


def _download_market_klines(client, method_name: str, model, symbol: str,
                            start_ms: int, end_ms: int, interval: str,
                            record_type: str) -> int:
    inserted = 0
    cursor = start_ms
    method = getattr(client, method_name)
    step_ms = FIVE_MIN_MS if interval == "5m" else HOUR_MS
    while cursor <= end_ms:
        rows = method(symbol, cursor, end_ms, interval, MARKET_KLINE_PAGE_SIZE)
        if not rows:
            break
        if record_type == "ohlc":
            records = [{
                "symbol": symbol, "open_time": int(row[0]), "close_time": int(row[6]),
                "open": float(row[1]), "high": float(row[2]),
                "low": float(row[3]), "close": float(row[4]),
            } for row in rows]
        else:
            records = [{
                "symbol": symbol, "open_time": int(row[0]),
                "close_time": int(row[6]), "close": float(row[4]),
            } for row in rows]
        with make_session() as session, session.begin():
            inserted += insert_ignore(session, model, records)
        last_time = int(rows[-1][0])
        if last_time < cursor:
            raise RuntimeError(f"{symbol} {method_name} API 時間游標沒有前進")
        cursor = last_time + step_ms
        if len(rows) < MARKET_KLINE_PAGE_SIZE:
            break
    return inserted


def collect_funding_snapshots(client: BinanceClient | None = None,
                              symbols: list[str] | None = None) -> int:
    """Persist Binance's current premium-index response separately from settlements."""
    initialize_database()
    client = client or BinanceClient()
    rates = client.current_funding_rates()
    if symbols is None:
        with make_session() as session:
            symbols = list(session.scalars(
                select(TrackedSymbol.symbol).where(TrackedSymbol.is_active.is_(True))
            ).all())
    allowed = set(symbols)
    records = []
    for row in rates if isinstance(rates, list) else [rates]:
        symbol = str(row.get("symbol", ""))
        if not symbol or (allowed is not None and symbol not in allowed):
            continue
        if not row.get("lastFundingRate") or not row.get("nextFundingTime"):
            continue
        records.append({
            "symbol": symbol,
            "snapshot_time": int(row.get("time") or utc_now_ms()),
            "current_funding_rate": float(row["lastFundingRate"]),
            "next_funding_time": int(row["nextFundingTime"]),
            "mark_price": float(row["markPrice"]) if row.get("markPrice") else None,
            "index_price": float(row["indexPrice"]) if row.get("indexPrice") else None,
            "rate_field": "lastFundingRate",
        })
    with make_session() as session, session.begin():
        count = insert_ignore(session, FundingSnapshot, records)
    logger.info("Funding Rate 快照新增 %d 筆；欄位語義為 Binance lastFundingRate", count)
    return count


def _series_summary(times: list[int]) -> dict[str, int | None]:
    missing = sum(max(0, (current - previous) // HOUR_MS - 1)
                  for previous, current in zip(times, times[1:]))
    return {
        "count": len(times),
        "first_time": times[0] if times else None,
        "last_time": times[-1] if times else None,
        "missing_hour_slots": missing,
    }


def check_data_integrity(emit_json: bool = True) -> dict[str, Any]:
    """Report persisted data coverage and spot/futures timestamp alignment."""
    initialize_database()
    now_ms = utc_now_ms()
    requested_start_ms = six_months_ago_ms()
    latest_closed_open_ms = now_ms // HOUR_MS * HOUR_MS - HOUR_MS
    with make_session() as session:
        active_symbols = set(session.scalars(
            select(TrackedSymbol.symbol).where(TrackedSymbol.is_active.is_(True))
        ).all())
        all_tracked_symbols = set(session.scalars(select(TrackedSymbol.symbol)).all())
        observed_symbols = set(session.scalars(select(SpotKline.symbol).distinct()).all())
        observed_symbols.update(session.scalars(select(FuturesKline.symbol).distinct()).all())
        observed_symbols.update(session.scalars(select(FundingHistory.symbol).distinct()).all())
        # Keep ad-hoc --symbols smoke tests visible, but omit inactive historical assets.
        symbols = active_symbols | (observed_symbols - all_tracked_symbols)
        totals = {
            "tracked_symbols": len(active_symbols),
            "tracked_symbols_total_including_inactive": len(all_tracked_symbols),
            "spot_klines": session.scalar(select(func.count()).select_from(SpotKline)) or 0,
            "futures_klines": session.scalar(select(func.count()).select_from(FuturesKline)) or 0,
            "funding_history": session.scalar(select(func.count()).select_from(FundingHistory)) or 0,
            "premium_index_klines": session.scalar(select(func.count()).select_from(PremiumIndexKline)) or 0,
            "index_price_klines": session.scalar(select(func.count()).select_from(IndexPriceKline)) or 0,
            "mark_price_klines": session.scalar(select(func.count()).select_from(MarkPriceKline)) or 0,
            "funding_snapshots": session.scalar(select(func.count()).select_from(FundingSnapshot)) or 0,
        }
        details = []
        for symbol in sorted(symbols):
            spot_times = session.scalars(
                select(SpotKline.open_time).where(SpotKline.symbol == symbol).order_by(SpotKline.open_time)
            ).all()
            futures_times = session.scalars(
                select(FuturesKline.open_time).where(FuturesKline.symbol == symbol).order_by(FuturesKline.open_time)
            ).all()
            funding_times = session.scalars(
                select(FundingHistory.funding_time).where(FundingHistory.symbol == symbol).order_by(FundingHistory.funding_time)
            ).all()
            spot_set, futures_set = set(spot_times), set(futures_times)
            spot_summary = _series_summary(spot_times)
            futures_summary = _series_summary(futures_times)

            def covers_window(times: list[int]) -> bool:
                return bool(times) and (
                    times[0] <= requested_start_ms + HOUR_MS
                    and times[-1] >= latest_closed_open_ms - HOUR_MS
                )

            details.append({
                "symbol": symbol,
                "spot": {
                    **spot_summary,
                    "covers_requested_six_month_window": covers_window(spot_times),
                },
                "futures": {
                    **futures_summary,
                    "covers_requested_six_month_window": covers_window(futures_times),
                },
                "aligned_candles": len(spot_set & futures_set),
                "spot_only_candles": len(spot_set - futures_set),
                "futures_only_candles": len(futures_set - spot_set),
                "funding": {
                    "count": len(funding_times),
                    "first_time": funding_times[0] if funding_times else None,
                    "last_time": funding_times[-1] if funding_times else None,
                },
            })
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "requested_history_start_utc": datetime.fromtimestamp(
            requested_start_ms / 1000, timezone.utc
        ).isoformat(),
        "totals": totals,
        "symbols": details,
    }
    if emit_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def cleanup_expired_data(now: datetime | None = None) -> dict[str, int]:
    """Keep the latest six calendar months of time series and prediction rows."""
    cutoff_ms = six_months_ago_ms(now or datetime.now(timezone.utc))
    tables = (
        (SpotKline, SpotKline.open_time),
        (FuturesKline, FuturesKline.open_time),
        (PremiumIndexKline, PremiumIndexKline.open_time),
        (IndexPriceKline, IndexPriceKline.open_time),
        (MarkPriceKline, MarkPriceKline.open_time),
        (FundingHistory, FundingHistory.funding_time),
        (FundingSnapshot, FundingSnapshot.snapshot_time),
        (Prediction, Prediction.prediction_time),
    )
    deleted: dict[str, int] = {}
    with make_session() as session:
        for model, timestamp_column in tables:
            result = session.execute(
                delete(model).where(timestamp_column < cutoff_ms)
            )
            deleted[model.__tablename__] = result.rowcount or 0
        session.commit()
    logger.info(
        "六個月保留清理完成；UTC cutoff=%s；刪除筆數=%s",
        datetime.fromtimestamp(cutoff_ms / 1000, timezone.utc).isoformat(),
        deleted,
    )
    return deleted


def run_sync(symbols: list[str] | None = None, backfill: bool = False,
             days: int | None = None) -> None:
    initialize_database()
    client = BinanceClient()
    if symbols:
        symbols = [symbol.strip().upper() for symbol in symbols if symbol.strip()]
    else:
        symbols = sync_universe(client)

    now_ms = utc_now_ms()
    # A new database starts with a six-month history; later syncs advance from each table's latest key.
    start_ms = (
        int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp() * 1000)
        if days is not None else six_months_ago_ms()
    )
    totals = {
        "spot_klines": 0, "futures_klines": 0, "funding_history": 0,
        "premium_index_klines": 0, "index_price_klines": 0, "mark_price_klines": 0,
    }
    failures = 0
    for symbol in symbols:
        try:
            counts = update_symbol_history(client, symbol, start_ms, now_ms, force_backfill=backfill)
            for table, count in counts.items():
                totals[table] += count
            logger.info("%s 新增：%s", symbol, counts)
        except Exception:
            failures += 1
            logger.exception("%s 更新失敗，其他幣種繼續", symbol)
    logger.info("完成：%s；失敗幣種 %d/%d", totals, failures, len(symbols))
    if failures:
        raise RuntimeError(f"有 {failures} 個幣種更新失敗；請檢查日誌後重跑（重複資料會略過）")
    snapshots_ok = True
    try:
        collect_funding_snapshots(client=client, symbols=symbols)
    except Exception:
        # Preserve completed history updates even if the independent live snapshot call fails.
        logger.exception("歷史資料已更新，但本次 Funding Rate 快照收集失敗")
        snapshots_ok = False
    if snapshots_ok:
        try:
            prediction_url = os.environ.get("FUNDING_PREDICTION_URL")
            if prediction_url:
                api_secret = os.environ.get("API_SECRET")
                if not api_secret:
                    raise RuntimeError("設定 FUNDING_PREDICTION_URL 時也必須設定 API_SECRET")
                response = requests.post(
                    prediction_url,
                    headers={"X-Api-Key": api_secret},
                    timeout=180,
                )
                response.raise_for_status()
                logger.info("Render 模型預測完成：%s", response.json())
            else:
                from .predictor import generate_predictions

                generate_predictions()
        except Exception:
            # Data collection remains useful before a model has been trained/deployed.
            logger.exception("資料更新完成，但本次即時預測未能產生")
    try:
        cleanup_expired_data()
    except Exception:
        # Do not discard a successful collection run if maintenance fails.
        logger.exception("資料已更新，但六個月保留清理失敗；下次 sync 會再試")


def main() -> None:
    parser = argparse.ArgumentParser(description="回補或增量更新 Binance Funding Rate 資料")
    parser.add_argument("command", choices=("init-db", "sync", "backfill", "check", "snapshot", "predict", "cleanup"))
    parser.add_argument("--symbols", help="逗號分隔的指定合約代號，例如 BTCUSDT,ETHUSDT")
    parser.add_argument("--days", type=int, help="限制回補區間（適合小範圍驗證）；省略時使用六個月")
    args = parser.parse_args()
    if args.days is not None and args.days < 1:
        parser.error("--days 必須大於 0")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    initialize_database()
    if args.command == "init-db":
        logger.info("資料表已建立")
        return
    if args.command == "check":
        check_data_integrity()
        return
    if args.command == "snapshot":
        symbols = args.symbols.split(",") if args.symbols else None
        collect_funding_snapshots(symbols=symbols)
        return
    if args.command == "predict":
        from .predictor import generate_predictions

        print(generate_predictions())
        return
    if args.command == "cleanup":
        print(json.dumps(cleanup_expired_data(), ensure_ascii=False, indent=2))
        return
    symbols = args.symbols.split(",") if args.symbols else None
    run_sync(symbols=symbols, backfill=args.command == "backfill", days=args.days)


if __name__ == "__main__":
    main()
