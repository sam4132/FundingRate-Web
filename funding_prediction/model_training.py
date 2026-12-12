"""Chronological model comparison with a purged validation/test boundary."""

from __future__ import annotations

import argparse
import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import (
    mean_absolute_error,
    mean_squared_error,
    median_absolute_error,
    r2_score,
)
from sqlalchemy import select

from .database import (
    ModelEvaluation,
    Prediction,
    initialize_database,
    make_session,
)
from .training_data import FEATURE_COLUMNS, TARGET_COLUMN


logger = logging.getLogger("funding_prediction.model_training")
MODEL_NAMES = ("linear_regression", "random_forest", "gradient_boosting")


def _make_model(name: str):
    if name == "linear_regression":
        return LinearRegression()
    if name == "random_forest":
        return RandomForestRegressor(
            n_estimators=100, max_depth=12, min_samples_leaf=5,
            n_jobs=-1, random_state=42,
        )
    if name == "gradient_boosting":
        return GradientBoostingRegressor(
            n_estimators=100, learning_rate=0.05, max_depth=2,
            loss="squared_error", random_state=42,
        )
    raise ValueError(f"未知模型：{name}")


def _metrics(actual: np.ndarray, predicted: np.ndarray) -> dict[str, float]:
    return {
        "mae": float(mean_absolute_error(actual, predicted)),
        "rmse": float(np.sqrt(mean_squared_error(actual, predicted))),
        "r2": float(r2_score(actual, predicted)) if len(actual) > 1 else 0.0,
        "median_absolute_error": float(median_absolute_error(actual, predicted)),
    }


def _shared_features(frame: pd.DataFrame) -> pd.DataFrame:
    # Symbol is known at prediction time; one-hot encoding adds no outcome information.
    output = frame[FEATURE_COLUMNS].astype(float).copy()
    for symbol in _shared_symbol_categories:
        output[f"symbol_{symbol}"] = frame["symbol"].eq(symbol).astype(float)
    return output.reindex(columns=_shared_feature_columns, fill_value=0.0)


_shared_feature_columns: list[str] = []
_shared_symbol_categories: list[str] = []


def _prepare_split(data: pd.DataFrame):
    required = {
        "symbol", "prediction_time", "target_funding_time", TARGET_COLUMN, *FEATURE_COLUMNS
    }
    missing = required - set(data.columns)
    if missing:
        raise ValueError(f"訓練資料缺少欄位：{sorted(missing)}")
    if not (data["target_funding_time"] > data["prediction_time"]).all():
        raise ValueError("發現 target_funding_time 未嚴格晚於 prediction_time 的資料")
    if data[list(FEATURE_COLUMNS)].isna().any().any() or not np.isfinite(
        data[list(FEATURE_COLUMNS)].to_numpy(dtype=np.float64)
    ).all():
        raise ValueError("特徵仍有缺值或無限值，請先檢查資料集")

    times = np.sort(data["prediction_time"].unique())
    if len(times) < 30:
        raise ValueError("可用預測時間點不足，無法進行時間順序切分")
    train_cut = int(len(times) * 0.70)
    validation_cut = int(len(times) * 0.80)
    validation_start = int(times[train_cut])
    test_start = int(times[validation_cut])
    validation_end = test_start

    train = data[
        (data.prediction_time < validation_start)
        & (data.target_funding_time < validation_start)
    ].copy()
    validation = data[
        (data.prediction_time >= validation_start)
        & (data.prediction_time < validation_end)
        & (data.target_funding_time < validation_end)
    ].copy()
    test = data[(data.prediction_time >= test_start)].copy()
    train_validation = data[
        (data.prediction_time < test_start)
        & (data.target_funding_time < test_start)
    ].copy()
    if min(len(train), len(validation), len(test), len(train_validation)) == 0:
        raise ValueError("時間順序切分後有空集合；請確認資料涵蓋期間")
    if train.target_funding_time.max() >= validation_start:
        raise AssertionError("訓練標籤跨越驗證起點")
    if validation.target_funding_time.max() >= validation_end:
        raise AssertionError("驗證標籤跨越測試起點")
    if train_validation.target_funding_time.max() >= test_start:
        raise AssertionError("最終訓練標籤跨越測試起點")
    return train, validation, train_validation, test, validation_start, validation_end, test_start


def _fit_and_predict(train: pd.DataFrame, evaluate: pd.DataFrame, strategy: str,
                     model_name: str) -> tuple[np.ndarray, dict[str, Any]]:
    predictions = np.full(len(evaluate), np.nan, dtype=np.float64)
    estimators: dict[str, Any] = {}
    if strategy == "shared":
        if model_name == "previous_funding_baseline":
            return evaluate["previous_funding_rate_1"].to_numpy(dtype=np.float64), estimators
        model = _make_model(model_name)
        model.fit(_shared_features(train), train[TARGET_COLUMN].to_numpy(dtype=np.float64))
        predictions = model.predict(_shared_features(evaluate))
        estimators["shared"] = model
        return predictions.astype(np.float64), estimators

    if strategy != "per_symbol":
        raise ValueError(f"Unknown strategy: {strategy}")
    for symbol, eval_group in evaluate.groupby("symbol", sort=False):
        train_group = train[train.symbol == symbol]
        if len(train_group) < 100 or len(eval_group) == 0:
            continue
        if model_name == "previous_funding_baseline":
            pred = eval_group["previous_funding_rate_1"].to_numpy(dtype=np.float64)
        else:
            model = _make_model(model_name)
            model.fit(train_group[FEATURE_COLUMNS], train_group[TARGET_COLUMN])
            pred = model.predict(eval_group[FEATURE_COLUMNS])
            estimators[str(symbol)] = model
        positions = evaluate.index.get_indexer(eval_group.index)
        predictions[positions] = pred
    return predictions, estimators


def _evaluation_rows(actual: np.ndarray, predicted: np.ndarray, frame: pd.DataFrame,
                     run_id: str, model_name: str, strategy: str,
                     split_name: str, train: pd.DataFrame,
                     test_start: int, evaluation_end: int) -> tuple[list[dict[str, Any]], float]:
    valid = np.isfinite(predicted)
    if not valid.any():
        return [], float("inf")
    selected_frame = frame.loc[valid]
    selected_actual = actual[valid]
    selected_predicted = predicted[valid]
    scope = f"{strategy}_{split_name}"
    rows = []
    total_metrics = _metrics(selected_actual, selected_predicted)
    rows.append({
        "run_id": run_id, "model_name": model_name, "scope": scope,
        "train_start": int(train.prediction_time.min()),
        "train_end": int(train.prediction_time.max()),
        "test_start": int(frame.prediction_time.min()),
        "test_end": int(frame.prediction_time.max()),
        "sample_count": int(valid.sum()), **total_metrics,
    })
    symbol_maes = []
    for symbol, indices in selected_frame.groupby("symbol").groups.items():
        local_positions = selected_frame.index.get_indexer(indices)
        local_metrics = _metrics(selected_actual[local_positions], selected_predicted[local_positions])
        symbol_maes.append(local_metrics["mae"])
        rows.append({
            "run_id": run_id, "model_name": model_name, "scope": f"symbol:{symbol}:{split_name}",
            "train_start": int(train.prediction_time.min()),
            "train_end": int(train.prediction_time.max()),
            "test_start": int(frame.prediction_time.min()),
            "test_end": int(frame.prediction_time.max()),
            "sample_count": int(len(local_positions)), **local_metrics,
        })
    macro_mae = float(np.mean(symbol_maes)) if symbol_maes else float("inf")
    return rows, macro_mae


def _upsert_predictions(rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    with make_session() as session, session.begin():
        dialect = session.bind.dialect.name
        if dialect == "sqlite":
            from sqlalchemy.dialects.sqlite import insert
        elif dialect == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            raise RuntimeError(f"不支援的資料庫：{dialect}")
        update_columns = {
            key: getattr(insert(Prediction), "excluded").__getattr__(key)
            for key in ("model_run_id", "target_funding_time", "current_funding_rate",
                        "predicted_funding_rate", "actual_funding_rate")
        }
        for start in range(0, len(rows), 100):
            statement = insert(Prediction).values(rows[start:start + 100])
            statement = statement.on_conflict_do_update(
                index_elements=[Prediction.symbol, Prediction.prediction_time, Prediction.model_name],
                set_=update_columns,
            )
            session.execute(statement)


def _save_evaluations(rows: list[dict[str, Any]]) -> None:
    with make_session() as session, session.begin():
        session.add_all([ModelEvaluation(**row) for row in rows])


def train_and_evaluate(dataset_path: str | Path,
                       artifacts_dir: str | Path = "instance/models") -> dict[str, Any]:
    global _shared_feature_columns, _shared_symbol_categories
    initialize_database()
    data = pd.read_csv(dataset_path)
    data["prediction_time"] = data["prediction_time"].astype("int64")
    data["target_funding_time"] = data["target_funding_time"].astype("int64")
    data.sort_values(["prediction_time", "symbol"], inplace=True, ignore_index=True)
    (train, validation, train_validation, test,
     validation_start, validation_end, test_start) = _prepare_split(data)
    # Derive categories from the known active symbol universe, not target values.
    _shared_symbol_categories = sorted(data["symbol"].unique().tolist())
    _shared_feature_columns = [*FEATURE_COLUMNS,
                               *(f"symbol_{symbol}" for symbol in _shared_symbol_categories)]

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:8]
    validation_actual = validation[TARGET_COLUMN].to_numpy(dtype=np.float64)
    validation_results = []
    selection_scores = []
    for strategy in ("shared", "per_symbol"):
        for model_name in ("previous_funding_baseline", *MODEL_NAMES):
            logger.info("驗證階段：%s / %s", strategy, model_name)
            predictions, _ = _fit_and_predict(train, validation, strategy, model_name)
            rows, macro_mae = _evaluation_rows(
                validation_actual, predictions, validation, run_id,
                f"{model_name}:{strategy}", strategy, "validation", train,
                validation_start, validation_end,
            )
            validation_results.extend(rows)
            if np.isfinite(macro_mae):
                selection_scores.append({
                    "strategy": strategy, "model_name": model_name,
                    "validation_macro_mae": macro_mae,
                })

    if not selection_scores:
        raise RuntimeError("沒有模型成功產生驗證預測")
    selected = min(selection_scores, key=lambda item: item["validation_macro_mae"])

    test_actual = test[TARGET_COLUMN].to_numpy(dtype=np.float64)
    test_results = []
    prediction_rows = []
    fitted_models: dict[str, Any] = {}
    for strategy in ("shared", "per_symbol"):
        for model_name in ("previous_funding_baseline", *MODEL_NAMES):
            logger.info("測試階段：%s / %s", strategy, model_name)
            predictions, estimators = _fit_and_predict(
                train_validation, test, strategy, model_name
            )
            rows, _ = _evaluation_rows(
                test_actual, predictions, test, run_id,
                f"{model_name}:{strategy}", strategy, "test", train_validation,
                test_start, int(test.prediction_time.max()),
            )
            test_results.extend(rows)
            model_label = f"{model_name}:{strategy}"
            for position in np.flatnonzero(np.isfinite(predictions)):
                source = test.iloc[position]
                prediction_rows.append({
                    "symbol": source.symbol,
                    "prediction_time": int(source.prediction_time),
                    "model_name": model_label,
                    "model_run_id": run_id,
                    "target_funding_time": int(source.target_funding_time),
                    "current_funding_rate": None,
                    "predicted_funding_rate": float(predictions[position]),
                    "actual_funding_rate": float(source[TARGET_COLUMN]),
                })

            if (strategy == selected["strategy"] and model_name == selected["model_name"]):
                fitted_models = estimators

    all_evaluations = validation_results + test_results
    _save_evaluations(all_evaluations)
    _upsert_predictions(prediction_rows)

    artifact_dir = Path(artifacts_dir)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    bundle = {
        "run_id": run_id,
        "selected_strategy": selected["strategy"],
        "selected_model": selected["model_name"],
        "validation_macro_mae": selected["validation_macro_mae"],
        "feature_columns": FEATURE_COLUMNS,
        "shared_feature_columns": _shared_feature_columns,
        "trained_through_prediction_time": int(train_validation.prediction_time.max()),
        "models": fitted_models,
    }
    model_path = artifact_dir / "funding_model.joblib"
    joblib.dump(bundle, model_path)

    # Persist compact metric rows for the later dashboard and this run's audit trail.
    summary = {
        "run_id": run_id,
        "sample_counts": {
            "all": len(data), "train": len(train), "validation": len(validation),
            "train_plus_validation": len(train_validation), "test": len(test),
        },
        "cutoffs": {
            "validation_start": validation_start, "test_start": test_start,
            "test_end": int(test.prediction_time.max()),
        },
        "selected_by_validation_macro_mae": selected,
        "validation_model_scores": selection_scores,
        "test_evaluations": [
            {"model": row["model_name"], "scope": row["scope"], "samples": row["sample_count"],
             "mae": row["mae"], "rmse": row["rmse"], "r2": row["r2"],
             "median_absolute_error": row["median_absolute_error"]}
            for row in test_results if row["scope"].endswith("_test")
        ],
        "model_file": str(model_path.resolve()),
        "predictions_saved": len(prediction_rows),
    }
    summary_path = artifact_dir / "training_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="時間順序比較 Funding Rate 預測模型")
    parser.add_argument("--dataset", default="instance/training_samples.csv")
    parser.add_argument("--artifacts-dir", default="instance/models")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    train_and_evaluate(args.dataset, args.artifacts_dir)


if __name__ == "__main__":
    main()
