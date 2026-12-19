"""Timestamp-safe long-only signal strategies for APEX backtests.

Strategies receive a :class:`~apex.backtest.panel.PanelView` whose data ends at
the current bar's close.  The boundary is enforced by construction
(APEX-003): the view carries copied bars through the current bar only and
no reference to the full panel, so future bars are not reachable through
the strategy interface.  Targets
are long-only weights in ``[0, 1]`` because the initial operating mode is
spot Binance.US; short selling is not modeled.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Any

import pandas as pd

from .errors import BacktestStrategyError
from .panel import PanelView

Strategy = Callable[[PanelView], float | Mapping[str, float]]


def _close_series(history: PanelView, symbol: str) -> pd.Series:
    if symbol not in history.close.columns:
        raise BacktestStrategyError(f"symbol {symbol!r} is not present in the panel")
    return history.close[symbol].astype(float)


def _require_history(history: PanelView, needed: int) -> None:
    if len(history.close) < needed:
        raise BacktestStrategyError(
            f"strategy requires {needed} bars, but only {len(history.close)} are available"
        )


def _target(symbols: list[str], value: float) -> float | dict[str, float]:
    if len(symbols) != 1:
        raise BacktestStrategyError(
            "this single-asset strategy requires one symbol; pass a mapping for multi-asset panels"
        )
    if not math.isfinite(value) or value < 0 or value > 1:
        raise BacktestStrategyError(f"target weight must be finite and in [0, 1], got {value!r}")
    return value


def buy_and_hold(history: PanelView) -> float | Mapping[str, float]:
    symbols = history.symbols()
    if not symbols:
        raise BacktestStrategyError("empty symbol universe")
    return {symbol: 1.0 / len(symbols) for symbol in symbols}


def cash(history: PanelView) -> float | Mapping[str, float]:
    return 0.0


def equal_weight(history: PanelView) -> dict[str, float]:
    symbols = history.symbols()
    if not symbols:
        raise BacktestStrategyError("empty symbol universe")
    return {symbol: 1.0 / len(symbols) for symbol in symbols}


def moving_average_cross(
    history: PanelView, fast: int = 20, slow: int = 50
) -> float | Mapping[str, float]:
    if fast <= 0 or slow <= 0 or fast >= slow:
        raise BacktestStrategyError("moving_average_cross requires 0 < fast < slow")
    _require_history(history, slow)
    weights: dict[str, float] = {}
    for symbol in history.symbols():
        close = _close_series(history, symbol)
        fast_ma = float(close.rolling(fast, min_periods=fast).mean().iloc[-1])
        slow_ma = float(close.rolling(slow, min_periods=slow).mean().iloc[-1])
        if not (math.isfinite(fast_ma) and math.isfinite(slow_ma)):
            raise BacktestStrategyError("moving averages are not finite")
        weights[symbol] = 1.0 if fast_ma > slow_ma else 0.0
    return weights


def momentum(
    history: PanelView, lookback: int = 20, threshold: float = 0.0
) -> float | Mapping[str, float]:
    if lookback <= 0:
        raise BacktestStrategyError("momentum lookback must be > 0")
    _require_history(history, lookback + 1)
    weights: dict[str, float] = {}
    for symbol in history.symbols():
        close = _close_series(history, symbol)
        past = float(close.iloc[-1 - lookback])
        current = float(close.iloc[-1])
        if past <= 0:
            raise BacktestStrategyError("momentum price is non-positive")
        weights[symbol] = 1.0 if current / past - 1.0 > threshold else 0.0
    return weights


def mean_reversion(
    history: PanelView,
    lookback: int = 20,
    zscore: float = 1.0,
) -> float | Mapping[str, float]:
    if lookback <= 1:
        raise BacktestStrategyError("mean_reversion lookback must be > 1")
    if zscore <= 0:
        raise BacktestStrategyError("mean_reversion zscore must be > 0")
    _require_history(history, lookback + 1)
    weights: dict[str, float] = {}
    for symbol in history.symbols():
        close = _close_series(history, symbol)
        window = close.iloc[-lookback:]
        mean = float(window.mean())
        std = float(window.std(ddof=1))
        if not math.isfinite(std) or std <= 0:
            weights[symbol] = 0.0
            continue
        z = (float(close.iloc[-1]) - mean) / std
        weights[symbol] = 1.0 if z < -zscore else 0.0
    return weights


def threshold_from_probability(
    probability: float, threshold: float = 0.5
) -> float:
    """Long-only conversion of a P(up) probability for a single asset."""
    if not (0.0 <= probability <= 1.0):
        raise BacktestStrategyError("probability must be in [0, 1]")
    if not (0.0 <= threshold <= 1.0):
        raise BacktestStrategyError("threshold must be in [0, 1]")
    return 1.0 if probability >= threshold else 0.0


def make_strategy(
    name: str,
    **params: Any,
) -> Strategy:
    """Build a callable strategy by name, with validated parameters."""
    registry: dict[str, Callable[..., float | Mapping[str, float]]] = {
        "buy_and_hold": buy_and_hold,
        "cash": cash,
        "equal_weight": equal_weight,
        "moving_average_cross": moving_average_cross,
        "momentum": momentum,
        "mean_reversion": mean_reversion,
    }
    key = name.strip().lower()
    if key not in registry:
        raise BacktestStrategyError(
            f"unknown strategy {name!r}; choose from {sorted(registry)}"
        )
    function = registry[key]
    if key in {"moving_average_cross", "momentum", "mean_reversion"}:
        def strategy(history: PanelView) -> float | Mapping[str, float]:
            return function(history, **params)
    else:
        def strategy(history: PanelView) -> float | Mapping[str, float]:
            return function(history)
    strategy.__name__ = f"{key}_strategy"  # type: ignore[attr-defined]
    return strategy


__all__ = [
    "Strategy",
    "buy_and_hold",
    "cash",
    "equal_weight",
    "make_strategy",
    "mean_reversion",
    "momentum",
    "moving_average_cross",
    "threshold_from_probability",
]