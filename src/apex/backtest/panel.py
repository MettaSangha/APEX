"""Deterministic synthetic data and panel construction for APEX backtests."""

from __future__ import annotations

import hashlib
import math
import numbers
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Sequence

import numpy as np
import pandas as pd

from ..data.timeframes import _timeframe_ms
from .errors import BacktestDataError

CANONICAL_BAR_COLUMNS = [
    "symbol",
    "timeframe",
    "timestamp",
    "open",
    "high",
    "low",
    "close",
    "volume",
]
REQUIRED_BAR_COLUMNS = {"timestamp", "open", "high", "low", "close", "volume"}


def _as_utc_ms(value: str | datetime | int | float) -> int:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return int(value.timestamp() * 1000)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp() * 1000)
    raise BacktestDataError(f"unsupported timestamp: {value!r}")


def normalize_bars(frame: pd.DataFrame) -> pd.DataFrame:
    """Validate and normalize a long OHLCV frame.

    The function deliberately fails closed on duplicate symbol/timestamp keys,
    non-positive prices, incomplete candles, and missing values.  Silent
    dropping of bad rows would hide exactly the data defects the research
    process is meant to detect.
    """
    if not isinstance(frame, pd.DataFrame):
        raise BacktestDataError("bars must be a pandas DataFrame")
    missing = REQUIRED_BAR_COLUMNS.difference(frame.columns)
    if missing:
        raise BacktestDataError(f"bar frame is missing columns: {sorted(missing)}")
    if frame.empty:
        raise BacktestDataError("bar frame is empty")

    out = frame.copy()
    out["timestamp"] = _coerce_timestamp(out["timestamp"])
    for column in ("open", "high", "low", "close", "volume"):
        out[column] = pd.to_numeric(out[column], errors="coerce")
        if out[column].isna().any():
            raise BacktestDataError(f"bar column {column!r} contains missing/non-numeric values")
        out[column] = out[column].astype(float)

    out["symbol"] = out["symbol"].astype(str).str.strip()
    if (out["symbol"] == "").any():
        raise BacktestDataError("bar symbol values must be non-empty strings")
    if "timeframe" in out.columns:
        out["timeframe"] = out["timeframe"].astype(str).str.strip()
        if (out["timeframe"] == "").any():
            raise BacktestDataError("bar timeframe values must be non-empty strings")
    else:
        out["timeframe"] = ""

    if out.duplicated(["symbol", "timestamp"]).any():
        duplicates = out.loc[
            out.duplicated(["symbol", "timestamp"], keep=False),
            ["symbol", "timestamp"],
        ].drop_duplicates()
        raise BacktestDataError(
            "duplicate symbol/timestamp bars: "
            + duplicates.head(10).to_dict(orient="records").__repr__()
        )

    for column in ("open", "high", "low", "close", "volume"):
        if not np.isfinite(out[column].to_numpy(dtype=float)).all():
            raise BacktestDataError(f"bar column {column!r} contains non-finite values")
    if (out[["open", "high", "low", "close"]] <= 0).any().any():
        raise BacktestDataError("OHLC prices must be strictly positive")
    if (out["volume"] < 0).any():
        raise BacktestDataError("volume must be non-negative")
    if (out["high"] < out[["open", "close", "low"]].max(axis=1) - 1e-12).any():
        raise BacktestDataError("high is below max(open, close, low)")
    if (out["low"] > out[["open", "close", "high"]].min(axis=1) + 1e-12).any():
        raise BacktestDataError("low is above min(open, close, high)")
    if (out["high"] < out["low"] - 1e-12).any():
        raise BacktestDataError("high is below low")

    out = out.sort_values(["symbol", "timestamp"], kind="mergesort").reset_index(drop=True)
    return out


def _coerce_timestamp(series: pd.Series) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(series):
        if getattr(series.dt, "tz", None) is None:
            series = series.dt.tz_localize("UTC")
        else:
            series = series.dt.tz_convert("UTC")
        return (series.astype("int64") // 1_000_000).astype("int64")
    if pd.api.types.is_numeric_dtype(series):
        values = pd.to_numeric(series, errors="raise")
        if not np.isfinite(values.to_numpy(dtype=float)).all():
            raise BacktestDataError("timestamps must be finite")
        if np.any(values < 0):
            raise BacktestDataError("timestamps must be non-negative epoch milliseconds")
        # Accept integral epoch milliseconds; reject sub-millisecond fractions.
        rounded = np.rint(values.to_numpy(dtype=float))
        if not np.allclose(values.to_numpy(dtype=float), rounded, rtol=0, atol=1e-6):
            raise BacktestDataError("timestamps must be integer epoch milliseconds")
        return rounded.astype("int64")
    if pd.api.types.is_string_dtype(series) or pd.api.types.is_object_dtype(series):
        parsed = pd.to_datetime(series, utc=True, errors="raise")
        return (parsed.view("int64") // 1_000_000).astype("int64")
    raise BacktestDataError("timestamp column must be numeric, datetime, or ISO-8601 strings")


@dataclass(frozen=True)
class DataQuality:
    bars: int
    symbols: tuple[str, ...]
    timeframe: str | None
    start: int
    end: int
    duplicate_keys: int
    gap_bars: int
    incomplete_candles: int
    nonpositive_prices: int
    zero_volume_bars: int
    errors: tuple[str, ...] = ()

    @property
    def passed(self) -> bool:
        """True only when every check that can be evaluated passed."""
        return bool(
            self.bars > 0
            and not self.errors
            and self.duplicate_keys == 0
            and self.gap_bars == 0
            and self.nonpositive_prices == 0
            and self.incomplete_candles == 0
        )

    def as_dict(self) -> dict[str, object]:
        symbol_count = len(self.symbols)
        bars_per_symbol = self.bars // symbol_count if symbol_count else 0
        return {
            "bars": self.bars,
            "symbol_count": symbol_count,
            "symbols": list(self.symbols),
            "bars_per_symbol": bars_per_symbol,
            "total_rows": self.bars,
            "timeframe": self.timeframe,
            "start_ms": self.start,
            "end_ms": self.end,
            "duplicate_keys": self.duplicate_keys,
            "gap_bars": self.gap_bars,
            "incomplete_candles": self.incomplete_candles,
            "nonpositive_prices": self.nonpositive_prices,
            "zero_volume_bars": self.zero_volume_bars,
            "errors": list(self.errors),
            "passed": self.passed,
        }


def assess_quality(
    bars: pd.DataFrame,
    expected_timeframe: str | None = None,
    expected_rows: int | None = None,
    expected_start: int | None = None,
    expected_end: int | None = None,
    expected_symbols: Sequence[str] | None = None,
) -> DataQuality:
    """Return a data-quality report without dropping or altering rows.

    The report is auditable: counts are derived from the input, not asserted.
    Invalid rows are reported through ``errors`` and fail ``passed``; callers
    that need a panel should still use :func:`build_panel`, which refuses to
    silently discard overlapping coverage.

    ``expected_rows`` is an optional caller contract: the total number of rows
    expected for the requested window (an integral value, including NumPy
    integers). When supplied, a partial/trailing or extra frame fails closed
    instead of being reported as a complete window.

    Window identity is separate from row counts: ``expected_start`` and
    ``expected_end`` require the frame's first and last timestamps to match the
    caller's requested window exactly, and ``expected_symbols`` requires the
    same symbol set. Equal counts over a different window are therefore not
    reported as equivalent.
    """
    if not isinstance(bars, pd.DataFrame):
        return DataQuality(0, (), None, 0, 0, 0, 0, 0, 0, 0, ("bars must be a pandas DataFrame",))
    if expected_rows is not None:
        if (
            isinstance(expected_rows, bool)
            or not isinstance(expected_rows, numbers.Integral)
            or expected_rows < 0
        ):
            return DataQuality(
                0,
                (),
                None,
                0,
                0,
                0,
                0,
                0,
                0,
                0,
                ("expected_rows must be a non-negative integer",),
            )
    for label, value in (("expected_start", expected_start), ("expected_end", expected_end)):
        if value is not None and (
            isinstance(value, bool)
            or not isinstance(value, numbers.Integral)
            or value < 0
        ):
            return DataQuality(
                0,
                (),
                None,
                0,
                0,
                0,
                0,
                0,
                0,
                0,
                (f"{label} must be a non-negative integer",),
            )
    if expected_symbols is not None:
        if isinstance(expected_symbols, str) or not isinstance(expected_symbols, Sequence):
            return DataQuality(
                0,
                (),
                None,
                0,
                0,
                0,
                0,
                0,
                0,
                0,
                ("expected_symbols must be a sequence of non-empty strings",),
            )
        expected_symbols = tuple(str(symbol).strip() for symbol in expected_symbols)
        if any(symbol == "" for symbol in expected_symbols):
            return DataQuality(
                0,
                (),
                None,
                0,
                0,
                0,
                0,
                0,
                0,
                0,
                ("expected_symbols must be non-empty strings",),
            )
        expected_symbols = tuple(sorted(set(expected_symbols)))
    raw = bars.copy()
    errors: list[str] = []
    if expected_rows is not None and len(raw) != expected_rows:
        errors.append(f"bar frame has {len(raw)} rows; expected {expected_rows}")
    duplicate_keys = 0
    nonpositive_prices = 0
    incomplete_candles = 0
    zero_volume_bars = 0
    symbols: tuple[str, ...] = ()
    timeframe: str | None = None
    start = 0
    end = 0

    if raw.empty:
        errors.append("bar frame is empty")
    required = {"symbol", "timestamp", "open", "high", "low", "close", "volume"}
    missing = required.difference(raw.columns)
    if missing:
        errors.append(f"bar frame is missing columns: {sorted(missing)}")

    if "symbol" in raw.columns:
        symbols = tuple(sorted(raw["symbol"].dropna().astype(str).str.strip().unique()))
        if (raw["symbol"].isna()).any():
            errors.append("bar symbol column contains missing values")
        if (raw["symbol"].astype(str).str.strip() == "").any():
            errors.append("bar symbol values must be non-empty strings")

    if "timestamp" in raw.columns:
        try:
            coerced = _coerce_timestamp(raw["timestamp"])
            timestamps = (
                coerced
                if isinstance(coerced, pd.Series)
                else pd.Series(coerced, index=raw.index, dtype="int64")
            )
            start = int(timestamps.min())
            end = int(timestamps.max())
        except (BacktestDataError, TypeError, ValueError) as exc:
            errors.append(f"timestamp column is invalid: {exc}")
            timestamps = None
        else:
            # Duplicate keys are per symbol: the same timestamp is normal and
            # required in multi-symbol OHLCV data.  Counting timestamps alone
            # would reject every valid multi-symbol panel.
            key_columns = ["symbol", "timestamp"] if "symbol" in raw.columns else ["timestamp"]
            duplicate_keys = int(raw.duplicated(subset=key_columns, keep="first").sum())
    else:
        timestamps = None

    numeric: dict[str, pd.Series] = {}
    for column in ("open", "high", "low", "close", "volume"):
        if column not in raw.columns:
            continue
        try:
            values = pd.to_numeric(raw[column], errors="coerce")
        except (TypeError, ValueError) as exc:
            errors.append(f"bar column {column!r} is not numeric: {exc}")
            continue
        numeric[column] = values
        if values.isna().any():
            errors.append(f"bar column {column!r} contains missing/non-numeric values")
        if not np.isfinite(values.to_numpy(dtype=float)).all():
            errors.append(f"bar column {column!r} contains non-finite values")

    if {"open", "high", "low", "close"}.issubset(numeric):
        ohlc = pd.DataFrame(numeric)[["open", "high", "low", "close"]]
        nonpositive_prices = int((ohlc <= 0).to_numpy().sum())
        incomplete_candles = int(
            (
                (ohlc["high"] < ohlc["low"] - 1e-12)
                | (ohlc["high"] < ohlc[["open", "close", "low"]].max(axis=1) - 1e-12)
                | (ohlc["low"] > ohlc[["open", "close", "high"]].min(axis=1) + 1e-12)
            ).sum()
        )
    if "volume" in numeric:
        zero_volume_bars = int((numeric["volume"] == 0).sum())

    if "timeframe" in raw.columns:
        frames = raw["timeframe"].dropna().astype(str).str.strip()
        unique_frames = sorted({value for value in frames if value})
        if len(unique_frames) > 1:
            errors.append(f"bar frame contains multiple timeframes: {unique_frames[:10]}")
        elif unique_frames:
            timeframe = unique_frames[0]
    if expected_timeframe and timeframe and timeframe != expected_timeframe:
        errors.append(f"bar timeframe {timeframe!r} != expected {expected_timeframe!r}")
    if expected_start is not None and start != expected_start:
        errors.append(f"bar window starts at {start}; expected {expected_start}")
    if expected_end is not None and end != expected_end:
        errors.append(f"bar window ends at {end}; expected {expected_end}")
    if expected_symbols is not None and (
        set(symbols) != set(expected_symbols) or len(symbols) != len(expected_symbols)
    ):
        errors.append(
            f"bar symbols {list(symbols)} do not match expected {list(expected_symbols)}"
        )

    gap_bars = 0
    if not errors and timestamps is not None:
        # Rebuild with the same validation used by panel construction, so the
        # gap count is computed on rows that will actually be used.
        try:
            normalized = normalize_bars(raw)
        except BacktestDataError as exc:
            errors.append(str(exc))
        else:
            for _, group in normalized.groupby("symbol", sort=False):
                values = group["timestamp"].to_numpy(dtype="int64")
                if values.size < 2:
                    continue
                step = _infer_step(values, timeframe)
                if step is None:
                    continue
                diffs = np.diff(values)
                gap_bars += int(np.sum(np.maximum(0, diffs // step - 1)))
            if "timeframe" in normalized.columns:
                unique_frames = sorted(
                    {str(value) for value in normalized["timeframe"].dropna().unique() if str(value)}
                )
                if len(unique_frames) == 1:
                    timeframe = unique_frames[0]
                elif unique_frames:
                    errors.append("bar frame contains multiple timeframes after normalization")

    return DataQuality(
        bars=int(len(raw)),
        symbols=symbols,
        timeframe=timeframe,
        start=start,
        end=end,
        duplicate_keys=duplicate_keys,
        gap_bars=gap_bars,
        incomplete_candles=incomplete_candles,
        nonpositive_prices=nonpositive_prices,
        zero_volume_bars=zero_volume_bars,
        errors=tuple(errors),
    )


def _infer_step(timestamps: np.ndarray, timeframe: str | None) -> int | None:
    if timeframe:
        try:
            return _timeframe_ms(timeframe)
        except Exception:
            return None
    diffs = np.diff(timestamps)
    diffs = diffs[diffs > 0]
    if diffs.size == 0:
        return None
    return int(np.median(diffs))


def build_panel(
    bars: pd.DataFrame,
    symbols: Sequence[str] | None = None,
    *,
    align: str = "intersection",
) -> "Panel":
    """Build a wide, timestamp-aligned panel from a long OHLCV frame.

    Multi-symbol data is aligned on the intersection of timestamps by default.
    Forward-filling missing bars is intentionally not done: a stale price is
    not a market observation, and filling would create look-ahead-like behavior
    and hide missing data.
    """
    normalized = normalize_bars(bars)
    if "timeframe" not in normalized.columns:
        raise BacktestDataError("panel construction requires a timeframe column")
    if normalized["timeframe"].nunique() != 1:
        raise BacktestDataError("panel construction requires a single timeframe")
    timeframe = str(normalized["timeframe"].iloc[0])

    available = sorted(normalized["symbol"].unique())
    selected = list(symbols) if symbols is not None else available
    if not selected:
        raise BacktestDataError("at least one symbol is required")
    missing = sorted(set(selected) - set(available))
    if missing:
        raise BacktestDataError(f"symbols not present in bars: {missing}")

    if align == "intersection":
        common = set(normalized.loc[normalized["symbol"] == selected[0], "timestamp"])
        for symbol in selected[1:]:
            common &= set(
                normalized.loc[normalized["symbol"] == symbol, "timestamp"].tolist()
            )
        timestamps = np.array(sorted(common), dtype="int64")
    elif align == "union":
        timestamps = np.array(
            sorted(normalized["timestamp"].unique()), dtype="int64"
        )
    else:
        raise BacktestDataError("align must be 'intersection' or 'union'")

    if len(timestamps) == 0:
        raise BacktestDataError("no common timestamps for the selected symbols")

    # Never let a wider source frame become a narrower panel: the caller would
    # silently lose bars and the provenance would no longer describe the input.
    source_rows = {
        symbol: int((normalized["symbol"] == symbol).sum()) for symbol in selected
    }
    mismatched = {
        symbol: (count, len(timestamps))
        for symbol, count in source_rows.items()
        if count != len(timestamps)
    }
    if mismatched:
        detail = ", ".join(f"{symbol}={count}/{aligned}" for symbol, (count, aligned) in sorted(mismatched.items()))
        raise BacktestDataError(
            f"symbol source bar counts differ from aligned panel length: {detail}; "
            "refusing to silently drop bars (use a common-data subset explicitly)"
        )

    frames: dict[str, pd.DataFrame] = {}
    dropped: dict[str, int] = {symbol: 0 for symbol in selected}
    for symbol in selected:
        group = normalized[normalized["symbol"] == symbol].set_index("timestamp")
        if align == "intersection":
            group = group.reindex(timestamps)
            if group[["open", "high", "low", "close"]].isna().any().any():
                raise BacktestDataError(f"internal alignment failure for {symbol}")
        else:
            # Union alignment requires explicit availability; do not fill.
            if group.index.has_duplicates:
                raise BacktestDataError(f"duplicate timestamps for {symbol}")
            group = group.reindex(timestamps)
            missing_rows = group[["open", "high", "low", "close"]].isna().any(axis=1)
            dropped[symbol] = int(missing_rows.sum())
            if missing_rows.any():
                # Keep the union but let the runner skip bars that are not
                # observable for every asset.  A forward-filled price would
                # be a data-integrity violation.
                raise BacktestDataError(
                    f"union alignment leaves gaps for {symbol}; use intersection"
                )
        frames[symbol] = group

    open_df = pd.DataFrame({symbol: frames[symbol]["open"] for symbol in selected})
    high_df = pd.DataFrame({symbol: frames[symbol]["high"] for symbol in selected})
    low_df = pd.DataFrame({symbol: frames[symbol]["low"] for symbol in selected})
    close_df = pd.DataFrame({symbol: frames[symbol]["close"] for symbol in selected})
    volume_df = pd.DataFrame({symbol: frames[symbol]["volume"] for symbol in selected})
    for frame in (open_df, high_df, low_df, close_df, volume_df):
        frame.index = pd.Index(timestamps, name="timestamp")
        frame.columns = pd.Index(selected, name="symbol")
        frame.index = pd.Index(pd.Index(timestamps), name="timestamp")

    sources = set(normalized["source"].dropna().astype(str)) if "source" in normalized else set()
    source = sources.pop() if len(sources) == 1 else "mixed"
    provenance = {
        "source": source,
        "symbols": list(selected),
        "rows": int(len(normalized)),
        "rows_by_symbol": {symbol: int(count) for symbol, count in source_rows.items()},
        "aligned_rows": int(len(timestamps)),
        "timeframe": timeframe,
        "start_ms": int(timestamps[0]),
        "end_ms": int(timestamps[-1]),
        "fingerprint": fingerprint_bars(normalized),
        "alignment": align,
        "dropped_rows": dropped,
    }
    return Panel(
        timestamps=timestamps,
        symbols=list(selected),
        open=open_df,
        high=high_df,
        low=low_df,
        close=close_df,
        volume=volume_df,
        timeframe=timeframe,
        source=source,
        provenance=provenance,
    )


@dataclass(frozen=True)
class Panel:
    timestamps: np.ndarray
    symbols: list[str]
    open: pd.DataFrame
    high: pd.DataFrame
    low: pd.DataFrame
    close: pd.DataFrame
    volume: pd.DataFrame
    timeframe: str
    source: str
    provenance: dict[str, object]

    def __len__(self) -> int:
        return len(self.timestamps)

    def view(self, index: int) -> "PanelView":
        """A history-only view through ``index`` (inclusive)."""
        if index < 0 or index >= len(self):
            raise IndexError(index)
        return PanelView(
            timestamps=self.timestamps[: index + 1],
            open=self.open.iloc[: index + 1],
            high=self.high.iloc[: index + 1],
            low=self.low.iloc[: index + 1],
            close=self.close.iloc[: index + 1],
            volume=self.volume.iloc[: index + 1],
            current_index=index,
            panel=self,
        )

    def quality(
        self,
        *,
        start: int | None = None,
        end: int | None = None,
        expected_start: int | None = None,
        expected_end: int | None = None,
        expected_symbols: Sequence[str] | None = None,
        expected_rows: int | None = None,
        expected_timeframe: str | None = None,
    ) -> DataQuality:
        """Return a data-quality report for the panel or a run window.

        ``start``/``end`` are inclusive bar indices into this panel; when
        supplied, the report covers only that window. ``expected_start``/
        ``expected_end`` are epoch-millisecond window boundaries; when supplied
        they must match the covered window exactly. ``expected_symbols``
        requires the same symbol set. ``expected_rows`` is an optional
        total-row contract for the covered window (integral values, including
        NumPy integers; bool/negative/non-integral values fail closed).
        ``expected_timeframe`` optionally overrides the panel-timeframe
        contract; when supplied it must match the panel timeframe. Window
        indices/symbols provide window identity; row counts alone are not
        treated as window identity.
        """
        bars = self.to_long()
        if start is not None or end is not None:
            if start is None or end is None:
                return DataQuality(
                    0,
                    (),
                    None,
                    0,
                    0,
                    0,
                    0,
                    0,
                    0,
                    0,
                    ("quality window requires both start and end",),
                )
            if (
                isinstance(start, bool)
                or isinstance(end, bool)
                or not isinstance(start, numbers.Integral)
                or not isinstance(end, numbers.Integral)
                or start < 0
                or end >= len(self)
                or start > end
            ):
                return DataQuality(
                    0,
                    (),
                    None,
                    0,
                    0,
                    0,
                    0,
                    0,
                    0,
                    0,
                    (
                        f"invalid quality window: start={start}, end={end}, "
                        f"panel_length={len(self)}",
                    ),
                )
            window_start = int(self.timestamps[start])
            window_end = int(self.timestamps[end])
            bars = bars[bars["timestamp"].between(window_start, window_end)]
            expected_start = window_start if expected_start is None else expected_start
            expected_end = window_end if expected_end is None else expected_end
        return assess_quality(
            bars,
            expected_timeframe=(
                self.timeframe if expected_timeframe is None else expected_timeframe
            ),
            expected_start=expected_start,
            expected_end=expected_end,
            expected_symbols=expected_symbols,
            expected_rows=expected_rows,
        )

    def to_long(self) -> pd.DataFrame:
        frames = []
        for symbol in self.symbols:
            frame = pd.DataFrame(
                {
                    "symbol": symbol,
                    "timeframe": self.timeframe,
                    "timestamp": self.timestamps,
                    "open": self.open[symbol].to_numpy(),
                    "high": self.high[symbol].to_numpy(),
                    "low": self.low[symbol].to_numpy(),
                    "close": self.close[symbol].to_numpy(),
                    "volume": self.volume[symbol].to_numpy(),
                    "source": self.source,
                }
            )
            frames.append(frame)
        return pd.concat(frames, ignore_index=True)


@dataclass(frozen=True)
class PanelView:
    """History-only panel slice used by strategy callables."""

    timestamps: np.ndarray
    open: pd.DataFrame
    high: pd.DataFrame
    low: pd.DataFrame
    close: pd.DataFrame
    volume: pd.DataFrame
    current_index: int
    panel: Panel

    @property
    def timestamp(self) -> int:
        return int(self.timestamps[self.current_index])

    def symbols(self) -> list[str]:
        return list(self.panel.symbols)


def fingerprint_bars(bars: pd.DataFrame) -> str:
    """Stable, content-based fingerprint for normalized OHLCV data.

    The serialized payload uses CRLF line endings explicitly so the fingerprint
    does not depend on the host OS's default line separator (and therefore on
    the platform running the proof).
    """
    normalized = normalize_bars(bars)
    canonical = normalized[
        ["symbol", "timeframe", "timestamp", "open", "high", "low", "close", "volume"]
    ].sort_values(["symbol", "timestamp"], kind="mergesort")
    payload = canonical.to_csv(
        index=False, float_format="%.10f", lineterminator="\r\n"
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def synthetic_bars(
    *,
    bars: int = 500,
    symbol: str = "BTC/USD",
    timeframe: str = "1h",
    start: str | datetime = "2024-01-01T00:00:00Z",
    seed: int = 7,
    drift: float = 0.0002,
    volatility: float = 0.01,
    mean_reversion: float = 0.0,
    volume: float = 1_000_000.0,
) -> pd.DataFrame:
    """Generate a deterministic, explicitly synthetic OHLCV frame.

    Synthetic rows are useful for tests and pipeline smoke runs.  They are not
    market evidence and are labeled as such in every backtest report.  The
    default volume is large relative to account size so the participation cap
    does not bind in ordinary unit tests; liquidity-constrained cases pass an
    explicit small volume.
    """
    if bars <= 0:
        raise BacktestDataError("bars must be positive")
    rng = np.random.default_rng(seed)
    timestamps = np.arange(bars, dtype="int64") * _timeframe_ms(timeframe) + _as_utc_ms(start)
    returns = np.empty(bars, dtype=float)
    previous = 0.0
    for index in range(bars):
        shock = rng.normal(0.0, volatility)
        if mean_reversion:
            previous = mean_reversion * previous + (1.0 - mean_reversion) * shock
        else:
            previous = shock
        returns[index] = drift + previous
    close = 100.0 * np.exp(np.cumsum(returns))
    open_price = np.empty(bars, dtype=float)
    open_price[0] = close[0] * (1.0 + rng.normal(0.0, volatility * 0.2))
    open_price[1:] = close[:-1]
    spread = np.abs(rng.normal(0.0, volatility * 0.35, bars))
    high = np.maximum(open_price, close) * (1.0 + spread)
    low = np.minimum(open_price, close) * (1.0 - spread)
    volume_series = volume * np.exp(rng.normal(0.0, 0.35, bars))
    return pd.DataFrame(
        {
            "symbol": symbol,
            "timeframe": timeframe,
            "timestamp": timestamps,
            "open": open_price,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume_series,
            "source": "synthetic:apex",
        }
    )


__all__ = [
    "CANONICAL_BAR_COLUMNS",
    "DataQuality",
    "Panel",
    "PanelView",
    "assess_quality",
    "build_panel",
    "fingerprint_bars",
    "normalize_bars",
    "synthetic_bars",
]