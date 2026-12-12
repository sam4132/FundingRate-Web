"""Copy an existing Day 1 SQLite database into the configured DATABASE_URL."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from sqlalchemy import create_engine, inspect, select

from .database import (
    Base,
    FundingHistory,
    FundingSnapshot,
    FuturesKline,
    IndexPriceKline,
    MarkPriceKline,
    ModelEvaluation,
    Prediction,
    PremiumIndexKline,
    SpotKline,
    TrackedSymbol,
    get_engine,
    initialize_database,
    insert_ignore,
    make_session,
)


logger = logging.getLogger("funding_prediction.migrate")
MODELS = (
    TrackedSymbol, SpotKline, FuturesKline, PremiumIndexKline, IndexPriceKline,
    MarkPriceKline, FundingHistory, FundingSnapshot, Prediction, ModelEvaluation,
)


def migrate(source_path: str | Path) -> dict[str, int]:
    source = Path(source_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"SQLite 來源檔不存在：{source}")
    destination = get_engine()
    if destination.url.get_backend_name() == "sqlite":
        destination_path = Path(destination.url.database).resolve()
        if destination_path == source:
            raise ValueError("來源和目的地是同一個 SQLite 檔案；請先設定不同的 DATABASE_URL")

    initialize_database()
    source_engine = create_engine(f"sqlite:///{source.as_posix()}")
    available_tables = set(inspect(source_engine).get_table_names())
    totals = {}
    try:
        for model in MODELS:
            table = model.__table__
            if table.name not in available_tables:
                logger.info("來源沒有 %s，略過", table.name)
                totals[table.name] = 0
                continue
            inserted = 0
            with source_engine.connect() as source_connection:
                result = source_connection.execute(select(table))
                while batch := result.mappings().fetchmany(500):
                    records = [dict(row) for row in batch]
                    with make_session() as session, session.begin():
                        # PostgreSQL supports larger multi-row statements than the
                        # conservative default used for older local SQLite builds.
                        inserted += insert_ignore(
                            session, model, records, batch_size=500
                        )
            totals[table.name] = inserted
            logger.info("%s 新增 %d 筆", table.name, inserted)
    finally:
        source_engine.dispose()
    return totals


def main() -> None:
    parser = argparse.ArgumentParser(description="將本機 Day 1 SQLite 資料複製到 DATABASE_URL")
    parser.add_argument("--source", default="instance/funding_prediction_day1.sqlite3")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    print(migrate(args.source))


if __name__ == "__main__":
    main()
