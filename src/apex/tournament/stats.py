"""Statistical validation primitives for the APEX research tournament.

All routines are deliberately conservative: they report estimates and
uncertainty rather than declaring an edge.  Sharpness is per-bar unless a
function explicitly annualizes.
"""

from __future__ import annotations

import math
from itertools import combinations
from typing import Iterable, Mapping, Sequence

import numpy as np
from scipy.stats import norm


def _as_float_array(values: Iterable[float] | np.ndarray) -> np.ndarray:
    """Coerce to float and reject non-finite values.

    Silently dropping NaN/Inf observations changes every downstream statistic
    and hides failed runs.  Callers that need a different policy must filter
    explicitly before calling this module.
    """
    array = np.asarray(
        list(values) if not isinstance(values, np.ndarray) else values, dtype=float
    )
    if not np.isfinite(array).all():
        raise ValueError("statistics input contains non-finite values")
    return array


def summarize(
    returns: Sequence[float] | np.ndarray,
    *,
    periods_per_year: int = 8760,
    initial_equity: float = 1.0,
) -> dict[str, float]:
    """Summarize a bar return series.

    ``max_drawdown`` is negative, ``cvar_95`` is the mean of the worst 5% of
    bars, and Sharpe is annualized with the supplied period count.
    """
    returns = _as_float_array(returns)
    if returns.size == 0:
        return {
            "bars": 0.0,
            "total_return": 0.0,
            "cagr": 0.0,
            "annualized_volatility": 0.0,
            "sharpe": 0.0,
            "max_drawdown": 0.0,
            "skewness": 0.0,
            "kurtosis": 0.0,
            "cvar_95": 0.0,
            "worst_bar": 0.0,
            "best_bar": 0.0,
        }
    equity = initial_equity * np.cumprod(1.0 + returns)
    total_return = float(equity[-1] / initial_equity - 1.0)
    years = max(returns.size / float(periods_per_year), 1.0 / periods_per_year)
    cagr = float(equity[-1] ** (1.0 / years) - 1.0) if equity[-1] > 0 else -1.0
    std = float(np.std(returns, ddof=1)) if returns.size > 1 else 0.0
    mean = float(np.mean(returns))
    sharpe = float(mean / std * math.sqrt(periods_per_year)) if std > 0 else 0.0
    running_peak = np.maximum.accumulate(equity)
    drawdown = equity / running_peak - 1.0
    max_drawdown = float(np.min(drawdown))
    skew = float(np.mean(((returns - mean) / std) ** 3)) if std > 0 else 0.0
    kurtosis = float(np.mean(((returns - mean) / std) ** 4)) if std > 0 else 0.0
    tail_count = max(1, int(math.ceil(0.05 * returns.size)))
    tail = np.sort(returns)[:tail_count]
    return {
        "bars": float(returns.size),
        "total_return": total_return,
        "cagr": cagr,
        "annualized_volatility": float(std * math.sqrt(periods_per_year)),
        "sharpe": sharpe,
        "max_drawdown": max_drawdown,
        "skewness": skew,
        "kurtosis": kurtosis,
        "cvar_95": float(np.mean(tail)),
        "worst_bar": float(np.min(returns)),
        "best_bar": float(np.max(returns)),
    }


def bootstrap_sharpe_ci(
    returns: Sequence[float] | np.ndarray,
    *,
    periods_per_year: int = 8760,
    n_boot: int = 1000,
    block: int = 24,
    alpha: float = 0.05,
    seed: int = 20261204,
) -> dict[str, float | bool]:
    """Dependence-aware circular block bootstrap for the Sharpe ratio.

    Block length is a policy input, not a fitted parameter.  The reported
    interval is a percentile interval; it describes sampling variability, not
    model uncertainty or future market conditions.
    """
    values = _as_float_array(returns)
    if values.size < max(30, int(block) * 2) or n_boot < 100:
        return {
            "sharpe": 0.0,
            "ci_low": 0.0,
            "ci_high": 0.0,
            "p_positive": 0.0,
            "block": float(block),
            "n_boot": 0.0,
            "evaluated": False,
        }
    rng = np.random.default_rng(seed)
    block = max(1, int(block))
    n_blocks = int(math.ceil(values.size / block))
    starts = rng.integers(0, values.size, size=(n_boot, n_blocks))
    offsets = np.arange(block, dtype=np.int64)[None, None, :]
    indices = (starts[:, :, None] + offsets) % values.size
    indices = indices.reshape(n_boot, -1)[:, : values.size]
    samples = values[indices]
    means = np.mean(samples, axis=1)
    stds = np.std(samples, axis=1, ddof=1)
    valid = stds > 0
    sharpes = np.divide(
        means,
        stds,
        out=np.zeros_like(means),
        where=valid,
    ) * math.sqrt(periods_per_year)
    sharpes = sharpes[valid]
    if sharpes.size < 100:
        return {
            "sharpe": 0.0,
            "ci_low": 0.0,
            "ci_high": 0.0,
            "p_positive": 0.0,
            "block": float(block),
            "n_boot": float(sharpes.size),
            "evaluated": False,
        }
    low, high = np.quantile(sharpes, [alpha / 2.0, 1.0 - alpha / 2.0])
    return {
        "sharpe": float(np.mean(sharpes)),
        "ci_low": float(low),
        "ci_high": float(high),
        "p_positive": float(np.mean(sharpes > 0.0)),
        "block": float(block),
        "n_boot": float(sharpes.size),
        "evaluated": True,
    }


def deflated_sharpe_ratio(
    observed_sharpe: float,
    *,
    n_observations: int,
    n_trials: int,
    skew: float,
    kurtosis: float,
    sr_variance: float | None = None,
) -> dict[str, float]:
    """Bailey & Lopez de Prado Deflated Sharpe Ratio.

    ``observed_sharpe`` is per-bar.  ``kurtosis`` is raw (non-excess) fourth
    central moment.  ``n_trials`` must include every configuration that could
    have been selected; passing a smaller count is an anti-conservative error.

    The expected maximum uses the Lo (2002) / Bailey & Lopez de Prado (2014)
    construction with the variance of the Sharpe-ratio estimator and the
    Euler-Mascheroni correction.  ``sr_variance`` overrides the moment-based
    estimator when supplied; when it is absent the estimator is derived from
    the observed moments, so the statistic is variance-aware by default.  This
    mirrors :func:`apex.validation.deflated_sharpe_ratio`.
    """
    if n_observations < 30 or n_trials < 1:
        return {
            "dsr": 0.0,
            "z": -math.inf,
            "p_value": 1.0,
            "n_trials": float(n_trials),
            "n_observations": float(n_observations),
            "sr_variance": 0.0,
            "sr_variance_assumed": True,
            "evaluated": False,
        }

    sr = float(observed_sharpe)
    skew = float(skew)
    kurtosis = float(kurtosis)
    adjustment = 1.0 - skew * sr + (kurtosis - 1.0) / 4.0 * sr * sr
    denominator = math.sqrt(max(adjustment, 1e-12))

    if sr_variance is None or not math.isfinite(float(sr_variance)) or float(sr_variance) <= 0:
        # Lo (2002) variance of the Sharpe-ratio estimator from the observed
        # moments.  This is the scale the expected maximum must use; the
        # previous unit-variance/ignored-argument behavior is gone.
        variance = max(adjustment / max(n_observations - 1, 1), 0.0)
        variance_assumed = True
    else:
        variance = max(float(sr_variance), 0.0)
        variance_assumed = False

    if n_trials == 1:
        expected_max = 0.0
    else:
        # E[max] of N standard normals scaled by sqrt(Var(SR)), with the
        # Euler-Mascheroni correction (Lo 2002; Bailey & Lopez de Prado 2014).
        euler_gamma = 0.5772156649015329
        z1 = norm.ppf(1.0 - 1.0 / float(n_trials))
        z2 = norm.ppf(1.0 - 1.0 / (float(n_trials) * math.e))
        expected_max = math.sqrt(variance) * ((1.0 - euler_gamma) * z1 + euler_gamma * z2)

    if denominator <= 1e-15:
        z = 0.0 if sr <= expected_max else math.inf
    else:
        z = (sr - expected_max) * math.sqrt(max(n_observations - 1, 1)) / denominator

    if math.isinf(z):
        dsr = 1.0 if z > 0 else 0.0
    elif math.isnan(z):
        dsr = 0.0
    else:
        dsr = float(norm.cdf(z))

    return {
        "dsr": dsr,
        "z": float(z),
        "p_value": float(1.0 - dsr),
        "n_trials": float(n_trials),
        "n_observations": float(n_observations),
        "sr_variance": float(variance),
        "sr_variance_assumed": bool(variance_assumed),
        "evaluated": True,
    }


def _holm_adjust(p_values: Sequence[float]) -> list[float]:
    values = np.asarray(p_values, dtype=float)
    if values.size == 0:
        return []
    order = np.argsort(values)
    adjusted = np.empty_like(values)
    running = 0.0
    for rank, index in enumerate(order):
        candidate = min(1.0, (values.size - rank) * values[index])
        running = max(running, candidate)
        adjusted[index] = running
    return [float(x) for x in adjusted]


def _bh_adjust(p_values: Sequence[float]) -> list[float]:
    values = np.asarray(p_values, dtype=float)
    if values.size == 0:
        return []
    order = np.argsort(values)
    adjusted = np.empty_like(values)
    running = 1.0
    for rank in range(values.size - 1, -1, -1):
        index = order[rank]
        candidate = min(1.0, values[index] * values.size / (rank + 1))
        running = min(running, candidate)
        adjusted[index] = running
    return [float(x) for x in adjusted]


def multiple_testing(
    fold_sharpes: Mapping[str, Sequence[float]],
    *,
    alpha: float = 0.05,
    min_folds: int = 3,
) -> dict[str, object]:
    """One-sided Holm and Benjamini-Hochberg adjustment across candidates.

    Each value is a per-fold Sharpe; the test is whether the mean fold Sharpe is
    greater than zero.  With few folds this is a screening aid, not proof.
    """
    names = list(fold_sharpes)
    raw: list[float] = []
    valid_names: list[str] = []
    not_evaluated: list[str] = []
    for name in names:
        values = np.asarray(list(fold_sharpes.get(name, [])), dtype=float)
        values = values[np.isfinite(values)]
        if values.size < min_folds or np.std(values, ddof=1) <= 0:
            raw.append(1.0)
            valid_names.append(name)
            not_evaluated.append(name)
            continue
        standard_error = float(np.std(values, ddof=1) / math.sqrt(values.size))
        statistic = float(np.mean(values)) / standard_error if standard_error > 0 else 0.0
        raw.append(float(1.0 - norm.cdf(statistic)))
        valid_names.append(name)
    holm = _holm_adjust(raw)
    bh = _bh_adjust(raw)
    rejected = [
        name
        for name, p, q in zip(valid_names, holm, bh)
        if p <= alpha and q <= alpha
    ]
    return {
        "method": "one-sided t across folds; Holm and Benjamini-Hochberg",
        "alpha": float(alpha),
        "p_values": {name: float(p) for name, p in zip(valid_names, raw)},
        "holm_p": {name: float(p) for name, p in zip(valid_names, holm)},
        "bh_q": {name: float(p) for name, p in zip(valid_names, bh)},
        "rejected_holm_bh": rejected,
        "not_evaluated": not_evaluated,
        "n_tests": float(len(valid_names)),
        "evaluated": not not_evaluated,
    }


def probability_of_backtest_overfitting(
    fold_sharpes: Mapping[str, Sequence[float]],
    *,
    n_groups: int = 4,
) -> dict[str, float | bool]:
    """Combinatorially Symmetric Cross-Validation probability of overfitting.

    Input is strategy id -> per-fold Sharpe.  The lowest-half combination is
    treated as in-sample and the held-out half as out-of-sample; PBO is the
    fraction of combinations where the best in-sample strategy ranks below the
    median out-of-sample.
    """
    names = list(fold_sharpes)
    if len(names) < 3:
        return {"pbo": 1.0, "combinations": 0, "evaluated": False, "reason": "fewer than 3 strategies"}
    matrix = np.asarray(
        [list(fold_sharpes.get(name, [])) for name in names], dtype=float
    )
    if matrix.ndim != 2 or matrix.shape[1] < 4:
        return {"pbo": 1.0, "combinations": 0, "evaluated": False, "reason": "fewer than 4 folds"}
    n_groups = max(2, min(int(n_groups), matrix.shape[1]))
    if n_groups % 2 != 0:
        n_groups -= 1
    if n_groups < 2:
        return {"pbo": 1.0, "combinations": 0, "evaluated": False, "reason": "cannot split folds"}
    groups = np.array_split(np.arange(matrix.shape[1]), n_groups)
    combinations_count = 0
    pbo_count = 0
    for in_sample_groups in combinations(range(n_groups), n_groups // 2):
        in_sample = np.concatenate([groups[i] for i in in_sample_groups])
        out_sample = np.concatenate([groups[i] for i in range(n_groups) if i not in in_sample_groups])
        if in_sample.size < 2 or out_sample.size < 2:
            continue
        in_sharpe = np.nanmean(matrix[:, in_sample], axis=1)
        out_sharpe = np.nanmean(matrix[:, out_sample], axis=1)
        valid = np.isfinite(in_sharpe) & np.isfinite(out_sharpe)
        if not np.any(valid):
            continue
        in_sharpe = np.where(valid, in_sharpe, -np.inf)
        out_sharpe = np.where(valid, out_sharpe, -np.inf)
        best = int(np.argmax(in_sharpe))
        out_valid = out_sharpe[np.isfinite(out_sharpe)]
        if out_valid.size == 0:
            continue
        rank = float(np.sum(out_sharpe < out_sharpe[best]) + 0.5 * np.sum(out_sharpe == out_sharpe[best]))
        median_rank = (out_valid.size - 1) / 2.0
        pbo_count += int(rank <= median_rank)
        combinations_count += 1
    if combinations_count == 0:
        return {"pbo": 1.0, "combinations": 0, "evaluated": False, "reason": "no valid combinations"}
    return {
        "pbo": float(pbo_count / combinations_count),
        "combinations": int(combinations_count),
        "evaluated": True,
    }


def regime_metrics(
    returns: Sequence[float] | np.ndarray,
    *,
    timestamps: Sequence[int] | np.ndarray,
    close: np.ndarray | None = None,
    window: int = 24,
    min_bars: int = 40,
) -> dict[str, object]:
    """Split a return path by realized volatility and summarize both regimes.

    ``close`` is the equal-weighted close path used only to derive the regime
    split; returns are the strategy portfolio returns.  The split is an
    ex-post descriptive split, not a trading signal.
    """
    values = _as_float_array(returns)
    if values.size < 2 * min_bars:
        return {
            "evaluated": False,
            "reason": f"fewer than {2 * min_bars} bars",
            "regimes": [],
        }
    if close is None:
        close = np.cumprod(1.0 + values)
    close = np.asarray(close, dtype=float)
    returns_series = np.asarray(values, dtype=float)
    rolling = pd_series_std(returns_series, window)
    valid_vol = rolling[np.isfinite(rolling)]
    if valid_vol.size < min_bars:
        return {"evaluated": False, "reason": "insufficient volatility history", "regimes": []}
    split = float(np.median(valid_vol))
    regime_values: list[dict[str, float]] = []
    for label, mask in (
        ("low_volatility", rolling <= split),
        ("high_volatility", rolling > split),
    ):
        selected = values[mask]
        if selected.size < min_bars:
            continue
        summary = summarize(selected)
        summary["bars"] = float(selected.size)
        summary["regime"] = label
        regime_values.append(summary)
    if len(regime_values) != 2:
        return {
            "evaluated": False,
            "reason": "one regime has too few bars",
            "regimes": regime_values,
            "split_volatility": split,
        }
    low, high = regime_values
    return {
        "evaluated": True,
        "split_volatility": split,
        "regimes": regime_values,
        "spread_sharpe": float(high["sharpe"] - low["sharpe"]),
        "min_regime_total_return": float(min(low["total_return"], high["total_return"])),
    }


def pd_series_std(values: np.ndarray, window: int) -> np.ndarray:
    """Rolling sample standard deviation without requiring a pandas import."""
    values = np.asarray(values, dtype=float)
    if values.size < window:
        return np.full(values.size, np.nan)
    result = np.full(values.size, np.nan)
    for index in range(window - 1, values.size):
        window_values = values[index - window + 1 : index + 1]
        result[index] = float(np.std(window_values, ddof=1))
    return result