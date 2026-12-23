"""Historical data pipeline: fill the local store from public Binance.US bars."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from .adapter import PublicMarketDataClient
from .store import LocalDataStore, assert_in_range, ensure_complete, first_grid_bar, grid_bar_count


class DataFetchError(RuntimeError):
    """Raised when a requested history cannot be fetched or verified."""


def _count_for_range(
    start: int, end: int, timeframe_ms: int, download_limit: int
) -> int:
    if end <= start or timeframe_ms <= 0:
        return 0
    first = first_grid_bar(start, timeframe_ms)
    if first >= end:
        return 0
    return (end - 1 - first) // timeframe_ms + 1


def ensure_bars(
    client: PublicMarketDataClient,
    store: LocalDataStore,
    symbol: str,
    timeframe: str,
    start: int,
    end: int,
    *,
    download_limit: int = 1000,
    max_pages: int = 100,
) -> pd.DataFrame:
    """Return a complete, verified OHLCV frame for [start, end).

    If the local store already covers the range on the exchange's regular grid,
    no network call is made. Otherwise the missing range is fetched, written, and
    re-read. Partial results are never returned: on any shortage the call raises
    :class:`DataFetchError`.
    """
    if end <= start:
        raise DataFetchError("end must be greater than start")
    if download_limit < 1:
        raise DataFetchError("download_limit must be >= 1")
    if max_pages < 1:
        raise DataFetchError("max_pages must be >= 1")

    timeframe_ms = _timeframe_ms(timeframe)
    expected = _count_for_range(start, end, timeframe_ms, download_limit)
    if expected <= 0:
        raise DataFetchError(f"no bars in the requested range for {symbol} {timeframe}")

    existing = store.fetch(symbol, timeframe, start, end)
    if ensure_complete(existing, symbol, timeframe, start, end):
        return existing

    frame = client.fetch_range(
        symbol,
        timeframe,
        start,
        end,
        limit=download_limit,
        max_pages=max_pages,
    )
    if frame.empty:
        raise DataFetchError(
            f"no public data returned for {symbol} {timeframe} in [{start}, {end})"
        )
    written = store.upsert(frame, symbol, timeframe)
    if written <= 0:
        raise DataFetchError("store accepted zero rows from the exchange response")

    verified = store.fetch(symbol, timeframe, start, end)
    if not ensure_complete(verified, symbol, timeframe, start, end):
        first = int(verified["timestamp"].min()) if not verified.empty else None
        last = int(verified["timestamp"].max()) if not verified.empty else None
        raise DataFetchError(
            f"incomplete data for {symbol} {timeframe}: expected {expected} bars "
            f"in [{start}, {end}), got {len(verified)} spanning [{first}, {last})"
        )
    return verified


def _timeframe_ms(timeframe: str) -> int:
    units = {"m": 60_000, "h": 3_600_000, "d": 86_400_000, "w": 604_800_000}
    if (
        not isinstance(timeframe, str)
        or len(timeframe) < 2
        or not timeframe[:-1].isdigit()
        or timeframe[-1] not in units
    ):
        raise DataFetchError(f"invalid timeframe: {timeframe!r}")
    return int(timeframe[:-1]) * units[timeframe[-1]]


def fetch_range(
    client: PublicMarketDataClient,
    store: LocalDataStore,
    symbol: str,
    timeframe: str,
    start: int,
    end: int,
    *,
    download_limit: int = 1000,
    max_pages: int = 100,
) -> pd.DataFrame:
    """Alias for :func:`ensure_bars` with an explicit, verified range."""
    return ensure_bars(
        client,
        store,
        symbol,
        timeframe,
        start,
        end,
        download_limit=download_limit,
        max_pages=max_pages,
    )


def load_range(
    store: LocalDataStore,
    symbol: str,
    timeframe: str,
    start: int,
    end: int,
) -> pd.DataFrame:
    """Read a complete range from the local store without network access.

    Raises :class:`DataFetchError` when the stored bars do not form a complete
    regular grid for the requested half-open range.
    """
    if end <= start:
        raise DataFetchError("end must be greater than start")
    frame = store.fetch(symbol, timeframe, start, end)
    assert_in_range(frame, start, end)
    expected = grid_bar_count(start, end, _timeframe_ms(timeframe))
    if not ensure_complete(frame, symbol, timeframe, start, end):
        raise DataFetchError(
            f"incomplete local data for {symbol} {timeframe}: expected {expected} bars "
            f"in [{start}, {end}), got {len(frame)}"
        )
    return frame