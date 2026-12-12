"""Small SQLite cache for prediction dashboard responses.

The cache is intentionally rebuildable from the primary database. On Render's
ephemeral filesystem it may disappear on restart, so callers must tolerate a
cache miss and refresh it in the background.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any

_initialized = False


def _database_path() -> str:
    path = os.environ.get("FUNDING_CACHE_DB_PATH") or os.path.join(
        tempfile.gettempdir(), "funding_prediction_cache.sqlite3"
    )
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    return path


def _connect() -> sqlite3.Connection:
    connection = sqlite3.connect(_database_path(), timeout=20)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=20000")
    return connection


def initialize_cache() -> None:
    global _initialized
    if _initialized:
        return
    with _connect() as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS prediction_cache "
            "(cache_key TEXT PRIMARY KEY, payload_json TEXT NOT NULL)"
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS prediction_cache_state "
            "(state_key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
    _initialized = True


def get_cached(key: str) -> dict[str, Any] | None:
    initialize_cache()
    with _connect() as connection:
        row = connection.execute(
            "SELECT payload_json FROM prediction_cache WHERE cache_key = ?", (key,)
        ).fetchone()
    return json.loads(row[0]) if row else None


def replace_cache(payloads: dict[str, dict[str, Any]]) -> int:
    """Publish one complete snapshot atomically; old data survives failed refreshes."""
    initialize_cache()
    encoded = [
        (key, json.dumps(value, ensure_ascii=False, separators=(",", ":")))
        for key, value in payloads.items()
    ]
    now_ms = str(int(time.time() * 1000))
    with _connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("DELETE FROM prediction_cache")
        connection.executemany(
            "INSERT INTO prediction_cache(cache_key, payload_json) VALUES (?, ?)", encoded
        )
        connection.execute(
            "INSERT INTO prediction_cache_state(state_key, value) VALUES ('updated_at_ms', ?) "
            "ON CONFLICT(state_key) DO UPDATE SET value=excluded.value", (now_ms,)
        )
    return len(encoded)


def cache_updated_at() -> int | None:
    initialize_cache()
    with _connect() as connection:
        row = connection.execute(
            "SELECT value FROM prediction_cache_state WHERE state_key='updated_at_ms'"
        ).fetchone()
    return int(row[0]) if row else None
