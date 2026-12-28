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
from pathlib import Path
import sys
import threading
import time
import weakref
from datetime import datetime, timezone
from typing import Any, Callable, Sequence

import pandas as pd

from ..safety import SafetyViolation
from .circuit_breaker import (
    CircuitOpenError,
    SpawnRateLimitedError,
    get_breaker,
    register_spawn,
)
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
    first_grid_bar,
    grid_bar_count,
    grid_timestamps,
    is_aligned,
)


ALLOWED_METHODS = _GATEWAY_ALLOWED_METHODS - {"hello"}


def _apex_import_root() -> list[str]:
    """Return the directory containing the imported apex package, if known."""
    import apex

    root = Path(apex.__file__).resolve().parent.parent
    if (root / "apex" / "__init__.py").is_file():
        return [str(root)]
    return []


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


_GAP_MODES = frozenset({"report", "raise", "allow"})
_MAX_GAP_BARS = 2_000_000


def _gap_mode(mode: str) -> str:
    if mode not in _GAP_MODES:
        raise DataValidationError(
            f"on_gap must be one of {sorted(_GAP_MODES)}, got {mode!r}"
        )
    return mode


def _strict_number(
    value: Any,
    label: str,
    *,
    positive: bool = False,
    nonnegative: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DataValidationError(
            f"{label} must be a JSON number, not {type(value).__name__}"
        )
    try:
        result = float(value)
    except (OverflowError, ValueError) as exc:
        raise DataValidationError(f"{label} is not representable as a finite float") from exc
    if not math.isfinite(result):
        raise DataValidationError(f"{label} must be finite")
    if positive and result <= 0:
        raise DataValidationError(f"{label} must be positive")
    if nonnegative and result < 0:
        raise DataValidationError(f"{label} must be non-negative")
    return result


def _strict_timestamp(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DataValidationError(
            f"{label} must be a JSON number, not {type(value).__name__}"
        )
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise DataValidationError(f"{label} must be integer epoch milliseconds")
    try:
        result = int(value)
    except (OverflowError, ValueError) as exc:
        raise DataValidationError(f"{label} is not a valid timestamp") from exc
    if not 0 < result <= 2**63 - 1:
        raise DataValidationError(f"{label} is out of range")
    return result


def _strict_ohlcv_rows(
    rows: Any,
    label: str,
    *,
    timeframe: str | None = None,
    require_sorted: bool = True,
) -> list[tuple[int, float, float, float, float, float]]:
    """Validate OHLCV rows as JSON numbers, aligned, sorted, and OHLC-consistent."""
    if not isinstance(rows, list):
        raise DataValidationError(f"{label} must be a list of OHLCV rows")
    timeframe_ms = _timeframe_ms(timeframe) if timeframe is not None else None
    parsed: list[tuple[int, float, float, float, float, float]] = []
    for index, row in enumerate(rows):
        if not isinstance(row, (list, tuple)) or len(row) != 6:
            raise DataValidationError(
                f"{label} contains a malformed OHLCV row at index {index} "
                f"(expected 6 fields)"
            )
        ts = _strict_timestamp(row[0], f"{label} row {index} timestamp")
        o = _strict_number(row[1], f"{label} row {index} open", positive=True)
        h = _strict_number(row[2], f"{label} row {index} high", positive=True)
        low = _strict_number(row[3], f"{label} row {index} low", positive=True)
        c = _strict_number(row[4], f"{label} row {index} close", positive=True)
        volume = _strict_number(row[5], f"{label} row {index} volume", nonnegative=True)
        if h < low:
            raise DataValidationError(f"{label} row {index} has high < low")
        if o > h or o < low or c > h or c < low:
            raise DataValidationError(f"{label} row {index} violates OHLC consistency")
        if timeframe_ms is not None and not is_aligned(ts, timeframe_ms):
            raise DataValidationError(
                f"{label} row {index} timestamp {ts} is not aligned to {timeframe}"
            )
        parsed.append((ts, o, h, low, c, volume))
    if require_sorted:
        for previous, current in zip(parsed, parsed[1:]):
            if current[0] <= previous[0]:
                raise DataValidationError(
                    f"{label} timestamps must be strictly increasing; "
                    f"duplicate or unsorted row at {current[0]}"
                )
    return parsed


def _internal_gaps(
    rows: Sequence[tuple[int, float, float, float, float, float]],
    timeframe_ms: int,
) -> list[dict[str, int]]:
    gaps: list[dict[str, int]] = []
    for previous, current in zip(rows, rows[1:]):
        delta = current[0] - previous[0]
        if delta == timeframe_ms:
            continue
        if delta < timeframe_ms:
            raise DataValidationError(
                f"OHLCV timestamps are not contiguous: {previous[0]} -> {current[0]}"
            )
        gaps.append(
            {
                "start": previous[0] + timeframe_ms,
                "end": current[0],
                "missing_bars": delta // timeframe_ms - 1,
            }
        )
    return gaps


def _range_gaps(
    rows: Sequence[tuple[int, float, float, float, float, float]],
    start: int,
    end: int,
    timeframe_ms: int,
) -> list[dict[str, int]]:
    expected = grid_bar_count(start, end, timeframe_ms)
    if expected > _MAX_GAP_BARS:
        raise DataFetchError(
            f"range [{start}, {end}) contains {expected} bars; refusing to "
            f"validate more than {_MAX_GAP_BARS}"
        )
    present = {row[0] for row in rows}
    gaps: list[dict[str, int]] = []
    gap_start: int | None = None
    gap_count = 0
    for timestamp in grid_timestamps(start, end, timeframe_ms):
        if timestamp in present:
            if gap_start is not None:
                gaps.append(
                    {
                        "start": gap_start,
                        "end": timestamp,
                        "missing_bars": gap_count,
                    }
                )
                gap_start = None
                gap_count = 0
        else:
            if gap_start is None:
                gap_start = timestamp
            gap_count += 1
    if gap_start is not None:
        gaps.append(
            {
                "start": gap_start,
                "end": gap_start + gap_count * timeframe_ms,
                "missing_bars": gap_count,
            }
        )
    return gaps


def _rows_to_frame(
    rows: Sequence[Sequence[Any]],
    symbol: str,
    timeframe: str,
    *,
    start: int | None = None,
    end: int | None = None,
    on_gap: str = "report",
    page: bool = False,
) -> pd.DataFrame:
    mode = _gap_mode(on_gap)
    timeframe_ms = _timeframe_ms(timeframe)
    if not isinstance(rows, (list, tuple)):
        raise DataValidationError("OHLCV response must be a list of rows")
    parsed = _strict_ohlcv_rows(
        [list(row) for row in rows],
        "OHLCV response",
        timeframe=timeframe,
        require_sorted=True,
    )
    gaps: list[dict[str, int]] = []
    complete: bool | None = None
    if start is not None and end is not None:
        gaps = _range_gaps(parsed, start, end, timeframe_ms)
        complete = not gaps
        if mode == "raise" and gaps:
            details = "; ".join(
                f"[{gap['start']}, {gap['end']}) ({gap['missing_bars']} bars)"
                for gap in gaps[:5]
            )
            suffix = "" if len(gaps) <= 5 else f"; and {len(gaps) - 5} more"
            raise DataValidationError(
                f"OHLCV data is incomplete for {symbol} {timeframe} in "
                f"[{start}, {end}): {details}{suffix}"
            )
    else:
        gaps = _internal_gaps(parsed, timeframe_ms)
        if mode == "raise" and gaps:
            details = "; ".join(
                f"[{gap['start']}, {gap['end']}) ({gap['missing_bars']} bars)"
                for gap in gaps[:5]
            )
            suffix = "" if len(gaps) <= 5 else f"; and {len(gaps) - 5} more"
            raise DataValidationError(
                f"OHLCV page for {symbol} {timeframe} is incomplete: "
                f"{details}{suffix}"
            )

    if not parsed:
        frame = _empty_frame(symbol, timeframe)
    else:
        frame = pd.DataFrame(
            parsed, columns=["timestamp", "open", "high", "low", "close", "volume"]
        )
        frame["symbol"] = symbol
        frame["timeframe"] = timeframe
        frame["source"] = "binanceus.public"
        frame["fetched_at"] = datetime.now(timezone.utc).isoformat()
        frame = frame[COLUMNS]
    frame.attrs["gaps"] = gaps
    frame.attrs["complete"] = complete
    frame.attrs["page"] = page
    if start is not None and end is not None:
        frame.attrs["range"] = (start, end)
    return frame


def _normalize_rows(
    rows: Sequence[Sequence[Any]],
    timeframe: str,
    symbol: str,
    *,
    fetched_at: datetime | None = None,
) -> pd.DataFrame:
    """Backward-compatible strict normalizer for a single OHLCV page."""
    del fetched_at  # kept only for the old private signature
    parsed = _strict_ohlcv_rows(
        [list(row) for row in rows],
        "OHLCV response",
        timeframe=timeframe,
        require_sorted=True,
    )
    return _rows_to_frame(parsed, symbol, timeframe, on_gap="report", page=True)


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
    last_ts: int | None = None
    for index, trade in enumerate(value):
        if not isinstance(trade, dict):
            raise DataValidationError(f"{label} contains a non-object trade at index {index}")
        for field in ("timestamp", "price", "amount"):
            if field not in trade:
                raise DataValidationError(
                    f"{label} trade at index {index} is missing required field {field!r}"
                )
        ts = _strict_timestamp(
            trade["timestamp"], f"{label} trade {index} timestamp"
        )
        _strict_number(trade["price"], f"{label} trade {index} price", positive=True)
        _strict_number(trade["amount"], f"{label} trade {index} amount", positive=True)
        if "id" in trade and trade["id"] is not None:
            trade_id = trade["id"]
            if isinstance(trade_id, bool) or not isinstance(trade_id, (str, int)):
                raise DataValidationError(
                    f"{label} trade {index} id must be a string or integer"
                )
        if "cost" in trade and trade["cost"] is not None:
            _strict_number(trade["cost"], f"{label} trade {index} cost", nonnegative=True)
        if "symbol" in trade and trade["symbol"] is not None:
            if not isinstance(trade["symbol"], str):
                raise DataValidationError(
                    f"{label} trade {index} symbol must be a string"
                )
        if "side" in trade and trade["side"] is not None:
            if trade["side"] not in ("buy", "sell"):
                raise DataValidationError(
                    f"{label} trade {index} side must be 'buy' or 'sell'"
                )
        if last_ts is not None and ts < last_ts:
            raise DataValidationError(
                f"{label} trades must be sorted by timestamp; "
                f"trade {index} is {ts}, previous was {last_ts}"
            )
        last_ts = ts
    return value


def _validate_order_book(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or "bids" not in value or "asks" not in value:
        raise DataValidationError(f"{label} must contain bids and asks")
    for side in ("bids", "asks"):
        levels = value[side]
        if not isinstance(levels, list):
            raise DataValidationError(f"{label} {side} must be a list")
        last_price: float | None = None
        for index, level in enumerate(levels):
            if not isinstance(level, (list, tuple)) or len(level) < 2:
                raise DataValidationError(
                    f"{label} {side} contains a malformed level at index {index}"
                )
            price = _strict_number(
                level[0], f"{label} {side} level {index} price", positive=True
            )
            _strict_number(
                level[1], f"{label} {side} level {index} amount", positive=True
            )
            if last_price is not None:
                if side == "bids" and not price < last_price:
                    raise DataValidationError(
                        f"{label} bids must be sorted descending by price; "
                        f"level {index} price {price} is not below {last_price}"
                    )
                if side == "asks" and not price > last_price:
                    raise DataValidationError(
                        f"{label} asks must be sorted ascending by price; "
                        f"level {index} price {price} is not above {last_price}"
                    )
            last_price = price
    if "timestamp" in value and value["timestamp"] is not None:
        _strict_timestamp(value["timestamp"], f"{label} timestamp")
    if "symbol" in value and value["symbol"] is not None:
        if not isinstance(value["symbol"], str):
            raise DataValidationError(f"{label} symbol must be a string")
    return value


def _validate_mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DataValidationError(f"{label} must be a JSON object")
    return value


def _default_gateway_command(enable_rate_limit: bool) -> list[str]:
    flag = "--enable-rate-limit" if enable_rate_limit else "--no-enable-rate-limit"
    # -P keeps the child's cwd/script directory off sys.path for -m commands,
    # preventing a hostile cwd from shadowing the trusted apex package.
    return [sys.executable, "-P", "-m", "apex.data.gateway", flag]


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
    trusted_pythonpath:
        Optional explicit trusted PYTHONPATH entries for custom/extension
        child commands. Defaults to the directory containing the imported
        apex package. Inherited PYTHONPATH is never copied.
    exchange:
        Deprecated compatibility sink; must be None. Supplying an exchange
        would reintroduce the in-process object this design isolates and is
        rejected with SafetyViolation.
    options:
        Deprecated compatibility sink; must be None. ccxt options are not
        forwarded to the isolated gateway child; use a trusted
        ``gateway_command``/extension instead.

    Migration
    ---------
    The former in-process ``exchange`` and ``options`` constructor parameters
    are intentionally unsupported. Keyword or positional calls that supply
    either fail closed with ``SafetyViolation``: an in-process exchange would
    reintroduce the object this design isolates, and ccxt options cannot be
    forwarded to the gateway child without a trusted gateway-options API.
    Use ``gateway_command=...`` for a trusted test/extension child. Positional
    callers of the old ``exchange`` argument must migrate to the keyword
    ``gateway_command`` parameter.
    """

    def __init__(
        self,
        exchange: Any | None = None,
        *,
        gateway_command: Sequence[str] | None = None,
        enable_rate_limit: bool = True,
        max_attempts: int = 4,
        base_delay: float = 0.25,
        max_delay: float = 5.0,
        request_timeout: float = 30.0,
        max_response_bytes: int = 64 * 1024 * 1024,
        max_request_bytes: int = 64 * 1024,
        circuit_failure_threshold: int = 5,
        circuit_cooldown: float = 1.0,
        circuit_max_cooldown: float = 30.0,
        spawn_rate_limit: int = 20,
        spawn_rate_window: float = 60.0,
        trusted_pythonpath: Sequence[str] | None = None,
        options: dict[str, Any] | None = None,
    ) -> None:
        if exchange is not None:
            raise SafetyViolation(
                "PublicMarketDataClient no longer accepts an in-process exchange. "
                "Use gateway_command=... for a trusted child; supplying exchange "
                "would reintroduce the object this design isolates."
            )
        if options is not None:
            raise SafetyViolation(
                "PublicMarketDataClient no longer forwards ccxt options to the "
                "gateway. Use a trusted gateway_command/extension; options are "
                "not forwarded to the isolated child."
            )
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
        if max_request_bytes < 1:
            raise ValueError("max_request_bytes must be > 0")
        if circuit_failure_threshold < 1:
            raise ValueError("circuit_failure_threshold must be >= 1")
        if circuit_cooldown <= 0:
            raise ValueError("circuit_cooldown must be > 0")
        if circuit_max_cooldown < circuit_cooldown:
            raise ValueError("circuit_max_cooldown must be >= circuit_cooldown")
        if spawn_rate_limit < 1:
            raise ValueError("spawn_rate_limit must be >= 1")
        if spawn_rate_window <= 0:
            raise ValueError("spawn_rate_window must be > 0")
        self._max_attempts = max_attempts
        self._base_delay = base_delay
        self._max_delay = max_delay
        self._request_timeout = request_timeout
        self._max_response_bytes = max_response_bytes
        self._max_request_bytes = max_request_bytes
        self._circuit_failure_threshold = circuit_failure_threshold
        self._circuit_cooldown = circuit_cooldown
        self._circuit_max_cooldown = circuit_max_cooldown
        self._spawn_rate_limit = spawn_rate_limit
        self._spawn_rate_window = spawn_rate_window
        self._trusted_pythonpath = (
            trusted_pythonpath if trusted_pythonpath is not None else _apex_import_root()
        )
        self._closed = False
        self._state = "new"
        self._connection: GatewayConnection | None = None
        self._finalizer = None
        self._breaker = None
        self._spawn_key: str | None = None
        self._lifecycle_lock = threading.RLock()
        self._gateway_command = list(gateway_command) if gateway_command is not None else None
        self._enable_rate_limit_value = enable_rate_limit
        try:
            self._ensure_connection()
        except BaseException:
            self.close()
            raise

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
            max_request_bytes=self._max_request_bytes,
            trusted_pythonpath=self._trusted_pythonpath,
        )

    def _ensure_connection(self) -> GatewayConnection:
        with self._lifecycle_lock:
            if self._closed:
                raise SafetyViolation("market data client is closed")
            if self._connection is not None and not self._connection.is_broken:
                self._state = "ready"
                return self._connection

            if self._breaker is None:
                command = (
                    list(self._gateway_command)
                    if self._gateway_command is not None
                    else _default_gateway_command(self._enable_rate_limit_value)
                )
                self._spawn_key = " ".join(command)
                self._breaker = get_breaker(
                    f"{self._spawn_key}|circuit={self._circuit_failure_threshold}:"
                    f"{self._circuit_cooldown}:{self._circuit_max_cooldown}",
                    failure_threshold=self._circuit_failure_threshold,
                    cooldown=self._circuit_cooldown,
                    max_cooldown=self._circuit_max_cooldown,
                )

            old = self._connection
            respawned = old is not None
            breaker_was_open = self._breaker.is_open
            if old is not None:
                # A crash of the current child is a circuit failure. When the
                # breaker is already open (recovery probe), the old child is
                # expected to be gone and must not extend the cooldown.
                if not breaker_was_open:
                    self._breaker.record_failure()
                old.close()
                self._connection = None
                if self._finalizer is not None:
                    self._finalizer.detach()
                    self._finalizer = None

            if not self._breaker.allow():
                self._state = "broken"
                raise CircuitOpenError(
                    "gateway circuit is open; "
                    f"retry in {self._breaker.retry_after:.3f}s",
                    self._breaker.retry_after,
                )
            try:
                register_spawn(
                    self._spawn_key,
                    limit=self._spawn_rate_limit,
                    window=self._spawn_rate_window,
                )
            except SpawnRateLimitedError as exc:
                self._state = "broken"
                raise SpawnRateLimitedError(str(exc), exc.retry_after) from exc

            connection = self._new_connection(
                self._gateway_command, self._enable_rate_limit_value
            )
            try:
                hello = connection.request("hello")
                exchange_id, market_type = _validate_hello(hello)
            except BaseException:
                connection.close()
                self._breaker.record_failure()
                self._state = "broken"
                raise
            self._connection = connection
            self._exchange_id = exchange_id
            self._market_type = market_type
            if self._finalizer is not None:
                self._finalizer.detach()
                self._finalizer = None
            # A respawn after a closed-breaker crash must not clear the crash
            # counter: otherwise a child that exits after every request would
            # look like a steady stream of successes and never open the
            # circuit. Initial connects and successful recovery probes reset.
            if not respawned or breaker_was_open:
                self._breaker.record_success()
            self._state = "ready"
            return connection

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
        on_gap: str = "report",
    ) -> pd.DataFrame:
        """Fetch one page of OHLCV data with validation and transient retries.

        ``on_gap`` controls whether internal gaps in the returned page are
        reported (default), raised, or allowed.
        """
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

        on_gap = _gap_mode(on_gap)

        def operation() -> pd.DataFrame:
            rows = self._fetch_page_raw(symbol, timeframe, since_ms, limit)
            return _rows_to_frame(
                rows, symbol, timeframe, on_gap=on_gap, page=True
            )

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
        on_gap: str = "raise",
    ) -> pd.DataFrame:
        """Fetch a half-open bar range [start, end) with pagination and validation.

        Pagination continues past short pages until the range end is reached or
        the exchange confirms no further bars. ``on_gap`` controls whether
        missing grid bars are raised (default), reported on the DataFrame attrs,
        or allowed.
        """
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

        on_gap = _gap_mode(on_gap)
        since = start_ms
        collected: list[tuple[int, float, float, float, float, float]] = []
        pages = 0
        empty_attempts = 0
        last_ts: int | None = None

        while True:
            def operation(since: int | None = since) -> list[tuple[int, float, float, float, float, float]]:
                rows = self._fetch_page_raw(symbol, timeframe, since, limit)
                return _strict_ohlcv_rows(
                    rows, "fetch_range page", timeframe=timeframe
                )

            rows = _with_retry(
                operation,
                max_attempts=self._max_attempts,
                base_delay=self._base_delay,
                max_delay=self._max_delay,
                description=f"fetch_range({symbol}, {timeframe}, since={since})",
            )
            pages += 1
            if not rows:
                expected_next = (
                    last_ts + _timeframe_ms(timeframe)
                    if last_ts is not None
                    else start_ms
                )
                if expected_next >= end_ms:
                    break
                if on_gap == "raise":
                    empty_attempts += 1
                    if empty_attempts >= 3:
                        raise DataValidationError(
                            f"fetch_range stalled for {symbol} {timeframe} at "
                            f"{last_ts}: exchange returned no bars before {end_ms}"
                        )
                    time.sleep(0.5 * empty_attempts)
                    continue
                if not collected:
                    raise DataValidationError(
                        f"fetch_range returned no bars for {symbol} {timeframe} "
                        f"before {end_ms}"
                    )
                # Report mode: stop pagination and let the final validation
                # mark the range incomplete with an explicit gap.  Raising
                # here would discard the bars already fetched and conflate a
                # known gap with an exchange outage.
                break
            empty_attempts = 0

            if last_ts is not None:
                expected_next = last_ts + _timeframe_ms(timeframe)
                if rows[0][0] <= last_ts:
                    raise DataValidationError(
                        f"fetch_range pagination returned overlapping/duplicate rows "
                        f"at {rows[0][0]} (last page ended at {last_ts})"
                    )
                if rows[0][0] != expected_next:
                    raise DataValidationError(
                        f"fetch_range gap for {symbol} {timeframe}: expected "
                        f"{expected_next}, got {rows[0][0]}"
                    )
            collected.extend(rows)
            last_ts = rows[-1][0]
            if last_ts >= end_ms:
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

        selected = [
            row for row in collected if start_ms <= row[0] < end_ms
        ]
        return _rows_to_frame(
            selected,
            symbol,
            timeframe,
            start=start_ms,
            end=end_ms,
            on_gap=on_gap,
            page=False,
        )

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

    @property
    def is_closed(self) -> bool:
        return self._closed

    @property
    def state(self) -> str:
        return self._state

    def close(self) -> None:
        with self._lifecycle_lock:
            if self._closed:
                return
            self._closed = True
            self._state = "closed"
            connection = self._connection
            self._connection = None
            if self._finalizer is not None:
                self._finalizer.detach()
                self._finalizer = None
            if connection is not None:
                connection.close()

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
