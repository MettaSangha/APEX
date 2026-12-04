"""Portfolio construction, constraints, and cost-aware target rebalancing.

The implementation uses fractional shares, a wide close-price frame, and explicit
cash/position accounting.  It is intentionally usable by the backtest engine,
the API, and the paper-execution layer without a separate data model.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

import numpy as np
import pandas as pd


class PortfolioError(ValueError):
    """Base class for portfolio construction errors."""


class InvalidWeights(PortfolioError, ValueError):
    """Raised when a target or constraint is malformed."""


class InsufficientCash(PortfolioError, RuntimeError):
    """Raised when a long-only target cannot be funded."""


Constraint = Mapping[str, Any]


# ---------------------------------------------------------------------------
# Coercion and constraints
# ---------------------------------------------------------------------------


def _as_float(value: Any, name: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise InvalidWeights(f"{name} must be numeric") from exc
    if not np.isfinite(result):
        raise InvalidWeights(f"{name} must be finite")
    return result


def _prices_frame(prices: Any) -> tuple[pd.DataFrame, list[str]]:
    """Return a numeric wide price frame and its symbol labels."""

    if prices is None:
        raise InvalidWeights("prices must be a price frame")
    frame = prices
    if hasattr(frame, "to_frame"):
        try:
            frame = frame.to_frame()
        except Exception:
            frame = prices
    if not isinstance(frame, pd.DataFrame):
        if isinstance(frame, Mapping):
            frame = pd.DataFrame(frame)
        else:
            try:
                frame = pd.DataFrame(frame)
            except Exception as exc:
                raise InvalidWeights("prices must be convertible to a DataFrame") from exc
    if frame.empty:
        raise InvalidWeights("prices must contain at least one bar")

    # Panel objects expose a wide view; prefer it when present.
    if "symbol" in frame.columns and len(frame.columns) > 2 and hasattr(prices, "to_wide"):
        try:
            wide = prices.to_wide()
            if isinstance(wide, pd.DataFrame) and not wide.empty:
                frame = wide
        except Exception:
            pass

    numeric = frame.select_dtypes(include=[np.number])
    if numeric.empty:
        raise InvalidWeights("prices must contain numeric columns")
    frame = numeric.copy()
    frame.columns = [str(symbol) for symbol in frame.columns]
    frame = frame.replace([np.inf, -np.inf], np.nan)
    if frame.isna().all().any():
        # A symbol with no observations cannot be held.
        frame = frame.drop(columns=frame.columns[frame.isna().all()])
    if frame.empty or frame.shape[1] == 0:
        raise InvalidWeights("prices must contain at least one numeric column")
    if not np.isfinite(frame.to_numpy(dtype="float64")).all():
        frame = frame.ffill().bfill()
    if not np.isfinite(frame.to_numpy(dtype="float64")).all():
        raise InvalidWeights("prices must be finite")
    if (frame.to_numpy(dtype="float64") <= 0).any():
        raise InvalidWeights("prices must be strictly positive")
    return frame, list(frame.columns)


def _weights_to_series(
    weights: Any,
    symbols: Sequence[str] | None = None,
    *,
    allow_short: bool = False,
) -> pd.Series:
    if symbols is None:
        if isinstance(weights, Mapping):
            symbols = [str(key) for key in weights]
        elif isinstance(weights, (pd.Series, pd.Index)):
            symbols = [str(key) for key in weights.index]
        else:
            symbols = [str(index) for index in range(len(weights))]
    names = [str(symbol) for symbol in symbols]

    if isinstance(weights, pd.Series):
        if weights.index.tolist() == names:
            values = weights.to_numpy(dtype="float64")
        elif len(weights) == len(names):
            values = weights.to_numpy(dtype="float64")
        else:
            raise InvalidWeights("weight Series length does not match symbols")
    elif isinstance(weights, Mapping):
        values = np.array([_as_float(weights.get(symbol, 0.0), f"weight[{symbol}]") for symbol in names])
    elif isinstance(weights, (list, tuple, np.ndarray, pd.Index)):
        values = np.asarray(weights, dtype="float64").reshape(-1)
        if len(values) != len(names):
            raise InvalidWeights("weight vector length does not match symbols")
    elif hasattr(weights, "to_dict"):
        return _weights_to_series(weights.to_dict(), symbols, allow_short=allow_short)
    else:
        raise InvalidWeights("unsupported weight type")
    if not np.isfinite(values).all():
        raise InvalidWeights("weights must be finite")
    if not allow_short:
        values = np.maximum(values, 0.0)
    return pd.Series(values, index=names, dtype="float64")


def _normalise_weights(
    weights: Any,
    symbols: Sequence[str] | None = None,
    *,
    allow_short: bool = False,
    min_weight: float = 0.0,
    max_weight: float | None = None,
    max_gross: float | None = None,
) -> pd.Series:
    """Return constrained weights.

    Weights are normalised to full investment (or to ``max_gross`` when that is
    the binding constraint).  A per-position cap that cannot be reconciled with
    a full portfolio leaves the residual in cash rather than silently
    renormalising past the cap.
    """

    series = _weights_to_series(weights, symbols, allow_short=allow_short)
    if min_weight < 0 and not allow_short:
        min_weight = 0.0
    if max_weight is not None and max_weight < min_weight:
        raise InvalidWeights("max_weight must be >= min_weight")
    if max_weight is not None and max_weight < 0:
        raise InvalidWeights("max_weight must be non-negative")
    if max_gross is not None and max_gross < 0:
        raise InvalidWeights("max_gross must be non-negative")

    if allow_short:
        raw = series.to_numpy(dtype="float64")
        if min_weight < 0:
            raw = np.clip(raw, min_weight, None)
        if max_weight is not None:
            raw = np.clip(raw, None, max_weight)
        gross = float(np.abs(raw).sum())
        if gross <= 0.0:
            raise InvalidWeights("weights must have positive gross exposure")
        target_gross = 1.0 if max_gross is None else min(float(max_gross), 1.0)
        # Allow a maximum gross above one only when explicitly requested.
        if max_gross is not None and max_gross > 1.0:
            target_gross = float(max_gross)
        raw = raw * (target_gross / gross)
        if max_weight is not None:
            cap = float(np.abs(raw).max())
            if cap > max_weight:
                raw = raw * (max_weight / cap)
        return pd.Series(raw, index=series.index, dtype="float64")

    # Long-only.  Work in absolute weight space; all values are non-negative.
    raw = np.maximum(series.to_numpy(dtype="float64"), 0.0)
    n = len(raw)
    target = 1.0 if max_gross is None else min(float(max_gross), 1.0)
    if target <= 0.0:
        raise InvalidWeights("max_gross must be positive for long-only weights")
    if min_weight * n > target + 1e-12:
        raise InvalidWeights(
            f"min_weight {min_weight} is infeasible for {n} assets at gross {target}"
        )

    if max_weight is None:
        if min_weight == 0.0:
            if raw.sum() <= 0.0:
                raw = np.full(n, 1.0 / n)
            normalised = raw / raw.sum()
            if max_gross is not None and max_gross < 1.0:
                normalised = normalised * float(max_gross)
            return pd.Series(normalised, index=series.index, dtype="float64")
        base = np.full(n, min_weight, dtype="float64")
        remaining = target - min_weight * n
        if raw.sum() > 0.0:
            base = base + remaining * (raw / raw.sum())
        else:
            base = base + remaining / n
        return pd.Series(base, index=series.index, dtype="float64")

    # Upper bound present: water-fill toward the target while respecting the cap.
    w = np.maximum(raw, min_weight)
    w = np.minimum(w, max_weight)
    for _ in range(1000):
        total = float(w.sum())
        if abs(total - target) <= 1e-12:
            break
        if total > target:
            reducible = w - min_weight
            if float(reducible.sum()) <= 1e-15:
                raise InvalidWeights("constraints are infeasible at the requested weights")
            deficit = total - target
            w = np.maximum(w - deficit * reducible / float(reducible.sum()), min_weight)
        else:
            capacity = max_weight - w
            if float(capacity.sum()) <= 1e-15:
                # Cap cannot absorb the remaining allocation; leave cash.
                break
            deficit = target - total
            if float(capacity.sum()) + 1e-12 < deficit:
                # Cap cannot absorb the remaining allocation; leave cash.
                break
            w = w + deficit * capacity / float(capacity.sum())
            w = np.minimum(w, max_weight)
    w = np.maximum(w, min_weight)
    if max_weight is not None:
        w = np.minimum(w, max_weight)
    return pd.Series(w, index=series.index, dtype="float64")


def _default_constraints(constraints: Constraint | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "allow_short": False,
        "min_weight": 0.0,
        "max_weight": 1.0,
        "max_gross": 1.0,
        "max_turnover": None,
    }
    if constraints:
        result.update(constraints)
    return result


def apply_constraints(
    weights: Mapping[str, float] | Sequence[float] | pd.Series,
    symbols: Sequence[str] | None = None,
    *,
    allow_short: bool = False,
    min_weight: float = 0.0,
    max_weight: float | None = None,
    max_gross: float | None = None,
    max_position: float | None = None,
) -> pd.Series:
    """Apply clipping, gross, and single-position constraints to a target."""

    series = _normalise_weights(
        weights,
        symbols,
        allow_short=allow_short,
        min_weight=min_weight,
        max_weight=max_weight,
        max_gross=max_gross,
    )
    if max_position is not None:
        if max_position <= 0:
            raise InvalidWeights("max_position must be positive")
        limit = float(max_position)
        if max_weight is not None:
            limit = min(limit, float(max_weight))
        series = series.clip(upper=limit)
        if not allow_short:
            total = float(series.sum())
            if total > 1.0:
                series = series / total
            # total <= 1 leaves cash unreserved rather than renormalising
            # past the single-position cap.
    if max_gross is not None:
        gross = float(series.abs().sum())
        if gross > float(max_gross):
            series = series * (float(max_gross) / gross)
    return series

def rebalance_portfolio(
    current_weights: Mapping[str, float] | Sequence[float] | pd.Series,
    target_weights: Mapping[str, float] | Sequence[float] | pd.Series,
    *,
    turnover_limit: float | None = None,
    allow_short: bool = False,
    min_weight: float = 0.0,
    max_weight: float | None = None,
    max_gross: float | None = None,
) -> pd.Series:
    """Return a target blended toward current weights when turnover is capped."""

    if isinstance(target_weights, Mapping):
        names = [str(key) for key in target_weights]
    elif isinstance(target_weights, (pd.Series, pd.Index)):
        names = [str(key) for key in target_weights.index]
    else:
        names = None
    if names is None:
        if isinstance(current_weights, Mapping):
            names = [str(key) for key in current_weights]
        else:
            names = [str(index) for index in range(len(current_weights))]
    names = [str(name) for name in names]
    current = _normalise_weights(
        current_weights,
        names,
        allow_short=allow_short,
        min_weight=min_weight,
        max_weight=max_weight,
        max_gross=max_gross,
    )
    target = _normalise_weights(
        target_weights,
        names,
        allow_short=allow_short,
        min_weight=min_weight,
        max_weight=max_weight,
        max_gross=max_gross,
    )
    current = current.reindex(target.index, fill_value=0.0)
    if turnover_limit is not None:
        turnover_limit = float(turnover_limit)
        if turnover_limit < 0:
            raise InvalidWeights("turnover_limit must be non-negative")
        one_way = float((target - current).abs().sum()) / 2.0
        if turnover_limit < one_way:
            scale = turnover_limit / one_way if one_way > 0 else 0.0
            blended = current + (target - current) * scale
            target = blended / blended.sum()
    return target


def turnover(
    previous_weights: Mapping[str, float] | Sequence[float] | pd.Series,
    target_weights: Mapping[str, float] | Sequence[float] | pd.Series,
    *,
    prices: Mapping[str, float] | Sequence[float] | pd.Series | None = None,
) -> float:
    """One-way traded notional as a fraction of portfolio equity."""

    if isinstance(previous_weights, Mapping):
        current = pd.Series(previous_weights, dtype="float64")
    elif isinstance(previous_weights, pd.Series):
        current = previous_weights.astype("float64")
    else:
        current = pd.Series(previous_weights, dtype="float64")
    if isinstance(target_weights, Mapping):
        target = pd.Series(target_weights, dtype="float64")
    elif isinstance(target_weights, pd.Series):
        target = target_weights.astype("float64")
    else:
        target = pd.Series(target_weights, dtype="float64")
    index = current.index.union(target.index)
    current = current.reindex(index, fill_value=0.0)
    target = target.reindex(index, fill_value=0.0)
    delta = float((target - current).abs().sum()) / 2.0
    if prices is not None:
        if isinstance(prices, Mapping):
            price = pd.Series(prices, dtype="float64").reindex(index)
        elif isinstance(prices, pd.Series):
            price = prices.astype("float64").reindex(index)
        else:
            price = pd.Series(prices, dtype="float64")
        if price.isna().any():
            raise InvalidWeights("prices must be supplied for every traded asset")
        notional = float(((target - current).abs() * price).sum() / 2.0)
        equity = float((target * price).sum())
        if equity <= 0:
            raise InvalidWeights("portfolio value must be positive")
        return notional / equity
    return delta


# ---------------------------------------------------------------------------
# Allocations
# ---------------------------------------------------------------------------


def equal_weight(
    weights: int | Sequence[Any] | Mapping[Any, Any] | None = None,
    *,
    allow_short: bool = False,
    min_weight: float = 0.0,
    max_weight: float | None = None,
) -> Any:
    """Equal weights.

    An integer returns a list; a sequence/mapping returns a mapping so asset
    identity is preserved.  A Series is returned as a Series.
    """

    if isinstance(weights, pd.Series):
        return _normalise_weights(
            weights,
            list(weights.index),
            allow_short=allow_short,
            min_weight=min_weight,
            max_weight=max_weight,
        )
    if weights is None:
        return [1.0]
    if isinstance(weights, (int, np.integer)) and not isinstance(weights, bool):
        count = int(weights)
        if count <= 0:
            raise InvalidWeights("asset count must be positive")
        return [1.0 / count] * count
    if isinstance(weights, Mapping):
        names = [str(key) for key in weights]
        if not names:
            raise InvalidWeights("at least one asset is required")
        return {name: 1.0 / len(names) for name in names}
    names = [str(name) for name in weights]
    if not names:
        raise InvalidWeights("at least one asset is required")
    return _normalise_weights(np.full(len(names), 1.0 / len(names)), names)


def equal_weight_series(
    symbols: Sequence[Any],
    *,
    allow_short: bool = False,
    min_weight: float = 0.0,
    max_weight: float | None = None,
) -> pd.Series:
    names = [str(symbol) for symbol in symbols]
    if not names:
        raise InvalidWeights("at least one asset is required")
    return _normalise_weights(
        np.full(len(names), 1.0 / len(names)),
        names,
        allow_short=allow_short,
        min_weight=min_weight,
        max_weight=max_weight,
    )


def _returns_frame(returns: Any) -> pd.DataFrame:
    if isinstance(returns, pd.DataFrame):
        return returns.astype("float64")
    if isinstance(returns, pd.Series):
        if isinstance(returns.index, pd.MultiIndex) and returns.index.nlevels >= 2:
            returns = returns.unstack()
        else:
            returns = returns.to_frame()
    frame = pd.DataFrame(returns)
    if frame.empty:
        raise InvalidWeights("returns must not be empty")
    return frame


def inverse_volatility(
    returns: Any,
    *,
    min_weight: float = 0.0,
    max_weight: float | None = None,
    periods_per_year: int = 252,
    risk_free: float = 0.0,
) -> pd.Series:
    frame = _returns_frame(returns)
    if frame.shape[1] == 0:
        raise InvalidWeights("no return columns")
    if frame.isna().any().any():
        frame = frame.ffill().dropna()
    volatility = frame.std(ddof=1).replace(0.0, np.nan).dropna()
    if volatility.empty or (volatility <= 0).any():
        raise InvalidWeights("returns must have positive volatility")
    weights = 1.0 / volatility
    return _normalise_weights(
        weights,
        volatility.index,
        allow_short=False,
        min_weight=min_weight,
        max_weight=max_weight,
    )


def risk_parity_weights(
    returns: Any,
    *,
    method: str = "inverse_volatility",
    min_weight: float = 0.0,
    max_weight: float | None = None,
    periods_per_year: int = 252,
    risk_free: float = 0.0,
    covariance: np.ndarray | None = None,
    tolerance: float = 1e-12,
    max_iterations: int = 1000,
) -> pd.Series:
    """Return risk-parity weights.

    ``inverse_volatility`` (the default) is the closed-form inverse-volatility
    allocation.  ``erc`` solves the equal-risk-contribution problem by
    iteratively scaling weights so each asset's risk contribution matches.
    """

    frame = _returns_frame(returns)
    if frame.shape[1] == 0:
        raise InvalidWeights("no return columns")
    if frame.isna().any().any():
        frame = frame.ffill().dropna()
    if method == "inverse_volatility":
        return inverse_volatility(
            frame,
            min_weight=min_weight,
            max_weight=max_weight,
            periods_per_year=periods_per_year,
            risk_free=risk_free,
        )
    if method not in {"erc", "equal_risk_contribution"}:
        raise InvalidWeights(f"unknown risk parity method: {method!r}")

    values = frame.to_numpy(dtype="float64")
    if covariance is None:
        covariance = np.cov(values, rowvar=False, ddof=1)
    covariance = np.asarray(covariance, dtype="float64")
    n = values.shape[1]
    if covariance.shape != (n, n):
        raise InvalidWeights("covariance must match the number of return columns")
    if not np.isfinite(covariance).all() or np.linalg.eigvalsh(covariance).min() <= 0:
        raise InvalidWeights("covariance must be finite and positive definite")

    weights = np.full(n, 1.0 / n, dtype="float64")
    for _ in range(int(max_iterations)):
        contrib = weights * (covariance @ weights)
        positive = contrib > 0
        if not positive.any():
            break
        target_contrib = np.average(contrib[positive], weights=weights[positive])
        correction = np.ones(n, dtype="float64")
        correction[positive] = np.sqrt(target_contrib / contrib[positive])
        new_weights = weights * correction
        new_weights = np.maximum(new_weights, 0.0)
        if new_weights.sum() <= 0:
            break
        new_weights /= new_weights.sum()
        if np.linalg.norm(new_weights - weights) < tolerance:
            weights = new_weights
            break
        weights = new_weights

    result = pd.Series(weights, index=frame.columns, dtype="float64")
    return _normalise_weights(
        result,
        result.index,
        allow_short=False,
        min_weight=min_weight,
        max_weight=max_weight,
    )


def risk_parity(returns: Any, **kwargs: Any) -> pd.Series:
    return risk_parity_weights(returns, **kwargs)


def min_variance_weights(
    returns: Any,
    *,
    min_weight: float = 0.0,
    max_weight: float | None = None,
) -> pd.Series:
    frame = _returns_frame(returns)
    covariance = np.cov(frame.to_numpy(dtype="float64"), rowvar=False, ddof=1)
    n = covariance.shape[0]
    try:
        weights = np.linalg.solve(covariance, np.ones(n))
        weights = weights / weights.sum()
    except np.linalg.LinAlgError:
        weights = np.full(n, 1.0 / n)
    result = pd.Series(weights, index=frame.columns, dtype="float64")
    return _normalise_weights(
        result,
        result.index,
        allow_short=False,
        min_weight=min_weight,
        max_weight=max_weight,
    )


def compute_weights(
    returns: Any,
    *,
    method: str = "risk_parity",
    **kwargs: Any,
) -> pd.Series:
    frame = _returns_frame(returns)
    if method == "equal":
        return equal_weight_series(frame.columns)
    if method == "inverse_volatility":
        return inverse_volatility(frame, **kwargs)
    if method in {"risk_parity", "erc"}:
        return risk_parity_weights(
            frame,
            method="erc" if method == "erc" else "inverse_volatility",
            **kwargs,
        )
    raise InvalidWeights(f"unknown weight method: {method!r}")


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------


def _index_label(value: Any) -> str:
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            pass
    return str(value)


def _records_frame(frame: pd.DataFrame) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for index, row in frame.iterrows():
        item: dict[str, Any] = {"timestamp": _index_label(index)}
        for key, value in row.items():
            item[str(key)] = float(value) if np.isscalar(value) and not isinstance(value, (str, bytes)) else value
        records.append(item)
    return records


def _records_series(series: pd.Series) -> list[dict[str, Any]]:
    return [
        {"timestamp": _index_label(index), "value": float(value)}
        for index, value in series.items()
    ]


def _annual_return(equity: pd.Series) -> float:
    if len(equity) < 2:
        return 0.0
    start, end = float(equity.iloc[0]), float(equity.iloc[-1])
    if start <= 0 or end <= 0:
        return -1.0
    periods = max(1, len(equity) - 1)
    return float((end / start) ** (252.0 / periods) - 1.0)


def _annual_volatility(returns: pd.Series) -> float:
    values = returns.dropna().to_numpy(dtype="float64")
    if len(values) < 2:
        return 0.0
    return float(np.std(values, ddof=1) * np.sqrt(252.0))


def _sharpe(returns: pd.Series) -> float:
    values = returns.dropna().to_numpy(dtype="float64")
    if len(values) < 2:
        return 0.0
    std = float(np.std(values, ddof=1))
    if std <= 0:
        return 0.0
    return float(np.mean(values) / std * np.sqrt(252.0))


def _max_drawdown(equity: pd.Series) -> float:
    values = equity.dropna().to_numpy(dtype="float64")
    if len(values) == 0:
        return 0.0
    peak = np.maximum.accumulate(values)
    return float(np.min(values / peak - 1.0))


@dataclass
class PortfolioResult:
    initial_equity: float
    final_equity: float
    total_return: float
    equity: pd.Series
    returns: pd.Series
    weights: pd.DataFrame
    positions: pd.DataFrame
    cash: pd.Series
    trades: pd.DataFrame
    costs: pd.Series
    turnover: pd.Series
    exposure: pd.Series
    timestamps: pd.Index
    benchmark_equity: pd.Series | None = None

    @property
    def annual_return(self) -> float:
        return _annual_return(self.equity)

    @property
    def annual_volatility(self) -> float:
        return _annual_volatility(self.returns)

    @property
    def sharpe(self) -> float:
        return _sharpe(self.returns)

    @property
    def max_drawdown(self) -> float:
        return _max_drawdown(self.equity)

    @property
    def cagr(self) -> float:
        return self.annual_return

    @property
    def total_turnover(self) -> float:
        return float(self.turnover.sum())

    @property
    def total_costs(self) -> float:
        return float(self.costs.sum())

    def to_dict(self) -> dict[str, Any]:
        return {
            "initial_equity": self.initial_equity,
            "final_equity": self.final_equity,
            "total_return": self.total_return,
            "annual_return": self.annual_return,
            "annual_volatility": self.annual_volatility,
            "sharpe": self.sharpe,
            "max_drawdown": self.max_drawdown,
            "cagr": self.cagr,
            "total_turnover": self.total_turnover,
            "total_costs": self.total_costs,
            "equity": _records_series(self.equity),
            "returns": _records_series(self.returns),
            "cash": _records_series(self.cash),
            "weights": _records_frame(self.weights),
            "positions": _records_frame(self.positions),
            "trades": _records_frame(self.trades),
            "turnover": _records_series(self.turnover),
            "exposure": _records_series(self.exposure),
        }

    def json(self) -> str:
        import json

        return json.dumps(self.to_dict(), indent=2, sort_keys=True, default=str)

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


class PortfolioEngine:
    """Backtest a target-weight portfolio over a close-price frame.

    Parameters
    ----------
    prices:
        Wide numeric close-price frame (or an object with a wide view).
    initial_cash:
        Starting cash.
    target_weights:
        Constant mapping/Series, a per-bar DataFrame, or a callable.  A callable
        receives ``(frame, bar_index)`` and returns a target.
    strategy:
        Optional alias for ``target_weights`` when it is callable.
    constraints:
        Mapping of ``allow_short``, ``min_weight``, ``max_weight``,
        ``max_gross``, ``max_turnover``.
    cost_bps / fee_bps / slippage_bps:
        Cost components charged on traded notional.
    cost_model:
        Optional object with ``fee_bps``, ``spread_bps``, ``slippage_bps``
        attributes.
    max_turnover:
        Per-rebalance one-way turnover cap as a fraction of pre-trade equity.
        Targets beyond the cap are blended toward current weights, producing a
        gradual rebalance.
    execution_lag:
        Bars between target formation and execution.  ``0`` executes at the
        current close; ``1`` uses the previous target on the next bar.
    """

    def __init__(
        self,
        prices: Any,
        initial_cash: float = 10_000.0,
        target_weights: Any = None,
        *,
        strategy: Callable[..., Any] | None = None,
        constraints: Constraint | None = None,
        rebalance_frequency: str | None = "start",
        cost_bps: float = 0.0,
        fee_bps: float | None = None,
        slippage_bps: float | None = None,
        cost_model: Any = None,
        allow_short: bool | None = None,
        min_weight: float | None = None,
        max_weight: float | None = None,
        max_gross: float | None = None,
        max_turnover: float | None = None,
        max_position: float | None = None,
        execution_lag: int = 0,
        benchmark: Any = None,
        name: str = "portfolio",
        weights: Any = None,
        **kwargs: Any,
    ) -> None:
        self.prices = prices
        self.initial_cash = _as_float(initial_cash, "initial_cash")
        if self.initial_cash <= 0:
            raise InvalidWeights("initial_cash must be positive")
        self.target_weights = target_weights if target_weights is not None else weights
        if strategy is not None:
            self.target_weights = strategy if self.target_weights is None else self.target_weights
        self.strategy = strategy
        self.constraints = constraints
        self.rebalance_frequency = rebalance_frequency
        self.cost_bps = _as_float(cost_bps, "cost_bps")
        self.fee_bps = self.cost_bps if fee_bps is None else _as_float(fee_bps, "fee_bps")
        self.slippage_bps = 0.0 if slippage_bps is None else _as_float(slippage_bps, "slippage_bps")
        self.cost_model = cost_model
        self.allow_short = bool(allow_short) if allow_short is not None else False
        self.min_weight = 0.0 if min_weight is None else _as_float(min_weight, "min_weight")
        self.max_weight = 1.0 if max_weight is None else _as_float(max_weight, "max_weight")
        self.max_gross = 1.0 if max_gross is None else _as_float(max_gross, "max_gross")
        self.max_turnover = max_turnover
        self.max_position = max_position
        self.execution_lag = int(execution_lag)
        if self.execution_lag < 0:
            raise InvalidWeights("execution_lag must be non-negative")
        self.benchmark = benchmark
        self.name = name
        self._frame: pd.DataFrame | None = None
        self._symbols: list[str] = []

    # -- public helpers -----------------------------------------------------

    def prepare(self) -> tuple[pd.DataFrame, list[str]]:
        frame, symbols = _prices_frame(self.prices)
        self._frame, self._symbols = frame, symbols
        return frame, symbols

    def _constraints(self) -> dict[str, Any]:
        constraints = _default_constraints(self.constraints)
        constraints["allow_short"] = bool(self.allow_short or constraints.get("allow_short", False))
        constraints["min_weight"] = max(self.min_weight, float(constraints.get("min_weight", 0.0)))
        constraints["max_weight"] = min(self.max_weight, float(constraints.get("max_weight", 1.0)))
        if constraints.get("max_gross") is None:
            constraints["max_gross"] = self.max_gross
        if constraints.get("max_turnover") is None:
            constraints["max_turnover"] = self.max_turnover
        if self.max_turnover is not None:
            constraints["max_turnover"] = self.max_turnover
        if self.max_position is not None:
            if self.max_position <= 0:
                raise InvalidWeights("max_position must be positive")
            constraints["max_weight"] = min(
                float(constraints["max_weight"]), float(self.max_position)
            )
        return constraints

    def _cost_rate(self, notional: float) -> float:
        if self.cost_model is not None:
            fee = float(getattr(self.cost_model, "fee_bps", 0.0) or 0.0)
            spread = float(getattr(self.cost_model, "spread_bps", 0.0) or 0.0)
            slippage = float(getattr(self.cost_model, "slippage_bps", 0.0) or 0.0)
        else:
            fee = self.fee_bps
            spread = 0.0
            slippage = self.slippage_bps
        return max(0.0, (fee + spread + slippage) / 10_000.0)

    def _target_for(
        self,
        frame: pd.DataFrame,
        bar: int,
        current: pd.Series,
        constraints: dict[str, Any],
    ) -> pd.Series:
        target = self.target_weights
        if self.strategy is not None:
            try:
                candidate = self.strategy(frame, bar)
            except TypeError:
                candidate = self.strategy(frame, frame.index[bar], current)
            if candidate is not None:
                target = candidate
        if isinstance(target, pd.DataFrame):
            row = target.iloc[min(bar, len(target) - 1)]
            if isinstance(row, pd.Series) and row.index.tolist() == list(frame.columns):
                target = row
            else:
                target = pd.Series([float(value) for value in row], index=list(frame.columns))
        elif callable(target) and not isinstance(target, (pd.Series, pd.DataFrame, Mapping)):
            try:
                target = target(frame, bar)
            except TypeError:
                target = target(frame, frame.index[bar], current)
        if target is None:
            target = 1.0 / len(frame.columns)
        return _normalise_weights(
            target,
            list(frame.columns),
            allow_short=constraints["allow_short"],
            min_weight=constraints["min_weight"],
            max_weight=constraints["max_weight"],
            max_gross=constraints["max_gross"],
        )

    def run(self, target_weights: Any = None, **overrides: Any) -> PortfolioResult:
        """Run the backtest, optionally overriding the target or config."""

        saved = {
            "target_weights": self.target_weights,
            "strategy": self.strategy,
            "constraints": self.constraints,
            "cost_bps": self.cost_bps,
            "fee_bps": self.fee_bps,
            "slippage_bps": self.slippage_bps,
            "allow_short": self.allow_short,
            "min_weight": self.min_weight,
            "max_weight": self.max_weight,
            "max_gross": self.max_gross,
            "max_turnover": self.max_turnover,
        }
        if target_weights is not None:
            self.target_weights = target_weights
        for key, value in overrides.items():
            if hasattr(self, key):
                setattr(self, key, value)
        try:
            return self._run_impl()
        finally:
            for key, value in saved.items():
                setattr(self, key, value)

    def backtest(self, *args: Any, **kwargs: Any) -> PortfolioResult:
        return self.run(*args, **kwargs)

    def run_equal_weight(self, **kwargs: Any) -> PortfolioResult:
        frame, symbols = self.prepare()
        return self.run(equal_weight_series(symbols), **kwargs)

    def summary(self) -> dict[str, Any]:
        return self.run().to_dict()

    def _run_impl(self) -> PortfolioResult:
        frame, symbols = self.prepare()
        constraints = self._constraints()
        index = frame.index
        n = len(frame)
        price_values = frame.to_numpy(dtype="float64")

        initial_target = self._target_for(frame, 0, pd.Series(0.0, index=symbols), constraints)
        initial_values = initial_target.to_numpy(dtype="float64") * self.initial_cash
        quantities = initial_values / price_values[0]
        cash = self.initial_cash * (1.0 - float(initial_target.sum()))
        if cash < -1e-9:
            # Absorb tiny floating-point residue rather than borrowing.
            scale = self.initial_cash / max(float(initial_values.sum()), 1e-12)
            quantities *= scale
            cash = 0.0

        equity_values: list[float] = []
        cash_values: list[float] = []
        weights_rows: list[dict[str, float]] = []
        exposure_rows: list[float] = []
        trades: list[dict[str, Any]] = []
        costs: list[float] = []
        turnover: list[float] = []
        executed_target = initial_target.copy()
        pending_target: pd.Series | None = None

        for bar in range(n):
            prices = price_values[bar]
            if bar == 0:
                target = initial_target
            else:
                if self.rebalance_frequency in {None, "never", "off"}:
                    target = executed_target
                else:
                    target = self._target_for(frame, bar, executed_target, constraints)
                    if self.execution_lag > 0 and pending_target is not None:
                        target = pending_target
                    pending_target = target

            current = _current_weights(quantities, prices, symbols)
            effective = rebalance_portfolio(
                current,
                target,
                turnover_limit=constraints.get("max_turnover"),
                allow_short=constraints["allow_short"],
                min_weight=constraints["min_weight"],
                max_weight=constraints["max_weight"],
                max_gross=constraints["max_gross"],
            )
            if not constraints["allow_short"]:
                effective = effective.clip(lower=0.0)
                if float(effective.sum()) <= 0:
                    effective = current.copy()
                else:
                    effective = effective / float(effective.sum())
            effective = _normalise_weights(
                effective,
                symbols,
                allow_short=constraints["allow_short"],
                min_weight=constraints["min_weight"],
                max_weight=constraints["max_weight"],
                max_gross=constraints["max_gross"],
            )

            equity_before = cash + float(np.sum(quantities * prices))
            if equity_before <= 0:
                raise InsufficientCash("portfolio value is non-positive")
            cost_rate = self._cost_rate(1.0)
            target_values = effective.to_numpy(dtype="float64") * equity_before
            holdings = quantities * prices
            delta = target_values - holdings
            buys = float(np.sum(np.maximum(delta, 0.0)))
            sells = float(np.sum(np.maximum(-delta, 0.0)))
            cost = (buys + sells) * cost_rate
            cash_after = cash - (buys - sells) - cost
            # Keep cash non-negative by trimming desired buys when the cost of
            # a same-bar sell/buy round trip would otherwise exceed liquidity.
            # Trim only the target values so quantities, cash, and equity stay
            # internally consistent.
            for _ in range(8):
                if cash_after >= -1e-9 or buys <= 0:
                    break
                reduction = min(buys, -cash_after / (1.0 + cost_rate))
                factor = max(0.0, 1.0 - reduction / buys)
                positive = delta > 0
                target_values[positive] *= factor
                delta = target_values - holdings
                buys = float(np.sum(np.maximum(delta, 0.0)))
                sells = float(np.sum(np.maximum(-delta, 0.0)))
                cost = (buys + sells) * cost_rate
                cash_after = cash + sells - buys - cost
            if cash_after < -1e-9:
                raise InsufficientCash("target requires more cash than available")
            quantities = quantities + delta / prices
            cash = cash_after
            executed_target = effective.copy()
            equity_after = cash + float(np.sum(quantities * prices))
            equity_values.append(equity_after)
            cash_values.append(cash)
            weights_rows.append({symbol: float(effective.iloc[idx]) for idx, symbol in enumerate(symbols)})
            exposure_rows.append(float(np.sum(quantities * prices) / equity_after) if equity_after > 0 else 0.0)
            costs.append(cost)
            turnover.append((buys + sells) / equity_before if equity_before > 0 else 0.0)
            if buys + sells > 1e-15:
                for idx, symbol in enumerate(symbols):
                    if abs(delta[idx]) <= 1e-15:
                        continue
                    trades.append(
                        {
                            "timestamp": _index_label(index[bar]),
                            "symbol": symbol,
                            "side": "buy" if delta[idx] > 0 else "sell",
                            "quantity": float(abs(delta[idx]) / prices[idx]),
                            "price": float(prices[idx]),
                            "notional": float(abs(delta[idx])),
                            "cost": float(abs(delta[idx]) * cost_rate),
                        }
                    )

        equity_series = pd.Series(equity_values, index=index, dtype="float64")
        cash_series = pd.Series(cash_values, index=index, dtype="float64")
        weights_frame = pd.DataFrame(weights_rows, index=index, columns=symbols, dtype="float64")
        cost_series = pd.Series(costs, index=index, dtype="float64")
        turnover_series = pd.Series(turnover, index=index, dtype="float64")
        exposure_series = pd.Series(exposure_rows, index=index, dtype="float64")
        final_equity = float(cash + float(np.sum(quantities * price_values[-1])))
        if not np.isclose(final_equity, float(equity_series.iloc[-1]), rtol=1e-9, atol=1e-7):
            equity_series.iloc[-1] = final_equity
        returns = equity_series.pct_change().fillna(0.0)
        if len(returns):
            returns.iloc[0] = 0.0
        positions_frame = pd.DataFrame(
            [
                {
                    "symbol": symbol,
                    "quantity": float(quantities[idx]),
                    "market_value": float(quantities[idx] * price_values[-1][idx]),
                    "cost_basis": float(quantities[idx] * price_values[0][idx]),
                }
                for idx, symbol in enumerate(symbols)
            ],
            columns=["symbol", "quantity", "market_value", "cost_basis"],
        )
        trades_frame = pd.DataFrame(
            trades,
            columns=["timestamp", "symbol", "side", "quantity", "price", "notional", "cost"],
        )
        benchmark_equity = None
        if self.benchmark is not None:
            try:
                benchmark_values = np.asarray(self.benchmark, dtype="float64")
                if benchmark_values.shape == (n,):
                    benchmark_equity = pd.Series(benchmark_values, index=index, dtype="float64")
            except Exception:
                benchmark_equity = None

        return PortfolioResult(
            initial_equity=self.initial_cash,
            final_equity=final_equity,
            total_return=float(final_equity / self.initial_cash - 1.0),
            equity=equity_series,
            returns=returns,
            weights=weights_frame,
            positions=positions_frame,
            cash=cash_series,
            trades=trades_frame,
            costs=cost_series,
            turnover=turnover_series,
            exposure=exposure_series,
            timestamps=index,
            benchmark_equity=benchmark_equity,
        )


def _current_weights(quantities: np.ndarray, prices: np.ndarray, symbols: Sequence[str]) -> pd.Series:
    values = quantities * prices
    total = float(values.sum())
    if total <= 0:
        return pd.Series(0.0, index=list(symbols))
    return pd.Series(values / total, index=list(symbols))


Portfolio = PortfolioEngine
run_portfolio = PortfolioEngine


def run_portfolio_weights(
    prices: Any,
    target_weights: Any,
    *,
    initial_cash: float = 10_000.0,
    **kwargs: Any,
) -> PortfolioResult:
    return PortfolioEngine(prices, initial_cash=initial_cash, target_weights=target_weights, **kwargs).run()


def rebalance(
    prices: Any,
    current_weights: Mapping[str, float] | Sequence[float] | pd.Series,
    target_weights: Mapping[str, float] | Sequence[float] | pd.Series,
    **kwargs: Any,
) -> pd.Series:
    """Return constrained rebalanced target weights (no accounting)."""

    frame, symbols = _prices_frame(prices)
    current = _normalise_weights(
        current_weights,
        symbols,
        allow_short=kwargs.get("allow_short", False),
        min_weight=kwargs.get("min_weight", 0.0),
        max_weight=kwargs.get("max_weight", 1.0),
        max_gross=kwargs.get("max_gross", 1.0),
    )
    target = _normalise_weights(
        target_weights,
        symbols,
        allow_short=kwargs.get("allow_short", False),
        min_weight=kwargs.get("min_weight", 0.0),
        max_weight=kwargs.get("max_weight", 1.0),
        max_gross=kwargs.get("max_gross", 1.0),
    )
    return rebalance_portfolio(
        current,
        target,
        turnover_limit=kwargs.get("max_turnover", kwargs.get("turnover_limit")),
        allow_short=kwargs.get("allow_short", False),
        min_weight=kwargs.get("min_weight", 0.0),
        max_weight=kwargs.get("max_weight", 1.0),
        max_gross=kwargs.get("max_gross", 1.0),
    )
