"""Regression tests for cost-aware, causal long-only research evaluation."""

from __future__ import annotations

import json

import numpy as np
import pytest

from apex.research.backtest import _evaluate_series, evaluate_long_only


def test_zero_cost_matches_gross():
    returns = np.array([0.01, -0.01, 0.02])
    probabilities = np.array([1.0, 0.0, 1.0])

    metrics = evaluate_long_only(returns, probabilities, cost_bps_per_side=0.0)

    assert metrics["cost_mean_bps"] == pytest.approx(0.0)
    assert metrics["net_mean_bps"] == pytest.approx(metrics["gross_mean_bps"])


def test_cost_charged_on_position_changes():
    returns = np.array([0.01, -0.01, 0.02])
    probabilities = np.array([1.0, 0.0, 1.0])

    metrics = evaluate_long_only(returns, probabilities, cost_bps_per_side=9.0)

    # position [1, 0, 1]; turnover [1, 1, 1]; gross mean 100 bps; 18 bps/bar cost.
    assert metrics["gross_mean_bps"] == pytest.approx(100.0)
    assert metrics["cost_mean_bps"] == pytest.approx(18.0)
    assert metrics["net_mean_bps"] == pytest.approx(82.0)
    assert metrics["trades"] == 3
    assert metrics["turnover_per_bar"] == pytest.approx(1.0)
    assert metrics["position_fraction"] == pytest.approx(2 / 3)


def test_no_lookahead_prefix_is_identical():
    returns = np.array([0.001, -0.002, 0.003, 0.004, -0.001, 0.002])
    probabilities = np.array([0.9, 0.2, 0.8, 0.4, 0.7, 0.1])
    cutoff = 4

    full = _evaluate_series(
        returns, probabilities, cost_bps_per_side=9.0, threshold=0.5
    )
    prefix = _evaluate_series(
        returns[:cutoff],
        probabilities[:cutoff],
        cost_bps_per_side=9.0,
        threshold=0.5,
    )

    np.testing.assert_array_equal(full[2][:cutoff], prefix[2])
    np.testing.assert_array_equal(full[3][:cutoff], prefix[3])


def test_validation_errors():
    with pytest.raises(ValueError):
        evaluate_long_only(np.array([0.01]), np.array([0.5, 0.6]))

    with pytest.raises(ValueError):
        evaluate_long_only(np.array([]), np.array([]))

    with pytest.raises(ValueError):
        evaluate_long_only(np.array([0.01]), np.array([1.2]))

    with pytest.raises(ValueError):
        evaluate_long_only(np.array([0.01]), np.array([0.5]), cost_bps_per_side=-1.0)

    with pytest.raises(ValueError):
        evaluate_long_only(np.array([0.01]), np.array([0.5]), threshold=1.5)


def test_deterministic_bootstrap_interval():
    returns = np.array([0.001, 0.002, -0.001, 0.003, 0.0005, -0.002])
    probabilities = np.array([0.6, 0.7, 0.4, 0.8, 0.55, 0.3])

    first = evaluate_long_only(returns, probabilities, cost_bps_per_side=9.0, seed=7)
    second = evaluate_long_only(returns, probabilities, cost_bps_per_side=9.0, seed=7)

    assert first["net_ci95_low_bps"] == pytest.approx(second["net_ci95_low_bps"])
    assert first["net_ci95_high_bps"] == pytest.approx(second["net_ci95_high_bps"])
    json.dumps(first)