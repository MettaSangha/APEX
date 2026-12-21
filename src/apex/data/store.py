"""Local SQLite bar store for APEX v2.

The store is the single source of truth for historical bars. It is intentionally
simple: one table, deterministic keys, and strict validation on write. No market
data is cached anywhere else.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

import numpy as np
import pandas as pd

from .adapter import DataValidationError
from .timeframes import _timeframe_ms

SCHEMA_VERSION = "1"

BAR_COLUMNS = [
    "timestamp",
    "symbol",
    "timeframe",
    "open",
    "high",
    "low",
    "close",
    "volume",
]

_CREATE_SQL = """
CREATE TABLE IF NOT EXISTS bars (
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    timestamp INTEGER NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    volume REAL NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (symbol, timeframe, timestamp)
) WITHOUT ROWID;
"""

_INSERT_SQL = """
INSERT INTO bars (
    symbol, timeframe, timestamp, open, high, low, close, volume, fetched_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(symbol, timeframe, timestamp) DO UPDATE SET
    open = excluded.open,
    high = excluded.high,
    low = excluded.low,
    close = excluded.close,
    volume = excluded.volume,
    fetched_at = excluded.fetched_at;
"""


class DataStoreError(ValueError):
    """Raised when a bar frame is invalid or a store operation fails."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_STORE_COLUMNS = ("timestamp", "open", "high", "low", "close", "volume")


def _prepare_frame(
    frame: pd.DataFrame, symbol: str, timeframe: str
) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame):
        raise DataStoreError("bar source must be a pandas DataFrame")
    if not isinstance(symbol, str) or not symbol.strip():
        raise DataStoreError("symbol must be a non-empty string")
    if not isinstance(timeframe, str) or not timeframe.strip():
        raise DataStoreError("timeframe must be a non-empty string")

    missing = [column for column in _STORE_COLUMNS if column not in frame.columns]
    if missing:
        raise DataStoreError(f"bar frame is missing columns: {', '.join(missing)}")

    out = frame.loc[:, list(_STORE_COLUMNS)].copy()
    out["symbol"] = symbol
    out["timeframe"] = timeframe

    ts = pd.to_numeric(out["timestamp"], errors="coerce")
    if ts.isna().any():
        raise DataStoreError("timestamp contains non-numeric or missing values")
    if not np.all(np.equal(np.mod(ts.to_numpy(dtype=float), 1.0), 0.0)):
        raise DataStoreError("timestamp must be integer epoch milliseconds")
    out["timestamp"] = ts.astype("int64")

    for column in ("open", "high", "low", "close", "volume"):
        out[column] = pd.to_numeric(out[column], errors="coerce")

    values = out[["open", "high", "low", "close", "volume"]].to_numpy(dtype=float)
    if not np.all(np.isfinite(values)):
        raise DataStoreError("OHLCV contains non-finite values")
    if np.any(values[:, 0] <= 0) or np.any(values[:, 1] <= 0) or np.any(values[:, 2] <= 0) or np.any(values[:, 3] <= 0):
        raise DataStoreError("open, high, low and close must be positive")
    if np.any(values[:, 4] < 0):
        raise DataStoreError("volume must be non-negative")
    if np.any(values[:, 1] < np.maximum(values[:, 0], values[:, 3])):
        raise DataStoreError("high must be >= max(open, close)")
    if np.any(values[:, 2] > np.minimum(values[:, 0], values[:, 3])):
        raise DataStoreError("low must be <= min(open, close)")

    out = out.sort_values("timestamp", kind="mergesort").reset_index(drop=True)
    if out["timestamp"].duplicated().any():
        raise DataStoreError("bar frame contains duplicate timestamps")
    return out


class LocalDataStore:
    """A small SQLite bar store.

    Timestamps are integer epoch milliseconds. Time ranges are half-open:
    ``fetch(symbol, timeframe, start, end)`` includes ``start`` and excludes
    ``end``. ``upsert`` is idempotent per (symbol, timeframe, timestamp).
    """

    def __init__(self, path: str | Path):
        raw_path = str(path)
        self.path = Path(raw_path).expanduser()
        self._memory = raw_path == ":memory:"
        self._memory_connection: sqlite3.Connection | None = None
        if self._memory:
            # A private in-memory database is per connection, so keep one
            # persistent connection for the store's lifetime. Otherwise the
            # schema created during construction would vanish on the next query.
            self._memory_connection = sqlite3.connect(":memory:")
            self._memory_connection.row_factory = sqlite3.Row
            self._memory_connection.execute("PRAGMA busy_timeout=5000")
            self._initialize_schema(self._memory_connection)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            self._initialize_schema(connection)

    def _initialize_schema(self, connection: sqlite3.Connection) -> None:
        if not self._memory:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
        connection.executescript(_CREATE_SQL)
        connection.execute(
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
            (SCHEMA_VERSION,),
        )
        connection.commit()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if self._memory:
            if self._memory_connection is None:
                raise DataStoreError("in-memory data store is closed")
            yield self._memory_connection
            return
        connection = sqlite3.connect(self.path, timeout=30.0)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA busy_timeout=5000")
            yield connection
        finally:
            connection.close()

    def upsert(self, frame: pd.DataFrame, symbol: str, timeframe: str) -> int:
        """Insert or replace bars and return the number of rows written."""
        prepared = _prepare_frame(frame, symbol, timeframe)
        if prepared.empty:
            return 0
        fetched_at = _utc_now()
        rows = [
            (
                symbol,
                timeframe,
                int(timestamp),
                float(row.open),
                float(row.high),
                float(row.low),
                float(row.close),
                float(row.volume),
                fetched_at,
            )
            for timestamp, row in prepared.set_index("timestamp").iterrows()
        ]
        with self._connect() as connection:
            connection.executemany(_INSERT_SQL, rows)
            connection.commit()
        return len(rows)

    def fetch(
        self,
        symbol: str,
        timeframe: str,
        start: int | None = None,
        end: int | None = None,
    ) -> pd.DataFrame:
        """Return bars in the half-open range, ordered by timestamp."""
        query = (
            "SELECT symbol, timeframe, timestamp, open, high, low, close, volume "
            "FROM bars WHERE symbol = ? AND timeframe = ?"
        )
        parameters: list[Any] = [symbol, timeframe]
        if start is not None:
            query += " AND timestamp >= ?"
            parameters.append(int(start))
        if end is not None:
            query += " AND timestamp < ?"
            parameters.append(int(end))
        query += " ORDER BY timestamp"

        with self._connect() as connection:
            rows = connection.execute(query, parameters).fetchall()

        if not rows:
            return pd.DataFrame(columns=BAR_COLUMNS)
        return pd.DataFrame([dict(row) for row in rows], columns=BAR_COLUMNS)

    def count(
        self,
        symbol: str,
        timeframe: str,
        start: int | None = None,
        end: int | None = None,
    ) -> int:
        query = "SELECT COUNT(*) AS n FROM bars WHERE symbol = ? AND timeframe = ?"
        parameters: list[Any] = [symbol, timeframe]
        if start is not None:
            query += " AND timestamp >= ?"
            parameters.append(int(start))
        if end is not None:
            query += " AND timestamp < ?"
            parameters.append(int(end))
        with self._connect() as connection:
            return int(connection.execute(query, parameters).fetchone()["n"])

    def bounds(
        self, symbol: str, timeframe: str
    ) -> tuple[int | None, int | None] | None:
        """Return the inclusive (min, max) timestamp range, or None if empty."""
        query = (
            "SELECT MIN(timestamp) AS min_ts, MAX(timestamp) AS max_ts "
            "FROM bars WHERE symbol = ? AND timeframe = ?"
        )
        with self._connect() as connection:
            row = connection.execute(query, (symbol, timeframe)).fetchone()
        if row is None or row["min_ts"] is None:
            return None
        return int(row["min_ts"]), int(row["max_ts"])

    def close(self) -> None:
        """Close the persistent in-memory connection when one is held."""
        if self._memory_connection is not None:
            self._memory_connection.close()
            self._memory_connection = None

    def __enter__(self) -> "LocalDataStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

_WEEK_MS = 604_800_000
_DAY_MS = 86_400_000


def first_grid_bar(start: int, timeframe_ms: int) -> int:
    """Return the first regular grid bar at or after ``start``.

    Binance 1w candles open Monday 00:00 UTC. The epoch week is Thursday, so
    the weekly grid uses a four-day offset.
    """
    if timeframe_ms == _WEEK_MS:
        return start + ((4 * _DAY_MS - start) % _WEEK_MS)
    return start + ((-start) % timeframe_ms)


def grid_bar_count(start: int, end: int, timeframe_ms: int) -> int:
    """Number of regular grid bars in the half-open [start, end) range."""
    if end <= start or timeframe_ms <= 0:
        return 0
    first = first_grid_bar(start, timeframe_ms)
    if first >= end:
        return 0
    return (end - 1 - first) // timeframe_ms + 1


def _validate_timeframe(timeframe: str) -> int:
    try:
        return _timeframe_ms(timeframe)
    except (DataValidationError, ValueError) as exc:
        raise DataStoreError(f"invalid timeframe: {timeframe!r}") from exc


def ensure_complete(
    frame: pd.DataFrame,
    symbol: str,
    timeframe: str,
    start: int,
    end: int,
) -> bool:
    """Return True when ``frame`` is a complete regular grid for the range."""
    tf = _validate_timeframe(timeframe)
    expected = grid_bar_count(start, end, tf)
    if expected <= 0:
        return False
    if frame.empty:
        return False
    timestamps = frame["timestamp"].to_numpy(dtype="int64")
    if len(timestamps) != expected:
        return False
    first = first_grid_bar(start, tf)
    # Require the exact grid: length plus endpoints is not enough, because a
    # duplicated interior bar with a missing neighbour still matches both.
    expected_grid = first + np.arange(expected, dtype="int64") * tf
    return bool(np.array_equal(timestamps, expected_grid))


def assert_in_range(frame: pd.DataFrame, start: int, end: int) -> None:
    if frame.empty:
        raise DataStoreError("bar frame is empty")
    first = int(frame["timestamp"].min())
    last = int(frame["timestamp"].max())
    if first < start or last >= end:
        raise DataStoreError(
            f"bar frame spans [{first}, {last}) but the requested range is [{start}, {end})"
        )