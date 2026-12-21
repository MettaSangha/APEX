"""Tail, exposure, correlation, and regime risk analytics.

This module is deliberately data-free: it accepts returns, equity curves, or
weight vectors and returns plain numeric results. It never contacts a network
and never authorizes an order.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from numbers import Real
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd


class RiskError(ValueError):
    """Raised when a risk calculation receives invalid input."""


def _strict_bool(value: Any, name: str) -> bool:
    """Return *value* only if it is exactly a ``bool`` (fail closed).

    Truthy non-bools such as ``"false"``, ``1``, or ``np.bool_(True)`` are
    not consent/opt-in values and raise :class:`RiskError`.
    """
    if type(value) is not bool:
        raise RiskError(f"{name} must be a bool")
    return value


def _real_to_float(value: Any, name: str) -> float:
    """Convert a real numeric scalar to ``float`` under the APEX-008 policy.

    Accepted: ``int``/``float`` and other :class:`numbers.Real` values
    (including ``Fraction`` and NumPy integer/floating scalars), plus
    ``Decimal``. ``Decimal``/``Fraction`` are accepted consistently here,
    in order/fill fields, and in ledger cash, by conversion to ``float``
    with a finiteness check. Booleans (including ``np.bool_``), strings,
    bytes, complex values, and ``None`` are rejected, never coerced.
    """
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (Real, Decimal)):
        raise RiskError(f"{name} must be a real number")
    try:
        converted = float(value)
    except (OverflowError, ValueError) as exc:
        raise RiskError(f"{name} must be a finite real number") from exc
    if not math.isfinite(converted):
        raise RiskError(f"{name} must be a finite real number")
    return converted


def _weights_to_array(weights: Any) -> np.ndarray:
    """Parse exposure weights, rejecting bool/string elements in any container.

    The element type is inspected before float conversion, so the bool
    rejection cannot be bypassed via a DataFrame, an object-dtype array,
    or a list containing ``np.bool_``; string weights such as ``"0.5"``
    are likewise rejected rather than parsed.
    """
    raw: Any = weights
    if isinstance(raw, pd.DataFrame):
        if raw.shape[1] != 1:
            raise RiskError(f"weights must contain one column; got {raw.shape[1]}")
        raw = raw.iloc[:, 0]
    if isinstance(raw, pd.Series):
        if raw.dtype == bool:
            raise RiskError("weights must be numeric, not boolean")
        if getattr(raw.dtype, "kind", "O") in "iuf":
            values = raw.to_numpy(dtype="float64", copy=True)
        else:
            values = np.array(
                [_real_to_float(item, "weights") for item in raw.tolist()],
                dtype="float64",
            )
    elif isinstance(raw, np.ndarray):
        if raw.ndim != 1:
            raise RiskError(f"weights must be one-dimensional; got shape {raw.shape}")
        if raw.dtype == bool:
            raise RiskError("weights must be numeric, not boolean")
        if raw.dtype.kind in "iuf":
            values = raw.astype("float64", copy=True)
        elif raw.dtype.kind == "O":
            values = np.array(
                [_real_to_float(item, "weights") for item in raw.tolist()],
                dtype="float64",
            )
        else:
            raise RiskError("weights must be numeric")
    elif isinstance(raw, (str, bytes, Mapping, set, frozenset)) or not isinstance(
        raw, Sequence
    ):
        raise RiskError("weights must be a one-dimensional numeric sequence")
    else:
        values = np.array(
            [_real_to_float(item, "weights") for item in raw], dtype="float64"
        )
    values = np.asarray(values, dtype="float64").reshape(-1)
    if values.size == 0:
        raise RiskError("weights must not be empty")
    if not np.all(np.isfinite(values)):
        raise RiskError("weights contains non-finite values")
    return values


def _as_1d(values: Any, name: str = "values") -> np.ndarray:
    if isinstance(values, pd.DataFrame):
        if values.shape[1] != 1:
            raise RiskError(f"{name} must contain one column; got {values.shape[1]}")
        values = values.iloc[:, 0]
    if isinstance(values, pd.Series):
        values = values.to_numpy(dtype="float64", copy=True)
    else:
        try:
            values = np.asarray(values, dtype="float64")
        except (TypeError, ValueError) as exc:
            raise RiskError(f"{name} must be numeric") from exc
        if values.ndim != 1:
            raise RiskError(f"{name} must be one-dimensional; got shape {values.shape}")
    values = np.asarray(values, dtype="float64").reshape(-1)
    if values.size == 0:
        raise RiskError(f"{name} must not be empty")
    if not np.all(np.isfinite(values)):
        raise RiskError(f"{name} contains non-finite values")
    return values


def as_returns(values: Any, *, is_returns: bool = True) -> np.ndarray:
    """Return a 1-D array of simple returns.

    The default interpretation is returns. Use :func:`equity_to_returns` for a
    strictly positive equity index; callers should not have to guess which of
    two positive arrays they were given.
    """
    arr = _as_1d(values, "values")
    if is_returns is False:
        if np.any(arr <= 0):
            raise RiskError("equity must be positive")
        if arr.size < 2:
            return np.empty(0, dtype="float64")
        return np.diff(arr) / arr[:-1]
    return arr


def equity_to_returns(values: Any) -> np.ndarray:
    arr = _as_1d(values, "equity")
    if np.any(arr <= 0):
        raise RiskError("equity must be positive")
    return np.diff(np.concatenate(([1.0], arr / arr[0])))


def annualized_return(returns: Any, periods_per_year: int = 252, *, geometric: bool = True) -> float:
    rets = _as_1d(returns, "returns")
    if periods_per_year <= 0:
        raise RiskError("periods_per_year must be positive")
    if np.any(1.0 + rets <= 0.0):
        raise RiskError("returns must be greater than -1 for geometric compounding")
    if geometric:
        growth = float(np.prod(1.0 + rets)) ** (periods_per_year / rets.size) - 1.0
    else:
        growth = float(np.mean(rets)) * periods_per_year
    if not math.isfinite(growth):
        raise RiskError("annualized return is not finite")
    return growth


def annualized_volatility(returns: Any, periods_per_year: int = 252) -> float:
    rets = _as_1d(returns, "returns")
    if rets.size < 2:
        raise RiskError("at least two return observations are required")
    if periods_per_year <= 0:
        raise RiskError("periods_per_year must be positive")
    return float(np.std(rets, ddof=1) * math.sqrt(periods_per_year))


def sharpe_ratio(returns: Any, periods_per_year: int = 252, risk_free: float = 0.0) -> float:
    rets = _as_1d(returns, "returns")
    if rets.size < 2:
        return 0.0
    excess = rets - risk_free / periods_per_year
    sigma = float(np.std(excess, ddof=1))
    if sigma <= 0:
        return 0.0
    return float(np.mean(excess) / sigma * math.sqrt(periods_per_year))


def sortino_ratio(returns: Any, periods_per_year: int = 252, risk_free: float = 0.0) -> float:
    rets = _as_1d(returns, "returns")
    if rets.size < 2:
        return 0.0
    excess = rets - risk_free / periods_per_year
    downside = excess[excess < 0]
    if downside.size == 0:
        return 0.0
    denominator = float(np.sqrt(np.mean(downside**2)) * math.sqrt(periods_per_year))
    if denominator <= 0:
        return 0.0
    return float(np.mean(excess) * periods_per_year / denominator)


def max_drawdown(values: Any, *, is_returns: bool | None = None) -> float:
    """Maximum peak-to-trough decline as a positive fraction (0 when flat)."""
    arr = _as_1d(values, "values")
    if is_returns is True:
        equity = np.concatenate(([1.0], np.cumprod(1.0 + arr)))
    else:
        equity = arr
    if np.any(equity <= 0):
        return 1.0
    peak = np.maximum.accumulate(equity)
    drawdowns = equity / peak - 1.0
    return float(max(0.0, -np.min(drawdowns)))


def drawdown_series(values: Any, *, is_returns: bool | None = None) -> np.ndarray:
    """Return drawdown fractions; positive values are drawdowns."""
    arr = _as_1d(values, "values")
    if is_returns is True:
        equity = np.concatenate(([1.0], np.cumprod(1.0 + arr)))
    else:
        equity = arr
    if np.any(equity <= 0):
        equity = np.maximum(equity, np.finfo(float).tiny)
    peak = np.maximum.accumulate(equity)
    return np.maximum(0.0, 1.0 - equity / peak)


def recovery_factor(returns: Any, periods_per_year: int = 252, *, is_returns: bool | None = None) -> float:
    """Annualized return divided by maximum drawdown."""
    rets = _as_1d(returns, "returns")
    md = max_drawdown(rets, is_returns=True)
    if md <= 0:
        return 0.0
    return annualized_return(rets, periods_per_year) / md


def calmar_ratio(returns: Any, periods_per_year: int = 252, *, is_returns: bool | None = None) -> float:
    rets = _as_1d(returns, "returns")
    md = max_drawdown(rets, is_returns=True)
    if md <= 0:
        return 0.0
    return annualized_return(rets, periods_per_year) / md


def drawdown_duration(values: Any, *, is_returns: bool | None = None) -> dict[str, float | int | None]:
    """Current, maximum, and longest underwater duration in observations."""
    arr = _as_1d(values, "values")
    if is_returns is True:
        equity = np.concatenate(([1.0], np.cumprod(1.0 + arr)))
    else:
        equity = arr
    if np.any(equity <= 0):
        equity = np.maximum(equity, np.finfo(float).tiny)
    peak = np.maximum.accumulate(equity)
    under = equity < peak
    if under[-1]:
        current = 1
        index = len(under) - 2
        while index >= 0 and under[index]:
            current += 1
            index -= 1
    else:
        current = 0
    best = 0
    start = None
    for index, flag in enumerate(under):
        if flag and start is None:
            start = index
        if not flag and start is not None:
            best = max(best, index - start)
            start = None
    if start is not None:
        best = max(best, len(under) - start)
    return {
        "current_duration": current,
        "max_duration": int(best),
        "longest_duration": int(best),
    }


@dataclass(frozen=True)
class RiskMetrics:
    """A compact risk report with mapping access for callers that expect dicts."""

    n_observations: int
    annualized_return: float
    annualized_volatility: float
    sharpe: float
    sortino: float
    max_drawdown: float
    recovery_factor: float
    calmar: float
    var_95: float
    expected_shortfall_95: float
    periods_per_year: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "n_observations": self.n_observations,
            "annualized_return": self.annualized_return,
            "annualized_volatility": self.annualized_volatility,
            "sharpe": self.sharpe,
            "sortino": self.sortino,
            "max_drawdown": self.max_drawdown,
            "recovery_factor": self.recovery_factor,
            "calmar": self.calmar,
            "var_95": self.var_95,
            "expected_shortfall_95": self.expected_shortfall_95,
            "periods_per_year": self.periods_per_year,
        }

    def __getitem__(self, key: str) -> Any:
        try:
            return getattr(self, key)
        except AttributeError as exc:
            raise KeyError(key) from exc

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


def risk_metrics(
    returns: Any,
    *,
    periods_per_year: int = 252,
    confidence: float = 0.95,
    is_returns: bool | None = None,
) -> RiskMetrics:
    rets = as_returns(returns, is_returns=False if is_returns is False else True)
    if rets.size < 2:
        raise RiskError("at least two return observations are required")
    return RiskMetrics(
        n_observations=int(rets.size),
        annualized_return=annualized_return(rets, periods_per_year),
        annualized_volatility=annualized_volatility(rets, periods_per_year),
        sharpe=sharpe_ratio(rets, periods_per_year),
        sortino=sortino_ratio(rets, periods_per_year),
        max_drawdown=max_drawdown(rets, is_returns=True),
        recovery_factor=recovery_factor(rets, periods_per_year),
        calmar=calmar_ratio(rets, periods_per_year),
        var_95=var_historical(rets, confidence),
        expected_shortfall_95=expected_shortfall(rets, confidence),
        periods_per_year=int(periods_per_year),
    )


def risk_report(
    returns: Any,
    *,
    periods_per_year: int = 252,
    confidence: float = 0.95,
    is_returns: bool | None = None,
) -> dict[str, Any]:
    metrics = risk_metrics(returns, periods_per_year=periods_per_year, confidence=confidence, is_returns=is_returns)
    report = metrics.to_dict()
    rets = as_returns(returns, is_returns=False if is_returns is False else True)
    report.update(
        {
            "drawdown_series": drawdown_series(rets, is_returns=True).tolist(),
            "drawdown_stats": drawdown_duration(rets, is_returns=True),
            "var_historical": report["var_95"],
            "expected_shortfall": report["expected_shortfall_95"],
            "confidence": confidence,
        }
    )
    return report


def var_historical(returns: Any, confidence: float = 0.95) -> float:
    """Historical VaR as a positive loss magnitude."""
    if not (0.0 < confidence < 1.0):
        raise RiskError("confidence must be in (0, 1)")
    rets = _as_1d(returns, "returns")
    if rets.size == 0:
        return 0.0
    return float(-np.quantile(rets, 1.0 - confidence))


def expected_shortfall(returns: Any, confidence: float = 0.95) -> float:
    """Historical expected shortfall / CVaR as a positive loss magnitude."""
    if not (0.0 < confidence < 1.0):
        raise RiskError("confidence must be in (0, 1)")
    rets = _as_1d(returns, "returns")
    if rets.size == 0:
        return 0.0
    tail = rets[rets <= np.quantile(rets, 1.0 - confidence)]
    return float(-np.mean(tail)) if tail.size else 0.0


# Common aliases used by risk APIs and documentation.
value_at_risk = var_historical
cvar_historical = expected_shortfall
conditional_value_at_risk = expected_shortfall
cvar = expected_shortfall
historical_var = var_historical
historical_expected_shortfall = expected_shortfall


@dataclass(frozen=True)
class LimitResult:
    """Result of an exposure-limit check.

    ``ok`` is true when no constraint is violated. ``violations`` is a tuple of
    dictionaries with a stable ``constraint`` key and the measured value.
    """

    ok: bool
    weights: np.ndarray
    gross: float
    net: float
    max_weight: float
    violations: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "weights": self.weights.tolist(),
            "gross": self.gross,
            "net": self.net,
            "max_weight": self.max_weight,
            "violations": list(self.violations),
        }

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


def check_exposure_limits(
    weights: Any,
    *,
    max_weight: float = 1.0,
    max_gross: float | None = None,
    max_net: float | None = None,
    allow_short: bool = False,
) -> LimitResult:
    allow_short = _strict_bool(allow_short, "allow_short")
    # Same weight/cap numeric policy as enforce_exposure_limits (N4):
    # bool/string weights in any container and bool/string/non-finite
    # caps raise RiskError instead of being coerced via
    # np.asarray(dtype=float) (["0.5", "0.5"] and [True, True] used to
    # report ok). Decimal/Fraction/NumPy numbers convert to float.
    # Gross overflow (e.g. [1e308, 1e308]) still reports gross=inf with
    # ok=False — fail-closed, not a silent pass.
    arr = _weights_to_array(weights)
    cap = _real_to_float(max_weight, "max_weight")
    if cap <= 0:
        raise RiskError("max_weight must be positive")
    gross_cap = None if max_gross is None else _real_to_float(max_gross, "max_gross")
    net_cap = None if max_net is None else _real_to_float(max_net, "max_net")
    gross = float(np.sum(np.abs(arr)))
    net = float(np.sum(arr))
    violations: list[dict[str, Any]] = []
    if np.any(arr > cap + 1e-12):
        violations.append(
            {"constraint": "max_weight", "limit": cap, "value": float(np.max(arr))}
        )
    if not allow_short and np.any(arr < -1e-12):
        violations.append(
            {"constraint": "allow_short", "limit": False, "value": float(np.min(arr))}
        )
    if gross_cap is not None and gross > gross_cap + 1e-12:
        violations.append({"constraint": "max_gross", "limit": gross_cap, "value": gross})
    if net_cap is not None and abs(net) > net_cap + 1e-12:
        violations.append({"constraint": "max_net", "limit": net_cap, "value": net})
    return LimitResult(
        ok=not violations,
        weights=arr.copy(),
        gross=gross,
        net=net,
        max_weight=cap,
        violations=tuple(violations),
    )


# Common singular names.
check_limits = check_exposure_limits
exposure_limit_check = check_exposure_limits
limit_check = check_exposure_limits


def enforce_exposure_limits(
    weights: Any,
    *,
    max_weight: float = 1.0,
    max_gross: float | None = None,
    allow_short: bool = False,
    cash_buffer: float = 0.0,
) -> np.ndarray:
    """Return weights satisfying the exposure caps (APEX-008 / A5).

    Caps-only semantics: the per-name cap is a hard bound that
    renormalization must never break. Magnitudes are scaled by a single
    water-filling factor ``lambda`` so each result is
    ``sign(w) * min(max_weight, lambda * |w|)`` — relative weights among
    uncapped names are preserved, capped names sit exactly at the cap.
    The gross target is ``min(1, max_gross) * (1 - cash_buffer)``. If the
    caps cannot absorb the target (e.g. ``n * max_weight < 1``, or too few
    non-zero names), the result sums to less than the target and the
    remainder is cash; the cap is never violated to reach full investment.
    Zero-weight names stay zero. Already-valid weights summing to the
    target are returned unchanged (idempotent).

    Invalid inputs fail closed with :class:`RiskError`: empty, non-numeric,
    multi-dimensional, NaN/inf, or all-zero weights; negative weights when
    ``allow_short`` is false (they are not silently clipped to zero);
    ``max_weight`` outside ``(0, 1]``; ``max_gross`` outside ``(0, 1]``;
    ``cash_buffer`` outside ``[0, 1)``. Booleans (in any container,
    including ``np.bool_`` and object-dtype arrays) and strings are not
    accepted as numbers, and ``allow_short`` must be exactly a ``bool`` —
    ``"false"``/``1`` are not opt-ins. ``Decimal``/``Fraction`` weights
    and caps are accepted by conversion to ``float`` with a finiteness
    check, consistently with order/fill fields. All-zero weights are an
    error, not a zero allocation, because they have no meaningful
    normalized target (pre-existing contract).

    Magnitudes are normalized by their maximum before water-filling, and
    the water-fill itself runs in exact rational arithmetic: in float,
    ``remaining / sum(magnitudes)`` overflows for subnormal weights
    (``1e-320``), the sum overflows for huge weights (``1e308``), and a
    float-normalized tiny weight underflows to zero beside a huge one,
    losing the allocation the cap redistribution should give it.
    """
    allow_short = _strict_bool(allow_short, "allow_short")
    cap = _real_to_float(max_weight, "max_weight")
    if not (0.0 < cap <= 1.0):
        raise RiskError("max_weight must be finite and in (0, 1]")
    gross_cap = None if max_gross is None else _real_to_float(max_gross, "max_gross")
    if gross_cap is not None and not (0.0 < gross_cap <= 1.0):
        raise RiskError("max_gross must be finite and in (0, 1]")
    buffer = _real_to_float(cash_buffer, "cash_buffer")
    if not (0.0 <= buffer < 1.0):
        raise RiskError("cash_buffer must be finite and in [0, 1)")
    arr = _weights_to_array(weights)
    if not allow_short and np.any(arr < 0.0):
        raise RiskError("negative weights require allow_short=True")
    magnitudes = np.abs(arr)
    max_magnitude = float(np.max(magnitudes))
    if max_magnitude <= 0.0:
        raise RiskError("weights have no gross exposure")
    target = (1.0 if gross_cap is None else gross_cap) * (1.0 - buffer)
    # Water-filling on max-normalized magnitudes in exact rational
    # arithmetic: find lambda with sum(min(cap, lambda * m)) == target,
    # or saturate every non-zero name at the cap (cash remainder).
    # Sorting descending, the capped names are a prefix; suffix sums are
    # built from the smallest magnitude up so a tiny tail beside a huge
    # name is preserved exactly instead of rounding away.
    cap_exact = Fraction(cap)
    target_exact = Fraction(target)
    max_exact = Fraction(max_magnitude)
    live = sorted(
        (index for index, magnitude in enumerate(magnitudes) if magnitude > 0.0),
        key=lambda index: magnitudes[index],
        reverse=True,
    )
    normalized = [Fraction(float(magnitudes[index])) / max_exact for index in live]
    suffix = [Fraction(0)] * (len(live) + 1)
    for position in range(len(live) - 1, -1, -1):
        suffix[position] = suffix[position + 1] + normalized[position]
    capped = 0
    scale = Fraction(0)
    while capped < len(live):
        remaining = target_exact - capped * cap_exact
        if remaining <= 0:
            break
        scale = remaining / suffix[capped]
        if scale * normalized[capped] <= cap_exact:
            break
        capped += 1
    result = np.zeros_like(magnitudes)
    for position, index in enumerate(live):
        allocation = cap_exact if position < capped else scale * normalized[position]
        # Allocation is <= cap <= 1, so float conversion cannot overflow;
        # a proportional allocation below the subnormal floor converts
        # to 0.0, which is the float64 representation limit.
        result[index] = float(allocation)
    # Guard against float dust pushing a capped name a hair over the cap
    # or the gross a hair over the target.
    result = np.minimum(result, cap)
    while float(np.sum(result)) > target:
        reduced = np.nextafter(result, 0.0)
        if np.array_equal(reduced, result):
            break
        result = reduced
    return np.sign(arr) * result


def correlation_matrix(returns: Any, *, periods_per_year: int = 252) -> pd.DataFrame:
    frame = _as_returns_matrix(returns)
    if frame.shape[1] < 2:
        raise RiskError("at least two asset return columns are required")
    corr = frame.corr()
    return corr.fillna(0.0).astype(float)


def _as_returns_matrix(values: Any) -> pd.DataFrame:
    if isinstance(values, pd.DataFrame):
        frame = values.astype(float)
    else:
        arr = np.asarray(values, dtype="float64")
        if arr.ndim == 1:
            arr = arr.reshape(-1, 1)
        frame = pd.DataFrame(arr)
    if frame.shape[1] < 1 or frame.shape[0] < 2:
        raise RiskError("returns matrix must have at least two rows and one column")
    if not np.all(np.isfinite(frame.to_numpy(dtype="float64"))):
        raise RiskError("returns matrix contains non-finite values")
    return frame


@dataclass(frozen=True)
class CorrelationStressResult:
    baseline: pd.DataFrame
    min_correlation: float
    max_correlation: float
    average_correlation: float
    largest_eigenvalue: float
    smallest_eigenvalue: float
    scenarios: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "min_correlation": self.min_correlation,
            "max_correlation": self.max_correlation,
            "average_correlation": self.average_correlation,
            "largest_eigenvalue": self.largest_eigenvalue,
            "smallest_eigenvalue": self.smallest_eigenvalue,
            "scenarios": [dict(item) for item in self.scenarios],
            "baseline": self.baseline.to_dict(),
        }

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)


def correlation_stress(returns: Any, *, scenarios: Mapping[str, float] | None = None) -> CorrelationStressResult:
    """Stress a correlation matrix toward perfect correlation or independence.

    Scenarios map a label to a target average pairwise correlation. The baseline
    matrix is replaced by ``(1-rho) * baseline + rho * ones`` for each scenario,
    which preserves the asset ordering and makes the extreme case explicit.
    """
    frame = _as_returns_matrix(returns)
    if frame.shape[1] < 2:
        raise RiskError("at least two asset return columns are required")
    baseline = frame.corr().fillna(0.0).astype(float)
    eigenvalues = np.linalg.eigvalsh(baseline.to_numpy(dtype="float64"))
    min_corr = float(np.min(np.where(~np.eye(baseline.shape[0], dtype=bool), baseline.to_numpy(), np.inf)))
    max_corr = float(np.max(np.where(~np.eye(baseline.shape[0], dtype=bool), baseline.to_numpy(), -np.inf)))
    average = float(np.mean(baseline.to_numpy()[~np.eye(baseline.shape[0], dtype=bool)]))
    if scenarios is None:
        scenarios = {
            "diversification": 0.0,
            "baseline": float(np.mean(baseline.to_numpy()[~np.eye(baseline.shape[0], dtype=bool)])),
            "correlated": 0.75,
            "perfect_correlation": 1.0,
        }
    result_scenarios: list[dict[str, Any]] = []
    for label, target in scenarios.items():
        rho = float(target)
        if not (-1.0 <= rho <= 1.0):
            raise RiskError("correlation scenarios must be in [-1, 1]")
        stressed = (1.0 - rho) * baseline.to_numpy(dtype="float64") + rho * np.ones_like(
            baseline.to_numpy(dtype="float64")
        )
        stressed = (stressed + stressed.T) / 2.0
        # Force a valid correlation diagonal even for a single asset.
        np.fill_diagonal(stressed, 1.0)
        try:
            eig = np.linalg.eigvalsh(stressed)
            if float(np.min(eig)) <= 0:
                # Project back to the nearest valid matrix via eigenvalue clipping.
                eig_val, eig_vec = np.linalg.eigh(stressed)
                eig_val = np.maximum(eig_val, 1e-10)
                stressed = eig_vec @ np.diag(eig_val) @ eig_vec.T
                stressed = (stressed + stressed.T) / 2.0
                np.fill_diagonal(stressed, 1.0)
        except np.linalg.LinAlgError:
            stressed = np.full_like(baseline.to_numpy(dtype="float64"), rho)
            np.fill_diagonal(stressed, 1.0)
        result_scenarios.append(
            {
                "name": str(label),
                "target_correlation": rho,
                "average_correlation": float(np.mean(stressed[~np.eye(stressed.shape[0], dtype=bool)])),
                "min_correlation": float(np.min(stressed[~np.eye(stressed.shape[0], dtype=bool)])),
                "max_correlation": float(np.max(stressed[~np.eye(stressed.shape[0], dtype=bool)])),
                "matrix": stressed.tolist(),
            }
        )
    return CorrelationStressResult(
        baseline=baseline,
        min_correlation=min_corr,
        max_correlation=max_corr,
        average_correlation=average,
        largest_eigenvalue=float(np.max(eigenvalues)),
        smallest_eigenvalue=float(np.min(eigenvalues)),
        scenarios=tuple(result_scenarios),
    )


def regime_stress(
    returns: Any,
    regimes: Any,
    *,
    confidence: float = 0.95,
    periods_per_year: int = 252,
) -> dict[str, Any]:
    """Compute per-regime risk and return statistics.

    ``regimes`` may be a pandas Series/array aligned with returns, a DataFrame
    with one column, or a dictionary mapping labels to return vectors. The
    result includes pooled and per-regime summaries and the worst regime.
    """
    rets = _as_returns_matrix(returns)
    if rets.shape[1] != 1:
        raise RiskError("regime_stress expects a single return column")
    values = rets.iloc[:, 0].to_numpy(dtype="float64")
    if isinstance(regimes, pd.DataFrame):
        if regimes.shape[1] != 1:
            raise RiskError("regimes DataFrame must have one column")
        labels = regimes.iloc[:, 0].astype(str).to_numpy()
    elif isinstance(regimes, Mapping):
        labels = np.full(values.size, "", dtype=object)
        for label, vector in regimes.items():
            vector_arr = np.asarray(vector)
            if vector_arr.dtype == bool and vector_arr.size == values.size:
                labels[vector_arr] = str(label)
            elif vector_arr.size == 1:
                labels[:] = str(label)
            else:
                raise RiskError("regime dictionary values must be boolean masks or length-1 labels")
        labels[labels == ""] = "unassigned"
    else:
        labels = np.asarray(regimes)
        if labels.size != values.size:
            raise RiskError("regimes must align one-to-one with returns")
        labels = labels.astype(str)
    unique = sorted(set(str(label) for label in labels))
    if not unique:
        raise RiskError("regimes must not be empty")
    rows: list[dict[str, Any]] = []
    for label in unique:
        mask = labels == label
        segment = values[mask]
        if segment.size < 2:
            continue
        rows.append(
            {
                "regime": label,
                "n_observations": int(segment.size),
                "mean_return": float(np.mean(segment)),
                "annualized_return": annualized_return(segment, periods_per_year),
                "annualized_volatility": annualized_volatility(segment, periods_per_year),
                "sharpe": sharpe_ratio(segment, periods_per_year),
                "sortino": sortino_ratio(segment, periods_per_year),
                "max_drawdown": max_drawdown(segment, is_returns=True),
                "var_95": var_historical(segment, confidence),
                "expected_shortfall_95": expected_shortfall(segment, confidence),
            }
        )
    if not rows:
        raise RiskError("each regime must contain at least two observations")
    worst = min(rows, key=lambda item: item["mean_return"])
    return {
        "n_observations": int(values.size),
        "n_regimes": len(rows),
        "pooled": risk_metrics(values, periods_per_year=periods_per_year, confidence=confidence).to_dict(),
        "regimes": rows,
        "worst_regime": worst["regime"],
        "best_regime": max(rows, key=lambda item: item["mean_return"])["regime"],
    }


def stress_shock(returns: Any, shock: float) -> np.ndarray:
    """Apply a constant multiplicative shock to each return."""
    rets = _as_1d(returns, "returns")
    return rets + float(shock)


def scenario_stress(returns: Any, shocks: Mapping[str, float] | Sequence[float]) -> dict[str, Any]:
    if isinstance(shocks, Mapping):
        items = list(shocks.items())
    else:
        items = [(f"scenario_{index}", float(value)) for index, value in enumerate(shocks)]
    base = _as_1d(returns, "returns")
    result: dict[str, Any] = {"base": base.tolist()}
    for name, shock in items:
        shocked = base + float(shock)
        result[str(name)] = {
            "shock": float(shock),
            "mean_return": float(np.mean(shocked)),
            "volatility": float(np.std(shocked, ddof=1)) if shocked.size > 1 else 0.0,
            "var_95": var_historical(shocked, 0.95),
            "expected_shortfall_95": expected_shortfall(shocked, 0.95),
            "max_drawdown": max_drawdown(shocked, is_returns=True),
            "terminal_equity": float(np.prod(1.0 + shocked)),
        }
    return result


def drawdown_stop(equity: Any, drawdown_stop_level: float, *, is_returns: bool | None = None) -> dict[str, Any]:
    """Return whether an equity curve has breached a drawdown threshold."""
    arr = _as_1d(equity, "equity")
    if not (0.0 <= float(drawdown_stop_level) < 1.0):
        raise RiskError("drawdown_stop_level must be in [0, 1)")
    if is_returns is True:
        path = np.concatenate(([1.0], np.cumprod(1.0 + arr)))
    else:
        path = arr
    if np.any(path <= 0):
        return {"breached": True, "max_drawdown": 1.0, "peak": 0.0, "trough": 0.0}
    running_peak = np.maximum.accumulate(path)
    drawdowns = 1.0 - path / running_peak
    index = int(np.argmax(drawdowns))
    drawdown = float(drawdowns[index])
    return {
        "breached": drawdown >= float(drawdown_stop_level),
        "max_drawdown": drawdown,
        "peak": float(running_peak[index]),
        "trough": float(path[index]),
        "drawdown_stop_level": float(drawdown_stop_level),
    }


def _as_returns_matrix(returns: Any) -> pd.DataFrame:
    if isinstance(returns, pd.DataFrame):
        frame = returns.astype(float)
    else:
        arr = np.asarray(returns, dtype="float64")
        if arr.ndim == 1:
            arr = arr.reshape(-1, 1)
        frame = pd.DataFrame(arr)
    if frame.shape[1] < 1 or frame.shape[0] < 2:
        raise RiskError("returns matrix must have at least two rows and one column")
    if not np.all(np.isfinite(frame.to_numpy(dtype="float64"))):
        raise RiskError("returns matrix contains non-finite values")
    return frame


__all__ = [
    "CorrelationStressResult",
    "LimitResult",
    "RiskError",
    "RiskMetrics",
    "annualized_return",
    "annualized_volatility",
    "calmar_ratio",
    "check_exposure_limits",
    "check_limits",
    "cvar",
    "cvar_historical",
    "conditional_value_at_risk",
    "correlation_matrix",
    "correlation_stress",
    "drawdown_duration",
    "drawdown_series",
    "drawdown_stop",
    "enforce_exposure_limits",
    "exposure_limit_check",
    "expected_shortfall",
    "historical_expected_shortfall",
    "historical_var",
    "limit_check",
    "max_drawdown",
    "recovery_factor",
    "regime_stress",
    "risk_metrics",
    "risk_report",
    "scenario_stress",
    "sharpe_ratio",
    "sortino_ratio",
    "stress_shock",
    "value_at_risk",
    "var_historical",
]
