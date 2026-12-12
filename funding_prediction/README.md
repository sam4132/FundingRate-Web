# Funding Rate Prediction (Day 1–2)

This package is separate from the existing multi-exchange rate uploader. It stores Binance historical market data and actual settlement rates; the old `worker.py` and `fetchers.py` are unchanged.

## Tables

- `tracked_symbols`: members from the user's pasted market-cap top-50 list, excluding stablecoins and requiring tradable Binance Spot and USDⓈ-M USDT perpetual markets.
- `spot_klines`, `futures_klines`: closed 1h OHLCV candles.
- `premium_index_klines`: closed 5m USDⓈ-M Premium Index candles.
- `index_price_klines`, `mark_price_klines`: aligned 1h index and mark-price candles.
- `funding_history`: actual settled funding rates and their funding timestamps.
- `funding_snapshots`: time-stamped responses from Binance's current premium-index endpoint.
- `predictions`, `model_evaluations`: hold chronological test predictions and model metrics.

Timestamps are UTC Unix milliseconds. Klines use `(symbol, open_time)` keys; funding events use `(symbol, funding_time)`. Re-running a backfill ignores existing keys.

## Configuration

Local runs prefer the existing `instance/funding_prediction_day1.sqlite3` when present, otherwise they use `instance/funding_prediction.sqlite3`. Set `DATABASE_URL` to use PostgreSQL. On Render, the process fails early when `DATABASE_URL` is missing, so it cannot silently put the only copy of data on the ephemeral service filesystem.

Market-cap ranks come from `market_cap_snapshot.py`, transcribed from the user's pasted list (currently through rank 87). Stablecoins are excluded, then candidates are checked in rank order against Binance and collection stops at 50 eligible assets. No CoinGecko API key is needed. Update this snapshot when a newer ranking list is supplied. Direct `--symbols` runs skip the ranked-universe intersection.

## Commands

Run from the `flask-phone` directory:

```bash
python -m funding_prediction.ingest init-db
python -m funding_prediction.ingest backfill
python -m funding_prediction.ingest sync
python -m funding_prediction.ingest check
```

For a limited API smoke run, use one symbol and a one-day range: `python -m funding_prediction.ingest sync --symbols BTCUSDT --days 1`. `--symbols` skips universe discovery.

`backfill` rereads the full six-month range and deduplicates at the database. `sync` downloads the initial six-month range for empty tables, then advances each table from its most recent stored timestamp.

`check` reports row counts, per-symbol history boundaries, missing hourly slots, Spot/Futures timestamp alignment, and actual funding-event counts. Funding-event intervals are not treated as missing hourly candles because contract settlement intervals can vary. `sync` also incrementally collects Premium Index, index-price, and mark-price history; an empty new series starts with the six-month range.

`python -m funding_prediction.ingest sync` updates market history, saves one snapshot, reconciles any newly settled predictions, tries to generate fresh predictions, and deletes rows older than the latest six calendar months from the market time-series and prediction tables. `python -m funding_prediction.ingest cleanup` runs the retention cleanup manually. Model evaluation rows and tracked-symbol metadata are retained because they are small. Schedule sync hourly to keep all four steps moving; `python -m funding_prediction.ingest snapshot` and `python -m funding_prediction.ingest predict` can also be run separately. The REST field is explicitly named `lastFundingRate` by Binance and is stored with that source-field name, rather than relabeled as a confirmed next-settlement estimate. Snapshot history starts when collection is enabled and cannot be backfilled from Binance.

To keep Termux free of the ML model runtime, set `FUNDING_PREDICTION_URL` to the deployed `/api/funding/predict` endpoint and set `API_SECRET` to the web service's upload secret. After syncing and saving snapshots, the collector calls this authenticated endpoint; Flask loads the model using the pinned server-side scikit-learn version. Without `FUNDING_PREDICTION_URL`, `sync` generates predictions in its local Python environment.

Neon Free has a finite storage allowance, so check its database size periodically even with six-month retention enabled. Create a compressed PostgreSQL backup with `python -m funding_prediction.backup_postgres`. The backup command requires `pg_dump` and a direct (unpooled) connection string in `BACKUP_DATABASE_URL`; the application can continue using its normal `DATABASE_URL`. It keeps the latest four local dumps in the chosen directory. Copy dumps off the phone/computer to another storage location; a backup stored beside the running device is not an independent backup.

Spot and Futures OHLCV are stored so later feature work can calculate price basis and returns. The simple close-to-close basis is only a proxy for Binance's order-book-based Premium Index.

## Day 2: features, training, evaluation

Run these from the `flask-phone` directory after Day 1 data collection. On Windows, set the database path to the Day 1 database you actually populated:

```powershell
$env:DATABASE_URL = "sqlite:///instance/funding_prediction_day1.sqlite3"
python -m funding_prediction.training_data
python -m funding_prediction.model_training
```

The dataset builder aligns closed hourly Spot and Futures candles. Each feature row is timestamped one minute after the candle closes, and the label is the next actual funding settlement strictly after that timestamp. Rows without enough past history or a future settlement label are dropped. The CSV and its coverage report are written to `instance/training_samples.csv` and `instance/training_samples.report.json`.

Features use prior settled rates, official 5m Premium Index observations and rolling summaries, synchronized mark/index price basis, completed candle returns/volatility, volume changes, and BTC/ETH market context. Snapshot history is saved separately but is not used in historical model training because Binance does not provide past point-in-time snapshots to backfill. This avoids inventing historical snapshot values.

Training uses chronological 70%/10%/20% train/validation/test periods. Training labels crossing into the next period are purged. It compares the previous-rate baseline, Linear Regression, Random Forest, and Gradient Boosting using both one shared multi-symbol model and per-symbol models. Selection uses validation macro MAE; the final test period is held out for reporting. Metrics include MAE, RMSE, R², and Median Absolute Error.

The selected model bundle and complete run summary are written to `instance/models/funding_model.joblib` and `instance/models/training_summary.json`. The deployable model is copied to `funding_prediction/artifacts/funding_model.joblib` and included with the app. If retraining changes the model, copy the new bundle to that path before deploying (or set `FUNDING_MODEL_PATH` to its deployed location). Use the same pinned scikit-learn version that created the bundle.

## Day 3: live predictions and dashboard

The live feature builder takes the latest fully closed candles and applies the same 37-feature definitions as training. It does not require a future funding label. The model and the latest Binance snapshot provide the predicted rate, current API rate field, and next settlement time; after settlement, `sync` fills the matching actual value into `predictions`.

Run `python -m funding_prediction.ingest sync` hourly from Termux or another scheduler, using the same persistent `DATABASE_URL` as the Flask service. This command is idempotent and writes the prediction after a successful data update. To generate one manually, run `python -m funding_prediction.ingest predict`.

The dashboard is available at `/predictions`. Its JSON endpoints are `/api/funding/overview`, `/api/funding/predictions`, `/api/funding/evaluations`, and `/api/funding/history?symbol=BTCUSDT`. `POST /api/funding/predict` generates fresh predictions and requires the same `X-Api-Key` as the upload endpoint. The existing cross-exchange homepage remains at `/`.

For a PostgreSQL deployment, set `DATABASE_URL` in the web service and the Termux collector to the same database. To copy the local SQLite history into that database, set `DATABASE_URL` in a local shell to the destination and run:

```powershell
$env:DATABASE_URL = "postgresql://USER:PASSWORD@HOST/DATABASE"
python -m funding_prediction.migrate_sqlite --source instance/funding_prediction_day1.sqlite3
```

The migration is safe to rerun: existing primary keys are skipped. Keep the actual database URL in the service's secret environment settings, not in source files.
