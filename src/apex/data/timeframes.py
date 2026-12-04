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