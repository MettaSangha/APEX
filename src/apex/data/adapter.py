"""Public Binance.US market-data adapter.

Only public CCXT methods are exposed. The wrapper rejects any private,
order, balance, futures, or derivatives method before it can be called.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

import ccxt
import pandas as pd

from ..safety import PublicExchangeView, enforce_public_only, SafetyViolation


ALLOWED_METHODS = frozenset(
    {
        "fetch_ohlcv",
        "fetch_ticker",
        "fetch_trades",
        "fetch_markets",
        "fetch_order_book",
        "fetch_timeserviceparams",
        "load_markets",
    }
)


def _to_utc_ms(value: Any) -> int:
    """Normalize a CCXT timestamp (ms int, datetime, or ISO string) to UTC ms."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return int(value.timestamp() * 1000)
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        return _to_utc_ms(datetime.fromisoformat(value.replace("Z", "+00:00")))
    raise TypeError(f"Unsupported timestamp: {type(value)!r}")


def _normalize_rows(rows: Sequence[Sequence[Any]], timeframe_ms: int) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(
            columns=["timestamp", "open", "high", "low", "close", "volume", "source", "fetched_at"]
        )

    parsed: list[dict[str, Any]] = []
    for row in rows:
        if len(row) < 6:
            raise ValueError(f"Malformed OHLCV row (expected >=6 fields): {row!r}")
        ts = _to_utc_ms(row[0])
        o, h, l, c, v = (float(row[i]) for i in range(1, 6))
        if not all(map(lambda x: x == x and abs(x) != float("inf"), (o, h, l, c, v))):
            raise ValueError(f"Non-finite OHLCV value in row: {row!r}")
        if o <= 0 or h <= 0 or l <= 0 or c <= 0:
            raise ValueError(f"Non-positive price in row: {row!r}")
        if h < l:
            raise ValueError(f"High < low in row: {row!r}")
        parsed.append(
            {
                "timestamp": ts,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": v,
            }
        )

    df = pd.DataFrame(parsed).sort_values("timestamp", kind="mergesort").drop_duplicates("timestamp", keep="last")
    df = df.reset_index(drop=True)
    df["source"] = "binanceus.public"
    df["fetched_at"] = datetime.now(timezone.utc).isoformat()
    df["timeframe"] = _timeframe_from_ms(timeframe_ms)
    return df[
        ["timestamp", "timeframe", "open", "high", "low", "close", "volume", "source", "fetched_at"]
    ]


def _timeframe_from_ms(ms: int) -> str:
    """Best-effort timeframe label for a bar interval in milliseconds."""
    for label, width in {
        "1m": 60_000,
        "5m": 300_000,
        "15m": 900_000,
        "30m": 1_800_000,
        "1h": 3_600_000,
        "4h": 14_400_000,
        "1d": 86_400_000,
    }.items():
        if ms == width:
            return label
    return f"{ms}ms"


class PublicMarketDataClient:
    """Public-only Binance.US client.

    The only exchange object passed to the rest of the system is a
    PublicExchangeView, which exposes the allowlist in safety.py and raises
    SafetyViolation for every other attribute.
    """

    def __init__(
        self,
        exchange: Any | None = None,
        *,
        enable_rate_limit: bool = True,
        options: dict[str, Any] | None = None,
    ) -> None:
        if exchange is None:
            exchange = ccxt.binanceus(
                {
                    "enableRateLimit": enable_rate_limit,
                    "options": {"defaultType": "spot", **(options or {})},
                }
            )
        self._exchange = enforce_public_only(exchange)
        self._raw = exchange

    @property
    def exchange_id(self) -> str:
        return str(self._exchange.id)

    @property
    def market_type(self) -> str:
        return str(self._exchange.options.get("defaultType", "spot"))

    def fetch_ohlcv(
        self,
        symbol: str,
        timeframe: str = "1h",
        since: int | str | datetime | None = None,
        limit: int = 1000,
    ) -> pd.DataFrame:
        rows = self._exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=limit)
        return _normalize_rows(rows, _timeframe_ms(timeframe))

    def fetch_ticker(self, symbol: str) -> dict[str, Any]:
        return self._exchange.fetch_ticker(symbol)

    def fetch_trades(self, symbol: str, since: int | str | datetime | None = None, limit: int = 1000) -> list[dict[str, Any]]:
        return self._exchange.fetch_trades(symbol, since=since, limit=limit)

    def fetch_markets(self) -> list[dict[str, Any]]:
        return self._exchange.fetch_markets()

    def fetch_order_book(self, symbol: str, limit: int = 100) -> dict[str, Any]:
        return self._exchange.fetch_order_book(symbol, limit=limit)

    def fetch_timeserviceparams(self) -> dict[str, Any]:
        return self._exchange.fetch_timeserviceparams()

    def load_markets(self) -> dict[str, Any]:
        return self._exchange.load_markets()


def _timeframe_ms(timeframe: str) -> int:
    """Return milliseconds for a CCXT timeframe string."""
    units = {"m": 60_000, "h": 3_600_000, "d": 86_400_000, "w": 604_800_000, "M": 2_592_000_000}
    if not timeframe or not isinstance(timeframe, str):
        raise ValueError(f"Invalid timeframe: {timeframe!r}")
    number = ""
    for ch in timeframe:
        if ch.isdigit():
            number += ch
        elif ch in units:
            break
        else:
            raise ValueError(f"Invalid timeframe: {timeframe!r}")
    if not number or timeframe[-1] not in units:
        raise ValueError(f"Invalid timeframe: {timeframe!r}")
    return int(number) * units[timeframe[-1]]


__all__ = ["PublicMarketDataClient", "ALLOWED_METHODS"]
