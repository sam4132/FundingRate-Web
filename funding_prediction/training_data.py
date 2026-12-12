"""Build leakage-safe hourly examples for predicting the next funding event."""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import select

from .database import (
    FundingHistory,
    FuturesKline,
    IndexPriceKline,
    MarkPriceKline,
    PremiumIndexKline,
    SpotKline,
    TrackedSymbol,
    initialize_database,
    make_session,
)


logger = logging.getLogger("funding_prediction.training_data")
HOUR_MS = 60 * 60 * 1000

LOCAL_FEATURE_COLUMNS = [
    "spot_return_1h", "spot_return_4h", "spot_return_8h",
    "futures_return_1h", "futures_return_4h", "futures_return_8h",
    "spot_volatility_4h", "spot_volatility_8h",
    "futures_volatility_4h", "futures_volatility_8h",
    "spot_volume_change_1h", "futures_volume_change_1h",
    "premium_proxy", "premium_mean_4h", "premium_mean_8h", "premium_change_1h",
    "mark_index_basis", "premium_index_close", "premium_index_mean_1h",
    "premium_index_mean_4h", "premium_index_mean_8h", "premium_index_volatility_1h",
    "premium_index_change_1h",
    "previous_funding_rate_1", "previous_funding_rate_2", "previous_funding_rate_3",
    "funding_mean_last_3", "funding_volatility_last_3", "hours_since_last_funding",
]
BENCHMARK_FEATURES = [
    "btc_return_1h", "btc_return_4h", "btc_volatility_4h", "btc_premium_index",
    "eth_return_1h", "eth_return_4h", "eth_volatility_4h", "eth_premium_index",
]
FEATURE_COLUMNS = LOCAL_FEATURE_COLUMNS + BENCHMARK_FEATURES
TARGET_COLUMN = "actual_next_funding_rate"


def _rows_to_frame(rows: list[Any], columns: list[str]) -> pd.DataFrame:
    return pd.DataFrame([tuple(row) for row in rows], columns=columns)


def _load_active_symbols(session) -> list[str]:
    return list(session.scalars(
        select(TrackedSymbol.symbol)
        .where(TrackedSymbol.is_active.is_(True))
        .order_by(TrackedSymbol.market_cap_rank)
    ).all())


def _build_symbol_samples(session, symbol: str, include_unlabeled: bool = False,
                          latest_only: bool = False) -> tuple[pd.DataFrame, dict[str, Any]]:
    spot_query = select(
            SpotKline.open_time, SpotKline.close_time, SpotKline.close, SpotKline.volume
        ).where(SpotKline.symbol == symbol)
    futures_query = select(
            FuturesKline.open_time, FuturesKline.close_time,
            FuturesKline.close, FuturesKline.volume,
        ).where(FuturesKline.symbol == symbol)
    funding_query = select(FundingHistory.funding_time, FundingHistory.funding_rate).where(
        FundingHistory.symbol == symbol
    )
    index_query = select(IndexPriceKline.open_time, IndexPriceKline.close_time, IndexPriceKline.close).where(
        IndexPriceKline.symbol == symbol
    )
    mark_query = select(MarkPriceKline.open_time, MarkPriceKline.close_time, MarkPriceKline.close).where(
        MarkPriceKline.symbol == symbol
    )
    premium_query = select(PremiumIndexKline.close_time, PremiumIndexKline.close).where(
        PremiumIndexKline.symbol == symbol
    )
    if latest_only:
        spot_rows = list(reversed(session.execute(
            spot_query.order_by(SpotKline.open_time.desc()).limit(36)
        ).all()))
        futures_rows = list(reversed(session.execute(
            futures_query.order_by(FuturesKline.open_time.desc()).limit(36)
        ).all()))
        funding_rows = list(reversed(session.execute(
            funding_query.order_by(FundingHistory.funding_time.desc()).limit(12)
        ).all()))
        index_rows = list(reversed(session.execute(
            index_query.order_by(IndexPriceKline.open_time.desc()).limit(36)
        ).all()))
        mark_rows = list(reversed(session.execute(
            mark_query.order_by(MarkPriceKline.open_time.desc()).limit(36)
        ).all()))
        premium_rows = list(reversed(session.execute(
            select(PremiumIndexKline.close_time, PremiumIndexKline.close)
            .where(PremiumIndexKline.symbol == symbol)
            .order_by(PremiumIndexKline.open_time.desc()).limit(36 * 12)
        ).all()))
    else:
        spot_rows = session.execute(spot_query.order_by(SpotKline.open_time)).all()
        futures_rows = session.execute(futures_query.order_by(FuturesKline.open_time)).all()
        funding_rows = session.execute(funding_query.order_by(FundingHistory.funding_time)).all()
        index_rows = session.execute(index_query.order_by(IndexPriceKline.open_time)).all()
        mark_rows = session.execute(mark_query.order_by(MarkPriceKline.open_time)).all()
        premium_rows = session.execute(
            select(PremiumIndexKline.close_time, PremiumIndexKline.close)
            .where(PremiumIndexKline.symbol == symbol)
            .order_by(PremiumIndexKline.open_time)
        ).all()

    empty_report = {
        "symbol": symbol, "spot_rows": len(spot_rows), "futures_rows": len(futures_rows),
        "overlap_candles": 0, "funding_events": len(funding_rows),
        "warmup_rows_dropped": 0, "no_future_label_rows_dropped": 0,
        "training_samples": 0,
    }
    required_funding_rows = 3 if include_unlabeled else 4
    if (not spot_rows or not futures_rows or len(funding_rows) < required_funding_rows
            or not index_rows or not mark_rows or not premium_rows):
        return pd.DataFrame(), empty_report

    spot = _rows_to_frame(spot_rows, ["open_time", "spot_close_time", "spot_close", "spot_volume"])
    futures = _rows_to_frame(
        futures_rows, ["open_time", "futures_close_time", "futures_close", "futures_volume"]
    )
    candles = spot.merge(futures, on="open_time", how="inner", validate="one_to_one")
    index = _rows_to_frame(index_rows, ["open_time", "index_close_time", "index_price"])
    mark = _rows_to_frame(mark_rows, ["open_time", "mark_close_time", "mark_price"])
    candles = candles.merge(index, on="open_time", how="left", validate="one_to_one")
    candles = candles.merge(mark, on="open_time", how="left", validate="one_to_one")
    candles = candles[candles["spot_close_time"] == candles["futures_close_time"]].copy()
    candles.sort_values("open_time", inplace=True)
    empty_report["overlap_candles"] = len(candles)
    if candles.empty:
        return pd.DataFrame(), empty_report

    # Allow time for the closed candle to be published; this also avoids treating
    # a funding event at the same hour boundary as an actually predictable target.
    candles["prediction_time"] = candles["spot_close_time"].astype("int64") + 60_000
    for prefix in ("spot", "futures"):
        price = candles[f"{prefix}_close"]
        ret_1h = price.pct_change(1, fill_method=None)
        candles[f"{prefix}_return_1h"] = ret_1h
        candles[f"{prefix}_return_4h"] = price.pct_change(4, fill_method=None)
        candles[f"{prefix}_return_8h"] = price.pct_change(8, fill_method=None)
        candles[f"{prefix}_volatility_4h"] = ret_1h.rolling(4, min_periods=4).std()
        candles[f"{prefix}_volatility_8h"] = ret_1h.rolling(8, min_periods=8).std()
        candles[f"{prefix}_volume_change_1h"] = candles[f"{prefix}_volume"].pct_change(
            1, fill_method=None
        )

    candles["premium_proxy"] = (
        candles["futures_close"] - candles["spot_close"]
    ) / candles["spot_close"]
    candles["premium_mean_4h"] = candles["premium_proxy"].rolling(4, min_periods=4).mean()
    candles["premium_mean_8h"] = candles["premium_proxy"].rolling(8, min_periods=8).mean()
    candles["premium_change_1h"] = candles["premium_proxy"].diff()
    candles["mark_index_basis"] = (candles["mark_price"] - candles["index_price"]) / candles["index_price"]

    funding_times = np.asarray([int(row[0]) for row in funding_rows], dtype=np.int64)
    funding_rates = np.asarray([float(row[1]) for row in funding_rows], dtype=np.float64)
    prediction_times = candles["prediction_time"].to_numpy(dtype=np.int64)

    # Premium Index candles are 5m. Map only fully closed bars available by each
    # hourly prediction timestamp, then derive rolling features from the past.
    premium = _rows_to_frame(premium_rows, ["close_time", "premium_index_close"])
    premium.sort_values("close_time", inplace=True)
    premium_times = premium["close_time"].to_numpy(dtype=np.int64)
    premium_close = premium["premium_index_close"].to_numpy(dtype=np.float64)
    latest_premium_indices = np.searchsorted(premium_times, prediction_times, side="right") - 1
    premium_series = pd.Series(premium_close)
    premium_features = {
        "premium_index_close": premium_series,
        "premium_index_mean_1h": premium_series.rolling(12, min_periods=12).mean(),
        "premium_index_mean_4h": premium_series.rolling(48, min_periods=48).mean(),
        "premium_index_mean_8h": premium_series.rolling(96, min_periods=96).mean(),
        "premium_index_volatility_1h": premium_series.rolling(12, min_periods=12).std(),
        "premium_index_change_1h": premium_series.diff(12),
    }
    has_premium = latest_premium_indices >= 0
    for name, values in premium_features.items():
        output = np.full(len(candles), np.nan, dtype=np.float64)
        output[has_premium] = values.to_numpy(dtype=np.float64)[latest_premium_indices[has_premium]]
        candles[name] = output

    # Strictly-before prevents using a settlement that shares the prediction timestamp.
    prior_indices = np.searchsorted(funding_times, prediction_times, side="left") - 1
    target_indices = np.searchsorted(funding_times, prediction_times, side="right")
    candles["target_funding_time"] = np.where(
        target_indices < len(funding_times), funding_times[np.minimum(target_indices, len(funding_times) - 1)],
        np.nan,
    )
    candles[TARGET_COLUMN] = np.where(
        target_indices < len(funding_rates), funding_rates[np.minimum(target_indices, len(funding_rates) - 1)],
        np.nan,
    )

    for lag in (1, 2, 3):
        values = np.full(len(candles), np.nan, dtype=np.float64)
        valid = prior_indices - (lag - 1) >= 0
        values[valid] = funding_rates[prior_indices[valid] - (lag - 1)]
        candles[f"previous_funding_rate_{lag}"] = values

    rate_window_mean = np.full(len(candles), np.nan, dtype=np.float64)
    rate_window_std = np.full(len(candles), np.nan, dtype=np.float64)
    has_three_rates = prior_indices >= 2
    for index in np.flatnonzero(has_three_rates):
        window = funding_rates[prior_indices[index] - 2:prior_indices[index] + 1]
        rate_window_mean[index] = window.mean()
        rate_window_std[index] = window.std(ddof=1)
    candles["funding_mean_last_3"] = rate_window_mean
    candles["funding_volatility_last_3"] = rate_window_std
    hours_since = np.full(len(candles), np.nan, dtype=np.float64)
    has_prior = prior_indices >= 0
    hours_since[has_prior] = (
        prediction_times[has_prior] - funding_times[prior_indices[has_prior]]
    ) / HOUR_MS
    candles["hours_since_last_funding"] = hours_since

    target_available = target_indices < len(funding_times)
    valid_features = candles[LOCAL_FEATURE_COLUMNS].notna().all(axis=1).to_numpy()
    finite_features = np.isfinite(candles[LOCAL_FEATURE_COLUMNS].to_numpy(dtype=np.float64)).all(axis=1)
    valid = valid_features & finite_features
    if not include_unlabeled:
        valid &= target_available
    warmup_dropped = int((~valid_features | ~finite_features).sum())
    no_target_dropped = int((~target_available).sum())

    sample_columns = ["prediction_time", *LOCAL_FEATURE_COLUMNS]
    if not include_unlabeled:
        sample_columns.extend(["target_funding_time", TARGET_COLUMN])
    samples = candles.loc[valid, sample_columns].copy()
    samples.insert(0, "symbol", symbol)
    samples["prediction_time"] = samples["prediction_time"].astype("int64")
    if not include_unlabeled:
        samples["target_funding_time"] = samples["target_funding_time"].astype("int64")
        # This assertion guards the label boundary against future/ambiguous target times.
        if not (samples["target_funding_time"] > samples["prediction_time"]).all():
            raise AssertionError(f"{symbol} 標籤包含非未來的結算時間")

    report = {
        **empty_report,
        "warmup_rows_dropped": warmup_dropped,
        "no_future_label_rows_dropped": no_target_dropped,
        "training_samples": len(samples),
        "first_prediction_time": int(samples["prediction_time"].min()) if len(samples) else None,
        "last_prediction_time": int(samples["prediction_time"].max()) if len(samples) else None,
    }
    return samples, report


def _add_benchmark_context(dataset: pd.DataFrame) -> pd.DataFrame:
    benchmark_sources = {
        "BTCUSDT": "btc",
        "ETHUSDT": "eth",
    }
    for benchmark_symbol, prefix in benchmark_sources.items():
        source = dataset.loc[dataset["symbol"] == benchmark_symbol, [
            "prediction_time", "futures_return_1h", "futures_return_4h",
            "futures_volatility_4h", "premium_index_close",
        ]].copy()
        if source.empty:
            raise RuntimeError(f"訓練資料缺少市場背景幣種 {benchmark_symbol}")
        source.rename(columns={
            "futures_return_1h": f"{prefix}_return_1h",
            "futures_return_4h": f"{prefix}_return_4h",
            "futures_volatility_4h": f"{prefix}_volatility_4h",
            "premium_index_close": f"{prefix}_premium_index",
        }, inplace=True)
        dataset = pd.merge_asof(
            dataset.sort_values("prediction_time"), source.sort_values("prediction_time"),
            on="prediction_time", direction="backward", tolerance=2 * HOUR_MS,
        )
    dataset.dropna(subset=FEATURE_COLUMNS, inplace=True)
    dataset.sort_values(["prediction_time", "symbol"], inplace=True, ignore_index=True)
    return dataset


def build_training_dataset() -> tuple[pd.DataFrame, dict[str, Any]]:
    initialize_database()
    all_samples = []
    symbol_reports = []
    with make_session() as session:
        symbols = _load_active_symbols(session)
        if not symbols:
            raise RuntimeError("沒有 active 幣種；請先執行 Binance 資料更新")
        for symbol in symbols:
            samples, report = _build_symbol_samples(session, symbol)
            symbol_reports.append(report)
            if not samples.empty:
                all_samples.append(samples)

    if not all_samples:
        raise RuntimeError("目前沒有足夠的歷史 K 線與資費資料可建立訓練樣本")
    dataset = pd.concat(all_samples, ignore_index=True)
    dataset.sort_values(["prediction_time", "symbol"], inplace=True, ignore_index=True)
    dataset = _add_benchmark_context(dataset)
    # Multiple hourly predictions may target the same settlement; that matches live hourly use.
    report = {
        "symbols_active": len(symbols),
        "symbols_with_samples": sum(item["training_samples"] > 0 for item in symbol_reports),
        "sample_count": len(dataset),
        "feature_count": len(FEATURE_COLUMNS),
        "features": FEATURE_COLUMNS,
        "target": TARGET_COLUMN,
        "prediction_frequency": "hourly, one minute after the latest candle closes",
        "history_start_ms": int(dataset["prediction_time"].min()),
        "history_end_ms": int(dataset["prediction_time"].max()),
        "symbols": symbol_reports,
    }
    return dataset, report


def build_latest_feature_rows() -> pd.DataFrame:
    """Build the newest feature row per symbol without requiring a future label."""
    initialize_database()
    all_features = []
    with make_session() as session:
        symbols = _load_active_symbols(session)
        if not symbols:
            raise RuntimeError("沒有 active 幣種；請先執行 Binance 資料更新")
        for symbol in symbols:
            rows, _ = _build_symbol_samples(
                session, symbol, include_unlabeled=True, latest_only=True
            )
            if not rows.empty:
                all_features.append(rows)
    if not all_features:
        raise RuntimeError("目前沒有足夠的歷史資料建立即時特徵")
    features = pd.concat(all_features, ignore_index=True)
    features.sort_values(["prediction_time", "symbol"], inplace=True, ignore_index=True)
    features = _add_benchmark_context(features)
    features = features.sort_values(["prediction_time", "symbol"]).groupby(
        "symbol", as_index=False, sort=False
    ).tail(1)
    features.sort_values("symbol", inplace=True, ignore_index=True)
    if features[list(FEATURE_COLUMNS)].isna().any().any():
        raise RuntimeError("即時特徵仍有缺值；請檢查該幣種與 BTC/ETH 的資料是否同步")
    return features


def save_training_dataset(output_path: str | Path) -> dict[str, Any]:
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    dataset, report = build_training_dataset()
    dataset.to_csv(output, index=False)
    report_path = output.with_suffix(".report.json")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["output_file"] = str(output.resolve())
    report["report_file"] = str(report_path.resolve())
    print(
        f"Built {report['sample_count']:,} hourly samples across "
        f"{report['symbols_with_samples']}/{report['symbols_active']} active symbols; "
        f"{report['feature_count']} features."
    )
    print(f"Target: {report['target']}; output: {output.resolve()}")
    print("Symbol       Samples  Warmup skipped  No future label")
    for item in report["symbols"]:
        if item["training_samples"]:
            print(
                f"{item['symbol']:<12} {item['training_samples']:>7} "
                f"{item['warmup_rows_dropped']:>15} "
                f"{item['no_future_label_rows_dropped']:>16}"
            )
    print(f"Detailed report: {report_path.resolve()}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="建立下一期實際 Funding Rate 訓練資料")
    parser.add_argument("--output", default="instance/training_samples.csv")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    save_training_dataset(args.output)


if __name__ == "__main__":
    main()
