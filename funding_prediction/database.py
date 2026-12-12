"""Small SQLAlchemy schema shared by local SQLite and PostgreSQL."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from sqlalchemy import BigInteger, Boolean, Float, Integer, String, create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


class Base(DeclarativeBase):
    pass


class TrackedSymbol(Base):
    __tablename__ = "tracked_symbols"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    base_asset: Mapped[str] = mapped_column(String(24), nullable=False)
    quote_asset: Mapped[str] = mapped_column(String(16), nullable=False, default="USDT")
    # Legacy column retained for databases created before rankings came from the pasted list.
    coingecko_id: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    market_cap_source: Mapped[str] = mapped_column(String(64), nullable=False, default="user-pasted")
    market_cap_rank: Mapped[int] = mapped_column(Integer, nullable=False)
    spot_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    futures_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    first_seen_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    last_seen_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class SpotKline(Base):
    __tablename__ = "spot_klines"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    open_time: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    close_time: Mapped[int] = mapped_column(BigInteger, nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[float] = mapped_column(Float, nullable=False)


class FuturesKline(Base):
    __tablename__ = "futures_klines"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    open_time: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    close_time: Mapped[int] = mapped_column(BigInteger, nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[float] = mapped_column(Float, nullable=False)


class PremiumIndexKline(Base):
    __tablename__ = "premium_index_klines"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    open_time: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    close_time: Mapped[int] = mapped_column(BigInteger, nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)


class IndexPriceKline(Base):
    __tablename__ = "index_price_klines"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    open_time: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    close_time: Mapped[int] = mapped_column(BigInteger, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)


class MarkPriceKline(Base):
    __tablename__ = "mark_price_klines"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    open_time: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    close_time: Mapped[int] = mapped_column(BigInteger, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)


class FundingHistory(Base):
    __tablename__ = "funding_history"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    funding_time: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    funding_rate: Mapped[float] = mapped_column(Float, nullable=False)
    mark_price: Mapped[float | None] = mapped_column(Float, nullable=True)


class FundingSnapshot(Base):
    __tablename__ = "funding_snapshots"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    snapshot_time: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    current_funding_rate: Mapped[float] = mapped_column(Float, nullable=False)
    next_funding_time: Mapped[int] = mapped_column(BigInteger, nullable=False)
    mark_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    index_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    rate_field: Mapped[str] = mapped_column(String(32), nullable=False, default="lastFundingRate")


class Prediction(Base):
    __tablename__ = "predictions"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    prediction_time: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    model_name: Mapped[str] = mapped_column(String(64), primary_key=True)
    model_run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    target_funding_time: Mapped[int] = mapped_column(BigInteger, nullable=False)
    current_funding_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    predicted_funding_rate: Mapped[float] = mapped_column(Float, nullable=False)
    actual_funding_rate: Mapped[float | None] = mapped_column(Float, nullable=True)


class ModelEvaluation(Base):
    __tablename__ = "model_evaluations"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    model_name: Mapped[str] = mapped_column(String(64), primary_key=True)
    scope: Mapped[str] = mapped_column(String(64), primary_key=True)
    train_start: Mapped[int] = mapped_column(BigInteger, nullable=False)
    train_end: Mapped[int] = mapped_column(BigInteger, nullable=False)
    test_start: Mapped[int] = mapped_column(BigInteger, nullable=False)
    test_end: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False)
    mae: Mapped[float] = mapped_column(Float, nullable=False)
    rmse: Mapped[float] = mapped_column(Float, nullable=False)
    r2: Mapped[float] = mapped_column(Float, nullable=False)
    median_absolute_error: Mapped[float] = mapped_column(Float, nullable=False)


_engine: Engine | None = None
_session_factory: sessionmaker | None = None


def _database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if url:
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url.removeprefix("postgres://")
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url.removeprefix("postgresql://")
        return url
    if os.environ.get("RENDER"):
        raise RuntimeError("Render 環境必須設定持久化 PostgreSQL 的 DATABASE_URL")
    instance_dir = Path(__file__).resolve().parents[1] / "instance"
    day1_path = instance_dir / "funding_prediction_day1.sqlite3"
    local_path = day1_path if day1_path.exists() else instance_dir / "funding_prediction.sqlite3"
    local_path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{local_path.as_posix()}"


def get_engine() -> Engine:
    global _engine, _session_factory
    if _engine is None:
        url = _database_url()
        options: dict[str, Any] = {"pool_pre_ping": True}
        if url.startswith("sqlite:"):
            options["connect_args"] = {"check_same_thread": False, "timeout": 30}
        _engine = create_engine(url, **options)
        _session_factory = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def initialize_database() -> None:
    engine = get_engine()
    Base.metadata.create_all(engine)
    columns = {column["name"] for column in inspect(engine).get_columns("tracked_symbols")}
    if "market_cap_source" not in columns:
        with engine.begin() as connection:
            connection.execute(text(
                "ALTER TABLE tracked_symbols ADD COLUMN market_cap_source "
                "VARCHAR(64) NOT NULL DEFAULT 'coingecko'"
            ))


def make_session():
    get_engine()
    assert _session_factory is not None
    return _session_factory()


def insert_ignore(
    session, model, records: list[dict[str, Any]], batch_size: int = 100
) -> int:
    """Insert a batch while ignoring already downloaded primary keys."""
    if not records:
        return 0
    if batch_size < 1:
        raise ValueError("batch_size 必須至少為 1")
    dialect = session.bind.dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        raise RuntimeError(f"不支援的資料庫：{dialect}")
    inserted = 0
    # Keep the default parameter count safe for older SQLite builds as well.
    primary_key = tuple(model.__table__.primary_key.columns)
    for offset in range(0, len(records), batch_size):
        statement = insert(model).values(
            records[offset:offset + batch_size]
        ).on_conflict_do_nothing()
        if dialect == "postgresql":
            # Neon/psycopg may report rowcount=-1 for multi-row inserts.
            statement = statement.returning(*primary_key)
        result = session.execute(statement)
        if dialect == "postgresql":
            inserted += len(result.fetchall())
        else:
            inserted += result.rowcount or 0
    return inserted
