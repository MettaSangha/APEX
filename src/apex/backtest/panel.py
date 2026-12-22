"""Deterministic synthetic data and panel construction for APEX backtests."""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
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


def assess_quality(bars: pd.DataFrame, expected_timeframe: str | None = None) -> DataQuality:
    """Return a data-quality report without dropping or altering rows.

    The report is auditable: counts are derived from the input, not asserted.
    Invalid rows are reported through ``errors`` and fail ``passed``; callers
    that need a panel should still use :func:`build_panel`, which refuses to
    silently discard overlapping coverage.
    """
    if not isinstance(bars, pd.DataFrame):
        return DataQuality(0, (), None, 0, 0, 0, 0, 0, 0, 0, ("bars must be a pandas DataFrame",))

    raw = bars.copy()
    errors: list[str] = []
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


_ZERO_WIDTH_CHARS = "\u200b\u200c\u200d\u2060\ufeff\u00ad"


# Confusable lookalikes for the letters in "source" (Cyrillic/Greek),
# mirroring the registry canonical fold: a declaration header cannot
# hide behind encoding, spelling, or homoglyph form (review R1).
_HEADER_CONFUSABLES = str.maketrans({
    "\u0455": "s", "\u03c3": "s", "\u03c2": "s",  # dze, sigma, final sigma
    "\u043e": "o", "\u03bf": "o",                  # Cyrillic/Greek o
    "\u0443": "u", "\u03c5": "u",                  # Cyrillic u, upsilon
    "\u0441": "c",                                  # Cyrillic es
    "\u0435": "e", "\u03b5": "e",                  # Cyrillic ie, epsilon
})


def _fold_header(column: str) -> str:
    """Canonical fold for source-header detection: NFKD accent strip,
    zero-width removal, confusable skeleton, casefold, whitespace strip."""
    decomposed = unicodedata.normalize("NFKD", column)
    folded = "".join(
        char for char in decomposed if not unicodedata.combining(char)
    )
    folded = folded.translate(
        dict.fromkeys(map(ord, _ZERO_WIDTH_CHARS), None)
    )
    return folded.casefold().translate(_HEADER_CONFUSABLES).strip()

def declared_panel_source(normalized: pd.DataFrame) -> str | None:
    """Declared bar source for provenance, fail-closed (Gate 4 C-F1).

    Returns None when the frame has no ``source`` column (callers keep
    their existing default). When a source column is present, every
    row must declare the same non-blank string source: blank, missing,
    whitespace/zero-width-only, or malformed (non-string) entries are
    an ambiguous component and yield ``"mixed"`` — never silently
    dropped so the remaining rows can launder the panel into an
    eligible declaration. Multiple distinct sources also yield
    ``"mixed"``, as before.
    """
    # Duplicate or variant source headers (``source,source`` mangled
    # to ``source.1`` by CSV readers, ``Source``/``SOURCE``/padded
    # spellings) are ambiguous declarations: fail closed rather than
    # ignoring the extra column and laundering its contents.
    source_like = [
        column
        for column in normalized.columns
        if isinstance(column, str)
        and re.fullmatch(r"source(\.\d+)?", _fold_header(column))
    ]
    if source_like != ["source"]:
        return "mixed" if source_like else None
    declared: set[str] = set()
    for value in normalized["source"]:
        if not isinstance(value, str):
            return "mixed"
        if not value.strip().strip(_ZERO_WIDTH_CHARS).strip():
            return "mixed"
        declared.add(value)
    if len(declared) != 1:
        return "mixed"
    return next(iter(declared))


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

    # C-F1: blank/malformed source entries are ambiguous, never dropped.
    source = declared_panel_source(normalized) or "mixed"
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
        """A history-only view through ``index`` (inclusive).

        APEX-003: the view carries *copies* of the sliced bars only. It
        holds no reference to this panel, so no attribute or method on the
        view can reach bars after ``index``, and mutating view data cannot
        mutate the panel.
        """
        if index < 0 or index >= len(self):
            raise IndexError(index)
        end = index + 1
        return PanelView(
            timestamps=np.array(self.timestamps[:end], copy=True),
            symbols=tuple(self.symbols),
            open=self.open.iloc[:end].to_numpy(copy=True),
            high=self.high.iloc[:end].to_numpy(copy=True),
            low=self.low.iloc[:end].to_numpy(copy=True),
            close=self.close.iloc[:end].to_numpy(copy=True),
            volume=self.volume.iloc[:end].to_numpy(copy=True),
            current_index=index,
        )

    def quality(self) -> DataQuality:
        bars = self.to_long()
        return assess_quality(bars, expected_timeframe=self.timeframe)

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


class PanelView:
    __slots__ = (
        "_timestamps",
        "_symbols",
        "_open",
        "_high",
        "_low",
        "_close",
        "_volume",
        "current_index",
        "_frames",
    )
    """History-only panel slice used by strategy callables.

    Information boundary (APEX-003): a view contains copied bars through
    ``current_index`` and nothing else — no reference to the source
    :class:`Panel`, no shared buffers with it, and no method that can
    widen the window. The only data a strategy can observe is
    ``timestamps``/``open``/``high``/``low``/``close``/``volume`` through
    the current bar, plus ``symbols()`` and ``timestamp``.
    """

    def __init__(
        self,
        *,
        timestamps: np.ndarray,
        symbols: Sequence[str],
        open: np.ndarray,
        high: np.ndarray,
        low: np.ndarray,
        close: np.ndarray,
        volume: np.ndarray,
        current_index: int,
    ) -> None:
        object.__setattr__(self, "_timestamps", np.array(timestamps, copy=True))
        object.__setattr__(self, "_symbols", tuple(symbols))
        for name, values in (
            ("_open", open),
            ("_high", high),
            ("_low", low),
            ("_close", close),
            ("_volume", volume),
        ):
            array = np.array(values, dtype=float, copy=True)
            if array.ndim == 1:
                array = array.reshape(-1, 1)
            object.__setattr__(self, name, array)
        object.__setattr__(self, "current_index", int(current_index))
        object.__setattr__(self, "_frames", {})

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("PanelView is immutable")

    @property
    def timestamps(self) -> np.ndarray:
        return np.array(self._timestamps, copy=True)

    def _frame(self, name: str, values: np.ndarray) -> pd.DataFrame:
        frame = self._frames.get(name)
        if frame is None:
            frame = pd.DataFrame(
                np.array(values, copy=True),
                index=pd.Index(np.array(self._timestamps, copy=True), name="timestamp"),
                columns=pd.Index(list(self._symbols), name="symbol"),
            )
            self._frames[name] = frame
        return frame

    @property
    def open(self) -> pd.DataFrame:
        return self._frame("open", self._open)

    @property
    def high(self) -> pd.DataFrame:
        return self._frame("high", self._high)

    @property
    def low(self) -> pd.DataFrame:
        return self._frame("low", self._low)

    @property
    def close(self) -> pd.DataFrame:
        return self._frame("close", self._close)

    @property
    def volume(self) -> pd.DataFrame:
        return self._frame("volume", self._volume)

    @property
    def timestamp(self) -> int:
        return int(self._timestamps[self.current_index])

    def symbols(self) -> list[str]:
        return list(self._symbols)


def fingerprint_bars(bars: pd.DataFrame) -> str:
    """Stable, content-based fingerprint for normalized OHLCV data."""
    normalized = normalize_bars(bars)
    canonical = normalized[
        ["symbol", "timeframe", "timestamp", "open", "high", "low", "close", "volume"]
    ].sort_values(["symbol", "timestamp"], kind="mergesort")
    payload = canonical.to_csv(index=False, float_format="%.10f").encode("utf-8")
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
    volume: float = 10.0,
) -> pd.DataFrame:
    """Generate a deterministic, explicitly synthetic OHLCV frame.

    Synthetic rows are useful for tests and pipeline smoke runs.  They are not
    market evidence and are labeled as such in every backtest report.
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