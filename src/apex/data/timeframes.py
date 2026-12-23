"""Timeframe validation and millisecond conversion.

Kept separate from :mod:`apex.data.adapter` so the backtest and CLI can use it
without importing the optional CCXT dependency (and its noisy install-time
git-version probe).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

SUPPORTED_TIMEFRAMES = ("1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w")


class DataError(RuntimeError):
    """Base class for data-layer failures."""


class DataValidationError(DataError):
    """Raised when market data fails a structural or OHLCV validation rule."""


def _to_utc_ms(value: Any) -> int:
    """Normalize a CCXT timestamp (ms int, datetime, or ISO string) to UTC ms."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return int(value.timestamp() * 1000)
    if isinstance(value, bool):
        raise TypeError("Boolean is not a valid timestamp")
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        return _to_utc_ms(datetime.fromisoformat(value.replace("Z", "+00:00")))
    raise TypeError(f"Unsupported timestamp: {type(value)!r}")


def _timeframe_ms(timeframe: str) -> int:
    """Return milliseconds for a supported CCXT timeframe string."""
    if not isinstance(timeframe, str) or timeframe not in SUPPORTED_TIMEFRAMES:
        raise DataValidationError(
            f"Unsupported timeframe {timeframe!r}; supported: {SUPPORTED_TIMEFRAMES}"
        )
    units = {"m": 60_000, "h": 3_600_000, "d": 86_400_000, "w": 604_800_000}
    number = int(timeframe[:-1])
    return number * units[timeframe[-1]]


_WEEK_MS = 604_800_000
_DAY_MS = 86_400_000
# 2024-01-01T00:00:00Z, a Monday used as the 1w grid anchor.
_MONDAY_2024_01_01 = 1_704_067_200_000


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


def bar_floor(timestamp: int, timeframe_ms: int) -> int:
    """Return the grid bar start at or before ``timestamp``."""
    if timeframe_ms == _WEEK_MS:
        # Floor division, not modulo: a timestamp exactly on a later week must
        # return that week's Monday, not the anchor week's Monday.
        return _MONDAY_2024_01_01 + ((timestamp - _MONDAY_2024_01_01) // _WEEK_MS) * _WEEK_MS
    return timestamp - (timestamp % timeframe_ms)


def is_aligned(timestamp: int, timeframe_ms: int) -> bool:
    """Return True when ``timestamp`` is a grid bar open time."""
    return timestamp == bar_floor(timestamp, timeframe_ms)


def grid_timestamps(start: int, end: int, timeframe_ms: int):
    """Yield grid bar timestamps in the half-open [start, end) range."""
    first = first_grid_bar(start, timeframe_ms)
    while first < end:
        yield first
        first += timeframe_ms