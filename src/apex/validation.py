"""Statistical validation primitives.

The functions here are deliberately small and dependency-light.  They implement
the statistical machinery used by APEX research and are independent of the
backtest execution engine, so they can be unit tested without market data.

Conventions
-----------
* A "return" is a period return (not an equity curve).
* VaR / expected shortfall are returned as positive loss magnitudes.
* Sharpe ratios are per-period unless the caller annualizes explicitly.
* Probabilities returned by correction helpers are in [0, 1].
"""

from __future__ import annotations

import math
import random
import warnings
from dataclasses import dataclass
from itertools import combinations
from typing import Any, Callable, Iterable, Sequence

import numpy as np
import pandas as pd

try:  # SciPy is available in the research environment but is not required.
    from scipy.stats import norm as _scipy_norm
except Exception:  # pragma: no cover - fallback keeps the library usable
    _scipy_norm = None


# ---------------------------------------------------------------------------
# Small numeric helpers
# ---------------------------------------------------------------------------


def _as_1d_float(values: Any, *, name: str = "values") -> np.ndarray:
    if values is None:
        raise ValueError(f"{name} must not be None")
    if isinstance(values, pd.Series):
        values = values.to_numpy(dtype="float64", na_value=np.nan)
    elif isinstance(values, pd.DataFrame):
        if values.shape[1] != 1:
            raise ValueError(f"{name} must be one-dimensional")
        values = values.iloc[:, 0].to_numpy(dtype="float64", na_value=np.nan)
    else:
        values = np.asarray(values, dtype="float64")
    if values.ndim == 0:
        values = values.reshape(1)
    if values.ndim != 1:
        raise ValueError(f"{name} must be one-dimensional")
    return values


def _clean(values: Any, *, name: str = "values") -> np.ndarray:
    array = _as_1d_float(values, name=name)
    array = array[np.isfinite(array)]
    if array.size == 0:
        raise ValueError(f"{name} must contain at least one finite value")
    return array


def _normal_cdf(value: float) -> float:
    if _scipy_norm is not None:
        return float(_scipy_norm.cdf(value))
    return 0.5 * (1.0 + math.erf(value / math.sqrt(2.0)))


def _normal_ppf(probability: float) -> float:
    if not (0.0 < probability < 1.0):
        raise ValueError("probability must be in (0, 1)")
    if _scipy_norm is not None:
        return float(_scipy_norm.ppf(probability))
    from statistics import NormalDist

    return float(NormalDist().inv_cdf(probability))


def _sample_statistic(values: np.ndarray, stat: str | Callable[[np.ndarray], float]) -> float:
    if callable(stat):
        return float(stat(values))
    key = str(stat).lower()
    if key in {"mean", "mean_return", "average"}:
        return float(np.mean(values))
    if key in {"median", "median_return"}:
        return float(np.median(values))
    if key in {"std", "standard_deviation"}:
        return float(np.std(values, ddof=1))
    if key in {"sharpe", "sharpe_ratio", "information_ratio"}:
        std = float(np.std(values, ddof=1))
        return 0.0 if std <= 0 else float(np.mean(values) / std)
    if key in {"sortino", "downside_deviation"}:
        downside = values[values < 0]
        if downside.size < 2:
            return 0.0
        denom = float(np.std(downside, ddof=1))
        return 0.0 if denom <= 0 else float(np.mean(values) / denom)
    if key in {"skew", "skewness"}:
        if values.size < 3:
            return 0.0
        return float(pd.Series(values).skew())
    if key in {"kurt", "kurtosis", "excess_kurtosis"}:
        if values.size < 4:
            return 0.0
        return float(pd.Series(values).kurt())
    if key in {"max", "maximum"}:
        return float(np.max(values))
    if key in {"min", "minimum"}:
        return float(np.min(values))
    raise ValueError(f"unknown bootstrap statistic: {stat!r}")


# ---------------------------------------------------------------------------
# Sharpe / performance statistics
# ---------------------------------------------------------------------------


def sharpe_ratio(
    returns: Any,
    periods_per_year: float = 252.0,
    *,
    annualize: bool = True,
) -> float:
    """Annualized Sharpe ratio of period returns.

    ``annualize=False`` returns the per-period mean/std ratio.  A zero
    denominator yields 0.0 rather than an exception, matching the rest of the
    codebase's defensive conventions.
    """
    if periods_per_year <= 0 or not math.isfinite(float(periods_per_year)):
        raise ValueError("periods_per_year must be positive and finite")
    values = _clean(returns)
    if values.size < 2:
        return 0.0
    std = float(np.std(values, ddof=1))
    if std <= 0.0:
        return 0.0
    ratio = float(np.mean(values) / std)
    return ratio * math.sqrt(float(periods_per_year)) if annualize else ratio


def sortino_ratio(
    returns: Any,
    periods_per_year: float = 252.0,
    *,
    annualize: bool = True,
) -> float:
    """Annualized Sortino ratio using the negative-return standard deviation."""
    if periods_per_year <= 0 or not math.isfinite(float(periods_per_year)):
        raise ValueError("periods_per_year must be positive and finite")
    values = _clean(returns)
    downside = values[values < 0.0]
    if downside.size < 2:
        return 0.0
    denominator = float(np.std(downside, ddof=1))
    if denominator <= 0.0:
        return 0.0
    ratio = float(np.mean(values) / denominator)
    return ratio * math.sqrt(float(periods_per_year)) if annualize else ratio


def drawdown_series(
    values: Any,
    *,
    is_returns: bool = False,
) -> np.ndarray:
    """Return underwater drawdown as a fraction of the running peak.

    Pass ``is_returns=True`` for period returns; the equity curve is formed by
    compounding ``1 + returns``.  Otherwise ``values`` is treated as an equity
    or wealth curve.
    """
    array = _as_1d_float(values)
    if array.size == 0:
        return np.array([], dtype="float64")
    if is_returns:
        if np.any(array <= -1.0):
            raise ValueError("returns must be greater than -100%")
        wealth = np.cumprod(1.0 + array)
    else:
        wealth = array
    if np.any(wealth <= 0.0):
        raise ValueError("equity values must be strictly positive")
    peak = np.maximum.accumulate(wealth)
    return wealth / peak - 1.0


def max_drawdown(
    values: Any,
    *,
    is_returns: bool | None = None,
) -> float:
    """Maximum drawdown magnitude (positive number).

    ``is_returns`` defaults to ``False`` for an equity/wealth curve.  When the
    input contains non-positive values it is unambiguously a return series, so
    the caller does not have to guess.
    """
    array = _as_1d_float(values)
    if array.size == 0:
        return 0.0
    if is_returns is None:
        is_returns = bool(np.any(array <= 0.0))
    return float(-np.min(drawdown_series(array, is_returns=is_returns)))


def recovery_factor(
    values: Any,
    *,
    is_returns: bool = False,
) -> float:
    """Compound return divided by maximum drawdown."""
    array = _as_1d_float(values)
    if is_returns:
        wealth = np.cumprod(1.0 + array)
    else:
        wealth = array
    if wealth.size < 2 or wealth[-1] <= 0:
        return 0.0
    mdd = max_drawdown(wealth)
    if mdd <= 0.0:
        return 0.0
    return float(wealth[-1] / wealth[0] - 1.0) / mdd


# ---------------------------------------------------------------------------
# Deflated Sharpe Ratio (Bailey & López de Prado)
# ---------------------------------------------------------------------------


def deflated_sharpe_ratio(
    returns: Any,
    n_trials: int = 1,
    periods_per_year: float = 252.0,
    *,
    annualize: bool = False,
    return_probability: bool = True,
) -> float | tuple[float, float]:
    """Deflated Sharpe Ratio probability for a selected strategy.

    Parameters
    ----------
    returns:
        Per-period return observations for the selected strategy.
    n_trials:
        Number of independent trials (strategies/configs) that were tested.
        This is the number that enters the multiple-testing haircut; passing
        the number of *benchmarks* instead of trials understates the penalty.
    periods_per_year:
        Used only when ``annualize=True`` to annualize the observed SR before
        the deflation calculation.  Default is per-period, the standard
        formulation.
    return_probability:
        If false, return the deflated z-score instead of the probability.

    The formula is the standard DSR with the skewness/kurtosis correction and
    the expected maximum Sharpe ratio under the null of ``N`` zero-mean
    trials.  It does not require returns to be normally distributed.
    """
    values = _clean(returns)
    n_obs = int(values.size)
    if n_obs < 2:
        raise ValueError("at least two returns are required")
    if n_trials < 1:
        raise ValueError("n_trials must be >= 1")
    if periods_per_year <= 0 or not math.isfinite(float(periods_per_year)):
        raise ValueError("periods_per_year must be positive and finite")

    per_period_sr = float(np.mean(values) / np.std(values, ddof=1))
    if annualize:
        per_period_sr = per_period_sr / math.sqrt(float(periods_per_year))
    sr = per_period_sr

    skew = float(pd.Series(values).skew())
    if not math.isfinite(skew):
        skew = 0.0
    kurt = float(pd.Series(values).kurt())
    if not math.isfinite(kurt):
        kurt = 0.0
    # Excess kurtosis as used by the DSR formula.
    kurt4 = kurt + 3.0

    variance_of_sr = (
        (1.0 - skew * sr + 0.25 * (kurt4 - 1.0) * sr * sr)
        / float(n_obs - 1)
    )
    variance_of_sr = max(float(variance_of_sr), 0.0)
    denominator = math.sqrt(max(1.0 - skew * sr + 0.25 * (kurt4 - 1.0) * sr * sr, 1e-300))

    if n_trials == 1:
        expected_max = 0.0
    else:
        # E[max] of N standard normals, approximated by the widely used
        # Lo (2002) / Bailey-LdP formula with the Euler-Mascheroni constant.
        euler_gamma = 0.5772156649015329
        z1 = _normal_ppf(1.0 - 1.0 / float(n_trials))
        z2 = _normal_ppf(1.0 - 1.0 / (float(n_trials) * math.e))
        expected_max = math.sqrt(max(variance_of_sr, 0.0)) * (
            (1.0 - euler_gamma) * z1 + euler_gamma * z2
        )

    if denominator <= 1e-15:
        z_score = 0.0 if sr <= expected_max else math.inf
    else:
        z_score = (sr - expected_max) * math.sqrt(float(n_obs - 1)) / denominator
    probability = _normal_cdf(z_score)
    if return_probability:
        return float(min(1.0, max(0.0, probability)))
    return float(z_score)


def deflated_sharpe_ratio_zscore(
    returns: Any,
    n_trials: int = 1,
    periods_per_year: float = 252.0,
    *,
    annualize: bool = False,
) -> float:
    """Return the DSR z-score rather than its normal CDF value."""
    return float(
        deflated_sharpe_ratio(
            returns,
            n_trials=n_trials,
            periods_per_year=periods_per_year,
            annualize=annualize,
            return_probability=False,
        )
    )


def probability_of_backtest_overfitting(
    returns: Any,
    n_splits: int = 10,
    *,
    n_trials: int | None = None,
    embargo: int = 0,
    method: str = "cs_cv",
) -> float:
    """Probability of Backtest Overfitting via Purged Walk-Forward CV.

    ``returns`` may be a 2-D matrix with one row per strategy and one column
    per period, or a 1-D series for a single strategy (returns 0.0 because a
    single strategy has no cross-sectional overfit probability).  The
    implementation uses purged, non-overlapping walk-forward folds and reports
    the fraction of folds in which the in-sample-best strategy finishes below
    the out-of-sample median.  Values near 0 indicate little overfitting;
    values near 1 indicate that selection is unstable.
    """
    if method.lower() not in {"cs_cv", "cscv", "combinatorial"}:
        raise ValueError("method must be 'cs_cv', 'cscv', or 'combinatorial'")
    array = np.asarray(returns, dtype="float64")
    if array.ndim == 1:
        array = array.reshape(1, -1)
    if array.ndim != 2:
        raise ValueError("returns must be a 1-D or 2-D array")
    array = array[:, np.isfinite(array).all(axis=0)]
    n_trials, n_obs = array.shape
    if n_trials < 2 or n_obs < 8:
        return 0.0
    n_splits = int(n_splits)
    if n_splits < 2 or n_splits > n_obs:
        raise ValueError("n_splits must be between 2 and the number of periods")
    if embargo < 0:
        raise ValueError("embargo must be >= 0")

    # Expanding-window walk-forward folds.  Reserve one block of periods so
    # the first fold always has a non-empty training set, and leave the final
    # block unused as a holdout.  The embargo truncates the end of the
    # training window so test observations cannot share a label window with
    # the most recent training observations.
    test_size = max(1, n_obs // (n_splits + 1))
    folds: list[tuple[np.ndarray, np.ndarray]] = []
    for fold in range(n_splits):
        test_start = (fold + 1) * test_size
        test_end = min(n_obs, test_start + test_size)
        train_end = max(0, test_start - int(embargo))
        train = np.arange(0, train_end, dtype=int)
        test = np.arange(test_start, test_end, dtype=int)
        if len(train) >= 2 and len(test) >= 2:
            folds.append((train, test))
    if not folds:
        return 0.0

    lambdas: list[float] = []
    for train, test in folds:
        train_perf = np.mean(array[:, train], axis=1)
        test_perf = np.mean(array[:, test], axis=1)
        best = int(np.argmax(train_perf))
        # PBO counts a fold as overfit when the selected strategy is below
        # the OOS median; ties count as half-overfit.
        median = float(np.median(test_perf))
        selected = float(test_perf[best])
        if selected < median:
            lambdas.append(1.0)
        elif selected == median:
            lambdas.append(0.5)
        else:
            lambdas.append(0.0)
    return float(np.mean(lambdas))


# ---------------------------------------------------------------------------
# Multiple testing corrections
# ---------------------------------------------------------------------------


def _pvalue_array(p_values: Any) -> np.ndarray:
    array = np.asarray(p_values, dtype="float64")
    if array.ndim == 0:
        array = array.reshape(1)
    if array.ndim != 1:
        raise ValueError("p_values must be one-dimensional")
    if np.any(~np.isfinite(array)) or np.any(array < 0.0) or np.any(array > 1.0):
        raise ValueError("p_values must be finite and in [0, 1]")
    return array


def bonferroni(p_values: Any, alpha: float = 0.05) -> np.ndarray:
    """Bonferroni-adjusted p-values."""
    if not (0.0 <= alpha <= 1.0):
        raise ValueError("alpha must be in [0, 1]")
    array = _pvalue_array(p_values)
    return np.minimum(1.0, array * array.size)


def holm_bonferroni(p_values: Any, alpha: float = 0.05) -> np.ndarray:
    """Holm-Bonferroni step-down adjusted p-values (family-wise error control)."""
    if not (0.0 <= alpha <= 1.0):
        raise ValueError("alpha must be in [0, 1]")
    array = _pvalue_array(p_values)
    n = array.size
    order = np.argsort(array, kind="mergesort")
    adjusted = np.empty(n, dtype="float64")
    running = 0.0
    for rank, index in enumerate(order):
        value = (n - rank) * float(array[index])
        running = max(running, value)
        adjusted[index] = min(1.0, running)
    return adjusted


def benjamini_hochberg(p_values: Any, alpha: float = 0.05) -> np.ndarray:
    """Benjamini-Hochberg FDR-adjusted p-values."""
    if not (0.0 <= alpha <= 1.0):
        raise ValueError("alpha must be in [0, 1]")
    array = _pvalue_array(p_values)
    n = array.size
    order = np.argsort(array, kind="mergesort")
    adjusted = np.empty(n, dtype="float64")
    running = 1.0
    for rank in range(n - 1, -1, -1):
        index = order[rank]
        value = (n / float(rank + 1)) * float(array[index])
        running = min(running, value)
        adjusted[index] = min(1.0, max(0.0, running))
    return adjusted


def fdr_bh(p_values: Any, alpha: float = 0.05) -> np.ndarray:
    """Alias for :func:`benjamini_hochberg`."""
    return benjamini_hochberg(p_values, alpha=alpha)


def multiple_testing_correction(
    p_values: Any,
    method: str = "holm",
    alpha: float = 0.05,
) -> dict[str, Any]:
    """Apply a multiple-testing correction and return decisions.

    Supported methods: ``holm``/``holm-bonferroni``, ``bonferroni``,
    ``bh``/``fdr_bh``/``benjamini-hochberg``.  The returned dictionary is the
    machine-readable result used by the report/API layer.
    """
    key = str(method).lower().replace("_", "-")
    array = _pvalue_array(p_values)
    if key in {"holm", "holm-bonferroni", "holmbonferroni"}:
        adjusted = holm_bonferroni(array, alpha=alpha)
    elif key in {"bonferroni", "bonf"}:
        adjusted = bonferroni(array, alpha=alpha)
    elif key in {"bh", "fdr-bh", "fdr_bh", "benjamini-hochberg", "benjamini_hochberg"}:
        adjusted = benjamini_hochberg(array, alpha=alpha)
    else:
        raise ValueError(f"unknown multiple-testing method: {method!r}")
    return {
        "method": key,
        "alpha": float(alpha),
        "p_values": array.tolist(),
        "adjusted_p_values": adjusted.tolist(),
        "rejected": np.asarray(adjusted <= float(alpha)).tolist(),
        "n_tests": int(array.size),
        "n_rejected": int(np.sum(adjusted <= float(alpha))),
    }


# ---------------------------------------------------------------------------
# Resampling confidence intervals
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BootstrapResult(tuple):
    """A tuple ``(lower, upper)`` with named fields and a key lookup.

    Inherits tuple behaviour so callers can unpack or index it normally, while
    still supporting ``result["lower"]`` for API/serialization convenience.
    """

    lower: float
    upper: float
    point_estimate: float
    alpha: float
    n_bootstraps: int
    method: str

    def __new__(
        cls,
        lower: float,
        upper: float,
        point_estimate: float,
        alpha: float,
        n_bootstraps: int,
        method: str,
    ) -> "BootstrapResult":
        return super().__new__(cls, (lower, upper, point_estimate, alpha, n_bootstraps, method))

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, str):
            return {
                "lower": self.lower,
                "upper": self.upper,
                "point_estimate": self.point_estimate,
                "alpha": self.alpha,
                "n_bootstraps": self.n_bootstraps,
                "method": self.method,
            }[key]
        return super().__getitem__(key)

    def as_dict(self) -> dict[str, Any]:
        return {
            "lower": self.lower,
            "upper": self.upper,
            "point_estimate": self.point_estimate,
            "alpha": self.alpha,
            "n_bootstraps": self.n_bootstraps,
            "method": self.method,
        }


def _stationary_indices(
    size: int,
    rng: np.random.Generator,
    expected_block: float,
) -> np.ndarray:
    """Generate a stationary bootstrap index sequence (Politis-Romano)."""
    expected_block = max(1.0, float(expected_block))
    p = 1.0 / expected_block
    result = np.empty(size, dtype=np.int64)
    result[0] = int(rng.integers(0, size))
    for index in range(1, size):
        if rng.random() < p:
            result[index] = int(rng.integers(0, size))
        else:
            result[index] = (result[index - 1] + 1) % size
    return result


def _block_indices(
    size: int,
    rng: np.random.Generator,
    block_length: int,
) -> np.ndarray:
    block_length = max(1, int(block_length))
    n_blocks = int(math.ceil(size / block_length))
    starts = rng.integers(0, size, size=n_blocks)
    offsets = np.arange(block_length)
    indices = (starts[:, None] + offsets[None, :]).reshape(-1) % size
    return indices[:size]


def bootstrap_confidence_interval(
    returns: Any,
    *,
    stat: str | Callable[[np.ndarray], float] = "mean",
    n_bootstraps: int = 1000,
    alpha: float = 0.05,
    method: str = "stationary",
    seed: int | None = None,
    block_length: int | None = None,
) -> BootstrapResult:
    """Dependence-aware bootstrap confidence interval for a return statistic.

    ``method`` may be ``"stationary"`` (Politis-Romano geometric blocks), the
    alias ``"circular"``, ``"iid"``/``"simple"``, or ``"moving"``.  The
    stationary bootstrap is the default because i.i.d. resampling is invalid
    for autocorrelated returns.
    """
    values = _clean(returns)
    if values.size < 2:
        raise ValueError("at least two returns are required")
    if n_bootstraps < 1:
        raise ValueError("n_bootstraps must be >= 1")
    if not (0.0 < alpha < 1.0):
        raise ValueError("alpha must be in (0, 1)")
    method_key = str(method).lower()
    if method_key in {"iid", "simple", "independent"}:
        method_key = "iid"
    elif method_key in {"stationary", "politis-romano", "politis_romano", "circular"}:
        method_key = "stationary"
    elif method_key in {"moving", "block"}:
        method_key = "moving"
    else:
        raise ValueError(f"unknown bootstrap method: {method!r}")

    rng = np.random.default_rng(seed)
    point = _sample_statistic(values, stat)
    estimates = np.empty(int(n_bootstraps), dtype="float64")
    if method_key == "iid":
        for index in range(int(n_bootstraps)):
            sample = values[rng.integers(0, values.size, size=values.size)]
            estimates[index] = _sample_statistic(sample, stat)
    else:
        if block_length is None:
            # Politis-Romano default: floor(n/4), but at least 2.
            block_length = max(2, int(math.floor(values.size / 4.0)))
        for index in range(int(n_bootstraps)):
            if method_key == "stationary":
                sample = values[_stationary_indices(values.size, rng, block_length)]
            else:
                sample = values[_block_indices(values.size, rng, block_length)]
            estimates[index] = _sample_statistic(sample, stat)
    estimates = estimates[np.isfinite(estimates)]
    if estimates.size == 0:
        raise RuntimeError("bootstrap produced no finite estimates")
    lower_q = 100.0 * (alpha / 2.0)
    upper_q = 100.0 * (1.0 - alpha / 2.0)
    lower, upper = np.percentile(estimates, [lower_q, upper_q])
    return BootstrapResult(
        lower=float(lower),
        upper=float(upper),
        point_estimate=float(point),
        alpha=float(alpha),
        n_bootstraps=int(n_bootstraps),
        method=method_key,
    )


def bootstrap_ci(
    returns: Any,
    *,
    stat: str | Callable[[np.ndarray], float] = "mean",
    n_bootstraps: int = 1000,
    alpha: float = 0.05,
    method: str = "stationary",
    seed: int | None = None,
    block_length: int | None = None,
) -> BootstrapResult:
    """Alias for :func:`bootstrap_confidence_interval`."""
    return bootstrap_confidence_interval(
        returns,
        stat=stat,
        n_bootstraps=n_bootstraps,
        alpha=alpha,
        method=method,
        seed=seed,
        block_length=block_length,
    )


def bootstrap_sharpe_confidence_interval(
    returns: Any,
    *,
    n_bootstraps: int = 1000,
    alpha: float = 0.05,
    method: str = "stationary",
    seed: int | None = None,
    block_length: int | None = None,
    periods_per_year: float = 252.0,
    annualize: bool = True,
) -> BootstrapResult:
    """Confidence interval for the Sharpe ratio, preserving serial dependence."""

    def _statistic(sample: np.ndarray) -> float:
        ratio = float(np.mean(sample) / np.std(sample, ddof=1)) if np.std(sample, ddof=1) > 0 else 0.0
        return ratio * math.sqrt(float(periods_per_year)) if annualize else ratio

    return bootstrap_confidence_interval(
        returns,
        stat=_statistic,
        n_bootstraps=n_bootstraps,
        alpha=alpha,
        method=method,
        seed=seed,
        block_length=block_length,
    )


# ---------------------------------------------------------------------------
# Splitting / nested validation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WalkForwardSplit(tuple):
    """A ``(train, test)`` integer-index pair with convenient attributes."""

    train: np.ndarray
    test: np.ndarray
    purge_bars: int = 0
    embargo_bars: int = 0

    def __new__(
        cls,
        train: Sequence[int] | np.ndarray,
        test: Sequence[int] | np.ndarray,
        *,
        purge_bars: int = 0,
        embargo_bars: int = 0,
    ) -> "WalkForwardSplit":
        train_array = np.asarray(train, dtype=np.int64)
        test_array = np.asarray(test, dtype=np.int64)
        return super().__new__(cls, (train_array, test_array))

    @property
    def indices(self) -> tuple[np.ndarray, np.ndarray]:
        return self[0], self[1]

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, str):
            if key in {"train", "test"}:
                return getattr(self, key)
            if key == "indices":
                return self.indices
            raise KeyError(key)
        return super().__getitem__(key)

    def to_dict(self) -> dict[str, Any]:
        return {
            "train": self.train.tolist(),
            "test": self.test.tolist(),
            "purge_bars": int(self.purge_bars),
            "embargo_bars": int(self.embargo_bars),
        }


def purged_walk_forward_splits(
    n_samples: int,
    n_folds: int = 5,
    *,
    embargo: int = 0,
    purge: int | None = None,
    min_train: int = 1,
    test_size: int | None = None,
) -> list[WalkForwardSplit]:
    """Expanding-window purged walk-forward splits.

    Training always ends before the test block starts with a gap of
    ``purge + embargo`` bars, so labels that span the boundary cannot leak
    across the split.  Test blocks partition the post-initial-train region.
    """
    n_samples = int(n_samples)
    if n_samples < 2:
        raise ValueError("n_samples must be at least 2")
    n_folds = int(n_folds)
    if n_folds < 1:
        raise ValueError("n_folds must be >= 1")
    if int(embargo) < 0:
        raise ValueError("embargo must be >= 0")
    gap = int(purge) if purge is not None else 0
    if gap < 0:
        raise ValueError("purge must be >= 0")
    if min_train < 1:
        raise ValueError("min_train must be >= 1")
    if test_size is not None and int(test_size) < 1:
        raise ValueError("test_size must be >= 1")

    if test_size is None:
        # Leave one block for an initial training seed and one for the final
        # test region; this produces non-degenerate folds without consuming
        # the entire sample for the first test.
        test_size = max(1, n_samples // (n_folds + 2))
    else:
        test_size = int(test_size)

    splits: list[WalkForwardSplit] = []
    for fold in range(n_folds):
        test_start = (fold + 1) * test_size
        if test_start >= n_samples:
            break
        test_end = min(n_samples, test_start + test_size)
        train_end = test_start - gap - int(embargo)
        if train_end < min_train:
            continue
        train = np.arange(0, train_end, dtype=np.int64)
        test = np.arange(test_start, test_end, dtype=np.int64)
        splits.append(
            WalkForwardSplit(
                train,
                test,
                purge_bars=gap,
                embargo_bars=int(embargo),
            )
        )
    if not splits:
        raise ValueError(
            "not enough observations for the requested walk-forward configuration"
        )
    return splits


def purged_walk_forward(*args: Any, **kwargs: Any) -> list[WalkForwardSplit]:
    """Backward-compatible alias for :func:`purged_walk_forward_splits`."""
    return purged_walk_forward_splits(*args, **kwargs)


def purged_split(
    n_samples: int,
    *,
    purge: int = 0,
    embargo: int = 0,
    test_start: int | None = None,
    test_end: int | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Return one purged train/test index pair with an explicit boundary gap."""
    if test_start is None:
        test_start = int(n_samples) * 2 // 3
    if test_end is None:
        test_end = int(n_samples)
    gap = int(purge) + int(embargo)
    train_end = int(test_start) - gap
    if train_end < 0:
        raise ValueError("purge/embargo leaves no training samples")
    train = np.arange(0, train_end, dtype=np.int64)
    test = np.arange(int(test_start), int(test_end), dtype=np.int64)
    if test.size == 0:
        raise ValueError("test range is empty")
    return train, test


def nested_cross_validation(
    X: Any,
    y: Any,
    model: Any,
    *,
    n_splits: int = 5,
    inner_folds: int = 3,
    random_state: int = 0,
    scoring: Callable[[Any, Any], float] | None = None,
) -> dict[str, Any]:
    """Nested cross-validation for a single estimator or a list of candidates.

    When ``model`` is a list/tuple, inner folds select the candidate with the
    best mean inner score; the selected candidate is refit on the outer train
    fold and evaluated once on the outer test fold.  This is the outer-loop
    estimate used for honest model-selection performance.
    """
    try:
        from sklearn.base import clone
        from sklearn.model_selection import KFold
    except Exception as exc:  # pragma: no cover - sklearn is optional
        raise RuntimeError("nested_cross_validation requires scikit-learn") from exc

    X_array = np.asarray(X)
    y_array = np.asarray(y)
    if X_array.ndim == 1:
        X_array = X_array.reshape(-1, 1)
    if X_array.shape[0] != y_array.shape[0]:
        raise ValueError("X and y must have the same number of rows")
    n_splits = int(n_splits)
    inner_folds = int(inner_folds)
    if n_splits < 2 or inner_folds < 2:
        raise ValueError("n_splits and inner_folds must both be >= 2")
    if n_splits > X_array.shape[0]:
        raise ValueError("n_splits cannot exceed the number of samples")

    candidates = list(model) if isinstance(model, (list, tuple)) else [model]
    if not candidates:
        raise ValueError("model must be an estimator or a non-empty list of estimators")
    candidates = [clone(candidate) for candidate in candidates]

    outer = KFold(n_splits=n_splits, shuffle=True, random_state=int(random_state))
    scores: list[float] = []
    selected: list[int] = []
    fold_details: list[dict[str, Any]] = []
    for fold_index, (train_idx, test_idx) in enumerate(outer.split(X_array)):
        inner = KFold(n_splits=inner_folds, shuffle=True, random_state=int(random_state) + fold_index)
        best_index = 0
        best_score = -math.inf
        inner_scores: list[float] = []
        for candidate_index, candidate in enumerate(candidates):
            values: list[float] = []
            for inner_train, inner_val in inner.split(X_array[train_idx]):
                estimator = clone(candidate)
                estimator.fit(X_array[train_idx][inner_train], y_array[train_idx][inner_train])
                prediction = estimator.predict(X_array[train_idx][inner_val])
                if scoring is None:
                    # Classifier/regression default: accuracy if labels are
                    # non-negative integers with few unique values, else R^2.
                    unique = np.unique(y_array[train_idx][inner_val])
                    if unique.size <= 10 and np.issubdtype(y_array.dtype, np.number):
                        score = float(np.mean(prediction == y_array[train_idx][inner_val]))
                    else:
                        score = float(np.corrcoef(prediction, y_array[train_idx][inner_val])[0, 1])
                else:
                    score = float(scoring(estimator, X_array[train_idx][inner_val], y_array[train_idx][inner_val]))
                if not math.isfinite(score):
                    score = -math.inf
                values.append(score)
            mean_score = float(np.mean(values)) if values else -math.inf
            if mean_score > best_score:
                best_score = mean_score
                best_index = candidate_index
        selected.append(best_index)
        estimator = clone(candidates[best_index])
        estimator.fit(X_array[train_idx], y_array[train_idx])
        prediction = estimator.predict(X_array[test_idx])
        if scoring is None:
            unique = np.unique(y_array[test_idx])
            if unique.size <= 10 and np.issubdtype(y_array.dtype, np.number):
                score = float(np.mean(prediction == y_array[test_idx]))
            else:
                score = float(np.corrcoef(prediction, y_array[test_idx])[0, 1])
        else:
            score = float(scoring(estimator, X_array[test_idx], y_array[test_idx]))
        scores.append(score)
        fold_details.append(
            {
                "fold": fold_index,
                "selected_model": best_index,
                "inner_score": best_score,
                "outer_score": score,
                "n_train": int(len(train_idx)),
                "n_test": int(len(test_idx)),
            }
        )
    return {
        "scores": scores,
        "mean_score": float(np.mean(scores)) if scores else 0.0,
        "std_score": float(np.std(scores, ddof=1)) if len(scores) > 1 else 0.0,
        "selected_models": selected,
        "folds": fold_details,
        "n_splits": n_splits,
        "inner_folds": inner_folds,
    }


__all__ = [
    "BootstrapResult",
    "WalkForwardSplit",
    "benjamini_hochberg",
    "bonferroni",
    "bootstrap_ci",
    "bootstrap_confidence_interval",
    "bootstrap_sharpe_confidence_interval",
    "deflated_sharpe_ratio",
    "deflated_sharpe_ratio_zscore",
    "drawdown_series",
    "fdr_bh",
    "holm_bonferroni",
    "max_drawdown",
    "multiple_testing_correction",
    "nested_cross_validation",
    "probability_of_backtest_overfitting",
    "purged_split",
    "purged_walk_forward",
    "purged_walk_forward_splits",
    "recovery_factor",
    "sharpe_ratio",
    "sortino_ratio",
]
