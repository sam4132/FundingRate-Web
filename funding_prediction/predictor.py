"""Create the latest no-label prediction from the saved funding model."""

from __future__ import annotations

import argparse
import logging
import os
import time
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sqlalchemy import and_, func, select

from .database import (
    FundingHistory,
    FundingSnapshot,
    Prediction,
    initialize_database,
    make_session,
)
from .training_data import FEATURE_COLUMNS, build_latest_feature_rows


logger = logging.getLogger("funding_prediction.predictor")
HOUR_MS = 60 * 60 * 1000
MAX_INPUT_AGE_MS = 2 * HOUR_MS
RECONCILE_TOLERANCE_MS = 60_000


def default_model_path() -> Path:
    configured = os.environ.get("FUNDING_MODEL_PATH")
    if configured:
        return Path(configured)
    local_model = Path("instance/models/funding_model.joblib")
    if local_model.exists():
        return local_model
    return Path(__file__).resolve().parent / "artifacts" / "funding_model.joblib"


def _feature_matrix(frame: pd.DataFrame, bundle: dict[str, Any]) -> pd.DataFrame:
    columns = list(bundle["feature_columns"])
    missing = set(columns) - set(frame.columns)
    if missing:
        raise RuntimeError(f"即時特徵缺少模型欄位：{sorted(missing)}")
    matrix = frame[columns].astype(float).copy()
    if bundle["selected_strategy"] == "shared":
        shared_columns = list(bundle["shared_feature_columns"])
        categories = [name.removeprefix("symbol_") for name in shared_columns
                      if name.startswith("symbol_")]
        for symbol in categories:
            matrix[f"symbol_{symbol}"] = frame["symbol"].eq(symbol).astype(float)
        matrix = matrix.reindex(columns=shared_columns, fill_value=0.0)
    return matrix


def reconcile_actualized_predictions() -> int:
    """Attach settlement outcomes once the exchange publishes actual rates."""
    initialize_database()
    with make_session() as session, session.begin():
        pending = session.scalars(
            select(Prediction).where(Prediction.actual_funding_rate.is_(None))
        ).all()
        if not pending:
            return 0
        min_time = min(row.target_funding_time for row in pending) - RECONCILE_TOLERANCE_MS
        max_time = max(row.target_funding_time for row in pending) + RECONCILE_TOLERANCE_MS
        symbols = {row.symbol for row in pending}
        history_rows = session.execute(
            select(
                FundingHistory.symbol,
                FundingHistory.funding_time,
                FundingHistory.funding_rate,
            ).where(
                FundingHistory.symbol.in_(symbols),
                FundingHistory.funding_time >= min_time,
                FundingHistory.funding_time <= max_time,
            )
        ).all()
        by_symbol: dict[str, list[tuple[int, float]]] = {}
        for symbol, funding_time, funding_rate in history_rows:
            by_symbol.setdefault(symbol, []).append((int(funding_time), float(funding_rate)))

        updated = 0
        for prediction in pending:
            candidates = by_symbol.get(prediction.symbol)
            if not candidates:
                continue
            best_time, best_rate = min(
                candidates,
                key=lambda item: abs(item[0] - prediction.target_funding_time),
            )
            if abs(best_time - prediction.target_funding_time) <= RECONCILE_TOLERANCE_MS:
                prediction.actual_funding_rate = best_rate
                updated += 1
    return updated


def _latest_snapshots() -> dict[str, FundingSnapshot]:
    with make_session() as session:
        latest_times = (
            select(
                FundingSnapshot.symbol,
                func.max(FundingSnapshot.snapshot_time).label("snapshot_time"),
            )
            .group_by(FundingSnapshot.symbol)
            .subquery()
        )
        rows = session.scalars(
            select(FundingSnapshot).join(
                latest_times,
                and_(
                    latest_times.c.symbol == FundingSnapshot.symbol,
                    latest_times.c.snapshot_time == FundingSnapshot.snapshot_time,
                ),
            )
        ).all()
        return {row.symbol: row for row in rows}


def _save_predictions(records: list[dict[str, Any]]) -> int:
    if not records:
        return 0
    with make_session() as session, session.begin():
        dialect = session.bind.dialect.name
        if dialect == "sqlite":
            from sqlalchemy.dialects.sqlite import insert
        elif dialect == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            raise RuntimeError(f"不支援的資料庫：{dialect}")
        insert_fn = insert(Prediction)
        updates = {
            name: getattr(insert_fn.excluded, name)
            for name in (
                "model_run_id", "target_funding_time", "current_funding_rate",
                "predicted_funding_rate", "actual_funding_rate",
            )
        }
        for start in range(0, len(records), 100):
            session.execute(
                insert_fn.values(records[start:start + 100]).on_conflict_do_update(
                    index_elements=[Prediction.symbol, Prediction.prediction_time, Prediction.model_name],
                    set_=updates,
                )
            )
    return len(records)


def generate_predictions(model_path: str | Path | None = None) -> dict[str, Any]:
    """Predict one next settlement rate for each active symbol with fresh features."""
    initialize_database()
    reconciled = reconcile_actualized_predictions()
    artifact_path = Path(model_path) if model_path else default_model_path()
    if not artifact_path.is_file():
        raise FileNotFoundError(
            f"模型檔不存在：{artifact_path}；請先訓練模型或設定 FUNDING_MODEL_PATH"
        )
    bundle = joblib.load(artifact_path)
    if list(bundle.get("feature_columns", [])) != list(FEATURE_COLUMNS):
        raise RuntimeError("模型特徵版本與目前特徵程式不一致，請重新訓練並部署同一份模型")

    features = build_latest_feature_rows()
    snapshots = _latest_snapshots()
    features = features.copy()
    features["current_funding_rate"] = np.nan
    features["next_funding_time"] = np.nan
    valid_indices = []
    now_ms = int(time.time() * 1000)
    for index, row in features.iterrows():
        snapshot = snapshots.get(str(row.symbol))
        if (snapshot is None
                or snapshot.next_funding_time <= int(row.prediction_time)
                or now_ms - int(row.prediction_time) > MAX_INPUT_AGE_MS
                or now_ms - snapshot.snapshot_time > MAX_INPUT_AGE_MS):
            continue
        features.at[index, "current_funding_rate"] = snapshot.current_funding_rate
        features.at[index, "next_funding_time"] = snapshot.next_funding_time
        valid_indices.append(index)
    features = features.loc[valid_indices].copy()
    if features.empty:
        raise RuntimeError("沒有同時具備新特徵與未來結算時間的幣種；請先執行 ingest sync")

    strategy = str(bundle["selected_strategy"])
    model_name = str(bundle["selected_model"])
    model_label = f"{model_name}:{strategy}"
    matrix = _feature_matrix(features, bundle)
    if model_name == "previous_funding_baseline":
        predicted = features["previous_funding_rate_1"].to_numpy(dtype=np.float64)
    elif strategy == "shared":
        predicted = bundle["models"]["shared"].predict(matrix)
    elif strategy == "per_symbol":
        predicted = np.full(len(features), np.nan, dtype=np.float64)
        for positions, (symbol, group) in enumerate(features.groupby("symbol", sort=False)):
            estimator = bundle["models"].get(str(symbol))
            if estimator is None:
                continue
            group_positions = features.index.get_indexer(group.index)
            predicted[group_positions] = estimator.predict(group[FEATURE_COLUMNS])
    else:
        raise RuntimeError(f"不支援的模型策略：{strategy}")

    records = []
    for position, (_, row) in enumerate(features.iterrows()):
        if not np.isfinite(predicted[position]):
            continue
        records.append({
            "symbol": str(row.symbol),
            "prediction_time": int(row.prediction_time),
            "model_name": model_label,
            "model_run_id": str(bundle["run_id"]),
            "target_funding_time": int(row.next_funding_time),
            "current_funding_rate": float(row.current_funding_rate),
            "predicted_funding_rate": float(predicted[position]),
            "actual_funding_rate": None,
        })
    saved = _save_predictions(records)
    result = {
        "model_run_id": bundle["run_id"],
        "model_name": model_label,
        "prediction_count": saved,
        "actualized_predictions": reconciled,
        "prediction_time": int(features.prediction_time.max()),
        "model_path": str(artifact_path.resolve()),
    }
    logger.info("已儲存最新預測：%s", result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="產生每個幣種下一期 Funding Rate 預測")
    parser.add_argument("--model", help="指定 joblib 模型路徑")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    print(generate_predictions(args.model))


if __name__ == "__main__":
    main()
