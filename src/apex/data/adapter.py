"""Public Binance.US market-data adapter.

Only public CCXT methods are exposed. The wrapper rejects any private,
order, balance, futures, or derivatives method before it can be called.

The adapter adds three layers the raw exchange does not provide:

1. A process-isolated gateway child that owns the CCXT exchange and exposes a strict JSON-RPC allowlist; the parent never receives the exchange object.
2. Retry with exponential backoff for transient network/availability errors.
3. Range pagination, merging, normalization, and OHLCV validation.

No credentials are used. No private endpoint is reachable through the
public client.
"""

from __future__ import annotations

import math
import random
import re
import sys
import time
import weakref
from datetime import datetime, timezone
from typing import Any, Callable, Sequence

import pandas as pd

from ..safety import SafetyViolation
from .gateway import ALLOWED_METHODS as _GATEWAY_ALLOWED_METHODS
from .gateway_client import (
    GatewayConnection,
    GatewayConnectionError,
    GatewayTimeoutError,
    GatewayTransientError,
    _close_connection,
)
from .timeframes import (
    SUPPORTED_TIMEFRAMES,
    DataError,
    DataValidationError,
    _to_utc_ms,
    _timeframe_ms,
)


ALLOWED_METHODS = _GATEWAY_ALLOWED_METHODS - {"hello"}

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

class DataFetchError(DataError):
    """Raised when a transient exchange error is not recovered before the retry limit."""


_SYMBOL_RE = re.compile(r"^[A-Z0-9]{1,20}/[A-Z0-9]{1,20}$")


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
    if isinstance(
        exc,
        (GatewayTransientError, GatewayTimeoutError, GatewayConnectionError),
    ):
        return True
    import ccxt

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


def _validate_hello(result: Any) -> tuple[str, str]:
    if not isinstance(result, dict) or set(result) != {"id", "market_type", "public_only"}:
        raise DataValidationError("gateway hello response has an unexpected schema")
    if result["id"] != "binanceus" or result["market_type"] != "spot":
        raise SafetyViolation("gateway is not public Binance.US spot market data")
    if result["public_only"] is not True:
        raise SafetyViolation("gateway does not advertise a public-only exchange")
    return str(result["id"]), str(result["market_type"])


def _validate_ohlcv_rows(value: Any, label: str) -> list[Sequence[Any]]:
    if not isinstance(value, list):
        raise DataValidationError(f"{label} must be a list of OHLCV rows")
    for index, row in enumerate(value):
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            raise DataValidationError(
                f"{label} contains a malformed OHLCV row at index {index}"
            )
    return value


def _validate_trades(value: Any, label: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise DataValidationError(f"{label} must be a list of trade objects")
    for index, trade in enumerate(value):
        if not isinstance(trade, dict):
            raise DataValidationError(f"{label} contains a non-object trade at index {index}")
    return value


def _validate_order_book(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or "bids" not in value or "asks" not in value:
        raise DataValidationError(f"{label} must contain bids and asks")
    for side in ("bids", "asks"):
        levels = value[side]
        if not isinstance(levels, list):
            raise DataValidationError(f"{label} {side} must be a list")
        for index, level in enumerate(levels):
            if not isinstance(level, (list, tuple)) or len(level) < 2:
                raise DataValidationError(
                    f"{label} {side} contains a malformed level at index {index}"
                )
    return value


def _validate_mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DataValidationError(f"{label} must be a JSON object")
    return value


def _default_gateway_command(enable_rate_limit: bool) -> list[str]:
    flag = "--enable-rate-limit" if enable_rate_limit else "--no-enable-rate-limit"
    return [sys.executable, "-m", "apex.data.gateway", flag]


class PublicMarketDataClient:
    """Process-isolated public Binance.US market-data client.

    The exchange object lives in a child process and is reachable only through
    a strict JSON-RPC allowlist. This class holds a connection, not the
    exchange. All RPC input and responses are schema-validated and bounded;
    transport failures close the connection and fail closed.

    Parameters
    ----------
    gateway_command:
        Optional child command override for tests. Defaults to an in-process
        ``python -m apex.data.gateway`` child with rate limiting enabled.
    enable_rate_limit:
        Passed to the default child's ccxt construction.
    max_attempts, base_delay, max_delay:
        Retry policy for transient transport/remote errors.
    request_timeout, max_response_bytes:
        Per-request timeout and response-line byte cap.
    """

    def __init__(
        self,
        *,
        gateway_command: Sequence[str] | None = None,
        enable_rate_limit: bool = True,
        max_attempts: int = 4,
        base_delay: float = 0.25,
        max_delay: float = 5.0,
        request_timeout: float = 30.0,
        max_response_bytes: int = 32 * 1024 * 1024,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if base_delay < 0:
            raise ValueError("base_delay must be >= 0")
        if max_delay < base_delay:
            raise ValueError("max_delay must be >= base_delay")
        if request_timeout <= 0:
            raise ValueError("request_timeout must be > 0")
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be > 0")
        self._max_attempts = max_attempts
        self._base_delay = base_delay
        self._max_delay = max_delay
        self._request_timeout = request_timeout
        self._max_response_bytes = max_response_bytes
        self._closed = False
        self._connection: GatewayConnection | None = None
        self._finalizers: list[Any] = []
        self._gateway_command = list(gateway_command) if gateway_command is not None else None
        self._enable_rate_limit_value = enable_rate_limit
        connection = self._new_connection(
            self._gateway_command, self._enable_rate_limit_value
        )
        try:
            hello = connection.request("hello")
            exchange_id, market_type = _validate_hello(hello)
        except BaseException:
            connection.close()
            raise
        self._connection = connection
        self._exchange_id = exchange_id
        self._market_type = market_type
        self._finalizers.append(weakref.finalize(self, _close_connection, connection))

    def _new_connection(
        self,
        gateway_command: Sequence[str] | None,
        enable_rate_limit: bool,
    ) -> GatewayConnection:
        command = (
            list(gateway_command)
            if gateway_command is not None
            else _default_gateway_command(enable_rate_limit)
        )
        return GatewayConnection(
            command,
            request_timeout=self._request_timeout,
            max_response_bytes=self._max_response_bytes,
        )

    def _ensure_connection(self) -> GatewayConnection:
        if self._closed:
            raise SafetyViolation("market data client is closed")
        if self._connection is None or self._connection.is_broken:
            old = self._connection
            if old is not None:
                old.close()
            connection = self._new_connection(
                self._gateway_command, self._enable_rate_limit_value
            )
            try:
                hello = connection.request("hello")
                exchange_id, market_type = _validate_hello(hello)
            except BaseException:
                connection.close()
                raise
            self._connection = connection
            self._exchange_id = exchange_id
            self._market_type = market_type
            self._finalizers.append(
                weakref.finalize(self, _close_connection, connection)
            )
        assert self._connection is not None
        return self._connection

    def _request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        return self._ensure_connection().request(method, params)

    def _fetch_page_raw(
        self,
        symbol: str,
        timeframe: str,
        since: int | None,
        limit: int,
    ) -> list[Sequence[Any]]:
        return self._request(
            "fetch_ohlcv",
            {
                "symbol": symbol,
                "timeframe": timeframe,
                "since": since,
                "limit": limit,
            },
        )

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
        try:
            since_ms: int | None = None if since is None else _to_utc_ms(since)
        except (TypeError, ValueError) as exc:
            raise DataValidationError("since must be a UTC timestamp or None") from exc
        if since_ms is not None and since_ms <= 0:
            raise DataValidationError("since must be a positive UTC timestamp or None")

        def operation() -> pd.DataFrame:
            rows = _validate_ohlcv_rows(
                self._fetch_page_raw(symbol, timeframe, since_ms, limit),
                "fetch_ohlcv response",
            )
            return _normalize_rows(rows, timeframe, symbol)

        return _with_retry(
            operation,
            max_attempts=self._max_attempts,
            base_delay=self._base_delay,
            max_delay=self._max_delay,
            description=f"fetch_ohlcv({symbol}, {timeframe})",
        )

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
        """Fetch a half-open bar range [start, end) with pagination and validation."""
        self._validate_symbol(symbol)
        self._validate_timeframe(timeframe)
        if not isinstance(limit, int) or isinstance(limit, bool) or not (1 <= limit <= 1000):
            raise DataValidationError("limit must be an integer in [1, 1000]")
        if not isinstance(max_pages, int) or isinstance(max_pages, bool) or max_pages < 1:
            raise DataValidationError("max_pages must be an integer >= 1")
        try:
            start_ms = _to_utc_ms(start)
            end_ms = _to_utc_ms(end)
        except (TypeError, ValueError) as exc:
            raise DataValidationError("start and end must be UTC timestamps") from exc
        if start_ms <= 0 or end_ms <= 0:
            raise DataValidationError("start and end must be positive UTC timestamps")
        if start_ms >= end_ms:
            raise DataValidationError("start must be strictly before end")

        since = start_ms
        raw_rows: list[Sequence[Any]] = []
        pages = 0

        while True:
            def operation() -> list[Sequence[Any]]:
                rows = _validate_ohlcv_rows(
                    self._fetch_page_raw(symbol, timeframe, since, limit),
                    "fetch_range page",
                )
                return rows

            rows = _with_retry(
                operation,
                max_attempts=self._max_attempts,
                base_delay=self._base_delay,
                max_delay=self._max_delay,
                description=f"fetch_range({symbol}, {timeframe}, since={since})",
            )
            pages += 1
            if not rows:
                break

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
            try:
                ts = _to_utc_ms(row[0])
                values = tuple(float(row[i]) for i in range(1, 6))
            except (TypeError, ValueError, OverflowError) as exc:
                raise DataValidationError(f"Malformed OHLCV row: {row!r}") from exc
            if ts in merged and merged[ts] != values:
                raise DataValidationError(
                    f"Conflicting duplicate rows for {symbol} {timeframe} at {ts}"
                )
            merged[ts] = values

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
        result = _with_retry(
            lambda: self._request("fetch_ticker", {"symbol": symbol}),
            max_attempts=self._max_attempts,
            base_delay=self._base_delay,
            max_delay=self._max_delay,
            description=f"fetch_ticker({symbol})",
        )
        return _validate_mapping(result, "fetch_ticker response")

    def fetch_trades(
        self,
        symbol: str,
        since: int | str | datetime | None = None,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        self._validate_symbol(symbol)
        if not isinstance(limit, int) or isinstance(limit, bool) or not (1 <= limit <= 1000):
            raise DataValidationError("limit must be an integer in [1, 1000]")
        try:
            since_ms: int | None = None if since is None else _to_utc_ms(since)
        except (TypeError, ValueError) as exc:
            raise DataValidationError("since must be a UTC timestamp or None") from exc
        if since_ms is not None and since_ms <= 0:
            raise DataValidationError("since must be a positive UTC timestamp or None")
        result = _with_retry(
            lambda: self._request(
                "fetch_trades",
                {"symbol": symbol, "since": since_ms, "limit": limit},
            ),
            max_attempts=self._max_attempts,
            base_delay=self._base_delay,
            max_delay=self._max_delay,
            description=f"fetch_trades({symbol})",
        )
        return _validate_trades(result, "fetch_trades response")

    def fetch_markets(self) -> dict[str, Any]:
        result = _with_retry(
            lambda: self._request("fetch_markets"),
            max_attempts=self._max_attempts,
            base_delay=self._base_delay,
            max_delay=self._max_delay,
            description="fetch_markets()",
        )
        return _validate_mapping(result, "fetch_markets response")

    def fetch_order_book(self, symbol: str, limit: int = 100) -> dict[str, Any]:
        self._validate_symbol(symbol)
        if not isinstance(limit, int) or isinstance(limit, bool) or not (1 <= limit <= 5000):
            raise DataValidationError("limit must be an integer in [1, 5000]")
        result = _with_retry(
            lambda: self._request(
                "fetch_order_book",
                {"symbol": symbol, "limit": limit},
            ),
            max_attempts=self._max_attempts,
            base_delay=self._base_delay,
            max_delay=self._max_delay,
            description=f"fetch_order_book({symbol})",
        )
        return _validate_order_book(result, "fetch_order_book response")

    def fetch_timeserviceparams(self) -> dict[str, Any]:
        result = _with_retry(
            lambda: self._request("fetch_timeserviceparams"),
            max_attempts=self._max_attempts,
            base_delay=self._base_delay,
            max_delay=self._max_delay,
            description="fetch_timeserviceparams()",
        )
        return _validate_mapping(result, "fetch_timeserviceparams response")

    def load_markets(self) -> dict[str, Any]:
        result = _with_retry(
            lambda: self._request("load_markets"),
            max_attempts=self._max_attempts,
            base_delay=self._base_delay,
            max_delay=self._max_delay,
            description="load_markets()",
        )
        return _validate_mapping(result, "load_markets response")

    @property
    def exchange_id(self) -> str:
        return self._exchange_id

    @property
    def market_type(self) -> str:
        return self._market_type

    def close(self) -> None:
        self._closed = True
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def __enter__(self) -> "PublicMarketDataClient":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:  # noqa: BLE001 - interpreter shutdown best effort
            pass

    def __getattr__(self, name: str) -> Any:
        raise SafetyViolation(
            f"attribute {name!r} is not exposed by the process-isolated public client"
        )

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
