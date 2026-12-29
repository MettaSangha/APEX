"""Cost-aware, long-only evaluation for out-of-sample research predictions.

The research engine produces probabilities and forward returns but no position
logic. This module turns those into a net-of-cost series: a long position when
the probability clears a threshold, flat otherwise, with costs charged on
position changes. It is intentionally causal: the decision at bar ``t`` uses
only the probability at ``t`` and the forward return from ``t`` to ``t+1``.
"""

from __future__ import annotations

from typing import Any

import numpy as np


def _validate_inputs(
    forward_returns: np.ndarray,
    probabilities: np.ndarray,
    *,
    cost_bps_per_side: float,
    threshold: float,
    n_resamples: int,
) -> tuple[np.ndarray, np.ndarray]:
    returns = np.asarray(forward_returns, dtype=np.float64)
    prob = np.asarray(probabilities, dtype=np.float64)

    if returns.ndim != 1 or prob.ndim != 1:
        raise ValueError("forward_returns and probabilities must be one-dimensional")
    if returns.shape != prob.shape:
        raise ValueError("forward_returns and probabilities must have the same length")
    if returns.size == 0:
        raise ValueError("at least one observation is required")
    if not np.all(np.isfinite(returns)):
        raise ValueError("forward_returns contains non-finite values")
    if not np.all(np.isfinite(prob)):
        raise ValueError("probabilities contains non-finite values")
    if np.any((prob < 0.0) | (prob > 1.0)):
        raise ValueError("probabilities must be in [0, 1]")
    if cost_bps_per_side < 0.0:
        raise ValueError("cost_bps_per_side must be non-negative")
    if not (0.0 < threshold < 1.0):
        raise ValueError("threshold must be in (0, 1)")
    if n_resamples < 1:
        raise ValueError("n_resamples must be >= 1")
    return returns, prob


def _evaluate_series(
    forward_returns: np.ndarray,
    probabilities: np.ndarray,
    *,
    cost_bps_per_side: float,
    threshold: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    returns, prob = _validate_inputs(
        forward_returns,
        probabilities,
        cost_bps_per_side=cost_bps_per_side,
        threshold=threshold,
        n_resamples=1,
    )
    position = (prob >= threshold).astype(np.float64)
    gross = position * returns
    turnover = np.abs(np.diff(np.concatenate(([0.0], position))))

    round_trip_bps = 2.0 * float(cost_bps_per_side)
    gross_bps = gross * 10_000.0
    cost_bps = turnover * round_trip_bps
    net_bps = gross_bps - cost_bps
    return gross_bps, cost_bps, net_bps, turnover, position


def evaluate_long_only(
    forward_returns: np.ndarray,
    probabilities: np.ndarray,
    *,
    cost_bps_per_side: float = 0.0,
    threshold: float = 0.5,
    seed: int = 42,
    n_resamples: int = 2000,
) -> dict[str, Any]:
    """Simulate a long-only/flat rule and return net-of-cost statistics.

    Parameters
    ----------
    forward_returns:
        Per-bar forward returns as decimals (``0.0001`` == 1 bps).
    probabilities:
        Predicted probability of an upward move, aligned with ``forward_returns``.
    cost_bps_per_side:
        Cost in basis points per side. A position change is charged
        ``2 * cost_bps_per_side`` basis points.
    threshold:
        Probability at or above which the position is long.
    seed:
        Seed for the deterministic bootstrap confidence interval.
    n_resamples:
        Bootstrap resamples for the 95% percentile interval.

    Returns
    -------
    dict
        JSON-serializable metrics. ``net_mean_bps`` is the mean per-bar net
        return; ``cost_mean_bps`` is the mean per-bar cost.
    """
    gross_bps, cost_bps, net_bps, turnover, position = _evaluate_series(
        forward_returns,
        probabilities,
        cost_bps_per_side=cost_bps_per_side,
        threshold=threshold,
    )

    rng = np.random.default_rng(int(seed))
    if net_bps.size >= 2:
        indices = rng.integers(0, net_bps.size, size=(int(n_resamples), net_bps.size))
        bootstrap_means = net_bps[indices].mean(axis=1)
        ci_low, ci_high = np.percentile(bootstrap_means, [2.5, 97.5])
    else:
        ci_low = ci_high = float(net_bps[0])

    return {
        "rows": int(net_bps.size),
        "threshold": float(threshold),
        "cost_bps_per_side": float(cost_bps_per_side),
        "round_trip_bps": float(2.0 * cost_bps_per_side),
        "gross_mean_bps": float(np.mean(gross_bps)),
        "cost_mean_bps": float(np.mean(cost_bps)),
        "net_mean_bps": float(np.mean(net_bps)),
        "net_ci95_low_bps": float(ci_low),
        "net_ci95_high_bps": float(ci_high),
        "trades": int(np.sum(turnover > 0.0)),
        "turnover_per_bar": float(np.mean(turnover)),
        "position_fraction": float(np.mean(position)),
        "hit_rate": float(np.mean(net_bps > 0.0)),
    }