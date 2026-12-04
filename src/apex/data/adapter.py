"""Public Binance.US market-data adapter.

Only public CCXT methods are exposed. The wrapper rejects any private,
order, balance, futures, or derivatives method before it can be called.

The adapter adds three layers the raw exchange does not provide:

1. A closed public allowlist enforced by :class:`~apex.safety.PublicExchangeView`.
2. Retry with exponential backoff for transient network/availability errors.
3. Range pagination, merging, normalization, and OHLCV validation.

No credentials are used. No private endpoint is reachable through the
public client.
"""

from __future__ import annotations

import math
import random
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable, Sequence

import ccxt
import pandas as pd

from ..safety import enforce_public_only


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

SUPPORTED_TIMEFRAMES = ("1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w")

COLUMNS = [
    "timestamp",
    "symbol",
    "timeframe",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "source",
    "fetched_at",
]

_SYMBOL_RE = re.compile(r"^[A-Z0-9]{1,20}/[A-Z0-9]{1,20}$")


class DataError(RuntimeError):
    """Base class for data-layer failures."""


class DataValidationError(DataError):
    """Raised when market data fails a structural or OHLCV validation rule."""


class DataFetchError(DataError):
    """Raised when a transient exchange error is not recovered before the retry limit."""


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


def _empty_frame(symbol: str, timeframe: str) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "timestamp": pd.Series(dtype="int64"),
            "symbol": pd.Series(dtype="string"),
            "timeframe": pd.Series(dtype="string"),
            "open": pd.Series(dtype="float64"),
            "high": pd.Series(dtype="float64"),
            "low": pd.Series(dtype="float64"),
            "close": pd.Series(dtype="float64"),
            "volume": pd.Series(dtype="float64"),
            "source": pd.Series(dtype="string"),
            "fetched_at": pd.Series(dtype="string"),
        }
    )


def _normalize_rows(
    rows: Sequence[Sequence[Any]],
    timeframe: str,
    symbol: str,
    *,
    fetched_at: datetime | None = None,
) -> pd.DataFrame:
    """Validate and normalize a batch of CCXT OHLCV rows.

    Raises DataValidationError for malformed rows, non-finite or non-positive
    prices, high < low, open/close outside the high/low range, duplicate
    timestamps, or unsupported timeframes.
    """
    if not isinstance(timeframe, str) or timeframe not in SUPPORTED_TIMEFRAMES:
        raise DataValidationError(
            f"Unsupported timeframe {timeframe!r}; supported: {SUPPORTED_TIMEFRAMES}"
        )
    if not isinstance(symbol, str) or not _SYMBOL_RE.match(symbol):
        raise DataValidationError(f"Invalid Binance.US symbol format: {symbol!r}")

    if rows is None:
        return _empty_frame(symbol, timeframe)

    try:
        row_count = len(rows)
    except TypeError as exc:
        raise DataValidationError(f"OHLCV rows must be a sequence: {rows!r}") from exc

    if row_count == 0:
        return _empty_frame(symbol, timeframe)

    parsed: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            raise DataValidationError(f"Malformed OHLCV row {index} (expected >=6 fields): {row!r}")
        try:
            ts = _to_utc_ms(row[0])
            o, h, l, c, v = (float(row[i]) for i in range(1, 6))
        except (TypeError, ValueError) as exc:
            raise DataValidationError(f"Non-numeric OHLCV value in row {index}: {row!r}") from exc

        if not all(math.isfinite(x) for x in (o, h, l, c, v)):
            raise DataValidationError(f"Non-finite OHLCV value in row {index}: {row!r}")
        if ts <= 0:
            raise DataValidationError(f"Non-positive timestamp in row {index}: {row!r}")
        if o <= 0 or h <= 0 or l <= 0 or c <= 0:
            raise DataValidationError(f"Non-positive price in row {index}: {row!r}")
        if v < 0:
            raise DataValidationError(f"Negative volume in row {index}: {row!r}")
        if h < l:
            raise DataValidationError(f"High < low in row {index}: {row!r}")
        if o > h or o < l or c > h or c < l:
            raise DataValidationError(f"OHLC consistency failure in row {index}: {row!r}")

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

    df = pd.DataFrame(parsed).sort_values("timestamp", kind="mergesort").reset_index(drop=True)
    if df["timestamp"].duplicated().any():
        raise DataValidationError("Duplicate timestamps in OHLCV batch")
    if not df["timestamp"].is_monotonic_increasing:
        raise DataValidationError("OHLCV timestamps are not strictly increasing after normalization")

    fetched = (fetched_at or datetime.now(timezone.utc)).isoformat()
    df["symbol"] = symbol
    df["timeframe"] = timeframe
    df["source"] = "binanceus.public"
    df["fetched_at"] = fetched
    return df[COLUMNS]


def _is_retryable(exc: BaseException) -> bool:
    return isinstance(
        exc,
        (
            ccxt.NetworkError,
            ccxt.RequestTimeout,
            ccxt.DDoSProtection,
            ccxt.ExchangeNotAvailable,
            ccxt.RateLimitExceeded,
            ccxt.InvalidNonce,
        ),
    )


def _with_retry(
    operation: Callable[[], Any],
    *,
    max_attempts: int,
    base_delay: float,
    max_delay: float,
    description: str,
):
    """Retry transient failures with capped exponential backoff and jitter."""
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")
    if base_delay < 0 or max_delay < base_delay:
        raise ValueError("Require 0 <= base_delay <= max_delay")

    last_exc: BaseException | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return operation()
        except Exception as exc:  # noqa: BLE001 - retry classification is explicit below
            last_exc = exc
            if not _is_retryable(exc) or attempt >= max_attempts:
                if _is_retryable(exc):
                    raise DataFetchError(
                        f"{description} failed after {attempt} attempt(s): {exc}"
                    ) from exc
                raise
            delay = min(max_delay, base_delay * (2 ** (attempt - 1)))
            delay *= 0.5 + random.random()  # jitter in [0.5, 1.5)
            time.sleep(delay)
    raise DataFetchError(f"{description} failed: {last_exc}") from last_exc


class PublicMarketDataClient:
    """Public-only Binance.US client.

    The only exchange object retained is a PublicExchangeView, which exposes
    the allowlist in safety.py and raises SafetyViolation for every other
    attribute. Raw private/order/balance objects are not stored.

    Parameters
    ----------
    exchange:
        Optional pre-built ccxt exchange. For tests only; it must be a
        Binance.US spot instance with a public api.binance.us URL.
    enable_rate_limit:
        Passed to ccxt when constructing the default exchange.
    max_attempts, base_delay, max_delay:
        Retry policy for transient network errors.
    """

    def __init__(
        self,
        exchange: Any | None = None,
        *,
        enable_rate_limit: bool = True,
        max_attempts: int = 4,
        base_delay: float = 0.25,
        max_delay: float = 5.0,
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
        self._max_attempts = max_attempts
        self._base_delay = base_delay
        self._max_delay = max_delay

    @property
    def exchange_id(self) -> str:
        return str(self._exchange.id)

    @property
    def market_type(self) -> str:
        return str(self._exchange.options.get("defaultType", "spot"))

    def _fetch_page(
        self,
        symbol: str,
        timeframe: str,
        since: int | None,
        limit: int,
    ) -> list[Sequence[Any]]:
        return self._exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=limit)

    def fetch_ohlcv(
        self,
        symbol: str,
        timeframe: str = "1h",
        since: int | str | datetime | None = None,
        limit: int = 1000,
    ) -> pd.DataFrame:
        """Fetch one page of OHLCV data with validation and transient retries."""
        self._validate_symbol(symbol)
        self._validate_timeframe(timeframe)
        if not isinstance(limit, int) or isinstance(limit, bool) or not (1 <= limit <= 1000):
            raise DataValidationError("limit must be an integer in [1, 1000]")
        since_ms: int | None = None if since is None else _to_utc_ms(since)
        if since_ms is not None and since_ms <= 0:
            raise DataValidationError("since must be a positive UTC timestamp or None")

        rows = _with_retry(
            lambda: self._fetch_page(symbol, timeframe, since_ms, limit),
            max_attempts=self._max_attempts,
            base_delay=self._base_delay,
            max_delay=self._max_delay,
            description=f"fetch_ohlcv({symbol}, {timeframe})",
        )
        return _normalize_rows(rows, timeframe, symbol)

    def fetch_range(
        self,
        symbol: str,
        timeframe: str,
        start: int | str | datetime,
        end: int | str | datetime,
        *,
        limit: int = 1000,
        max_pages: int = 100,
    ) -> pd.DataFrame:
        """Fetch a half-open bar range [start, end) with pagination and validation.

        Each page is validated as it arrives. Pages are merged by timestamp;
        conflicting duplicates are rejected. The returned frame is sorted and
        contains only bars whose open timestamp is in [start, end).
        """
        self._validate_symbol(symbol)
        self._validate_timeframe(timeframe)
        if not isinstance(limit, int) or isinstance(limit, bool) or not (1 <= limit <= 1000):
            raise DataValidationError("limit must be an integer in [1, 1000]")
        if not isinstance(max_pages, int) or isinstance(max_pages, bool) or max_pages < 1:
            raise DataValidationError("max_pages must be an integer >= 1")

        start_ms = _to_utc_ms(start)
        end_ms = _to_utc_ms(end)
        if start_ms <= 0 or end_ms <= 0:
            raise DataValidationError("start and end must be positive UTC timestamps")
        if start_ms >= end_ms:
            raise DataValidationError("start must be strictly before end")

        since = start_ms
        raw_rows: list[Sequence[Any]] = []
        pages = 0

        while True:
            rows = _with_retry(
                lambda: self._fetch_page(symbol, timeframe, since, limit),
                max_attempts=self._max_attempts,
                base_delay=self._base_delay,
                max_delay=self._max_delay,
                description=f"fetch_range({symbol}, {timeframe}, since={since})",
            )
            pages += 1
            if not rows:
                break

            for index, row in enumerate(rows):
                if not isinstance(row, (list, tuple)) or len(row) < 6:
                    raise DataValidationError(
                        f"Malformed OHLCV row in page {pages} (expected >=6 fields): {row!r}"
                    )

            raw_rows.extend(rows)
            last_ts = max(_to_utc_ms(row[0]) for row in rows)
            if len(rows) < limit or last_ts >= end_ms:
                break

            next_since = last_ts + _timeframe_ms(timeframe)
            if next_since <= last_ts:
                raise DataValidationError(
                    f"Pagination did not advance for {symbol} {timeframe}: last={last_ts}"
                )
            if pages >= max_pages:
                raise DataFetchError(
                    f"fetch_range exceeded max_pages={max_pages} for {symbol} {timeframe}"
                )
            since = next_since

        merged: dict[int, tuple[float, float, float, float, float]] = {}
        for row in raw_rows:
            ts = _to_utc_ms(row[0])
            values = tuple(float(row[i]) for i in range(1, 6))
            if ts in merged and merged[ts] != values:
                raise DataValidationError(
                    f"Conflicting duplicate rows for {symbol} {timeframe} at {ts}"
                )
            merged[ts] = values  # type: ignore[assignment]

        selected = [
            [ts, *merged[ts]]
            for ts in sorted(merged)
            if start_ms <= ts < end_ms
        ]
        if not selected:
            return _empty_frame(symbol, timeframe)
        return _normalize_rows(selected, timeframe, symbol)

    def fetch_ticker(self, symbol: str) -> dict[str, Any]:
        self._validate_symbol(symbol)
        return self._exchange.fetch_ticker(symbol)

    def fetch_trades(
        self,
        symbol: str,
        since: int | str | datetime | None = None,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        self._validate_symbol(symbol)
        return self._exchange.fetch_trades(symbol, since=since, limit=limit)

    def fetch_markets(self) -> list[dict[str, Any]]:
        return self._exchange.fetch_markets()

    def fetch_order_book(self, symbol: str, limit: int = 100) -> dict[str, Any]:
        self._validate_symbol(symbol)
        if not isinstance(limit, int) or isinstance(limit, bool) or not (1 <= limit <= 5000):
            raise DataValidationError("limit must be an integer in [1, 5000]")
        return self._exchange.fetch_order_book(symbol, limit=limit)

    def fetch_timeserviceparams(self) -> dict[str, Any]:
        return self._exchange.fetch_timeserviceparams()

    def load_markets(self) -> dict[str, Any]:
        return self._exchange.load_markets()

    def _validate_symbol(self, symbol: str) -> None:
        if not isinstance(symbol, str) or not _SYMBOL_RE.match(symbol):
            raise DataValidationError(f"Invalid Binance.US symbol format: {symbol!r}")

    def _validate_timeframe(self, timeframe: str) -> None:
        if not isinstance(timeframe, str) or timeframe not in SUPPORTED_TIMEFRAMES:
            raise DataValidationError(
                f"Unsupported timeframe {timeframe!r}; supported: {SUPPORTED_TIMEFRAMES}"
            )


__all__ = [
    "ALLOWED_METHODS",
    "COLUMNS",
    "SUPPORTED_TIMEFRAMES",
    "DataError",
    "DataFetchError",
    "DataValidationError",
    "PublicMarketDataClient",
]
