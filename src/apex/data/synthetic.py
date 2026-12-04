"""Deterministic synthetic market-data client for offline research and tests."""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from ..backtest.panel import synthetic_bars
from .timeframes import _timeframe_ms


class SyntheticMarketDataClient:
    """A small client that generates the exact OHLCV grid APEX expects.

    The client is intentionally exchange-independent: it never performs
    network I/O and returns a complete, verified frame for the requested
    window. It is for reproducible research, smoke tests, and demo data only;
    it must not be used as evidence of live market behaviour.
    """

    exchange_id = "synthetic"
    market_type = "spot"

    def __init__(self, *, symbol: str = "BTC/USD", timeframe: str = "1h", seed: int = 7) -> None:
        self.symbol = symbol
        self.timeframe = timeframe
        self.seed = int(seed)

    def fetch_range(
        self,
        symbol: str,
        timeframe: str,
        start: int,
        end: int,
        *,
        limit: int = 1000,
        max_pages: int = 100,
    ) -> pd.DataFrame:
        if symbol != self.symbol:
            raise ValueError(f"synthetic client only serves {self.symbol!r}, got {symbol!r}")
        if timeframe != self.timeframe:
            raise ValueError(
                f"synthetic client only serves {self.timeframe!r}, got {timeframe!r}"
            )
        if start >= end:
            raise ValueError("start must be before end")
        if limit < 1:
            raise ValueError("limit must be >= 1")
        if max_pages < 1:
            raise ValueError("max_pages must be >= 1")

        timeframe_ms = _timeframe_ms(timeframe)
        aligned_start = start + ((-start) % timeframe_ms)
        if aligned_start >= end:
            raise ValueError("no bars in the requested range for the synthetic client")
        expected = (end - 1 - aligned_start) // timeframe_ms + 1
        bars = synthetic_bars(
            bars=expected,
            symbol=symbol,
            timeframe=timeframe,
            start=datetime.fromtimestamp(aligned_start / 1000, tz=timezone.utc),
            seed=self.seed,
        )
        return bars