"""Regression tests for T9/T4/T7 statistical primitives.

Anchors from the investigation: at SR=0.03, T=1000, N=19, trial-SR sd
0.01/0.02/0.032/0.05, BLP DSR is 0.64/0.41/0.18/0.022; N=1 gives
DSR=PSR=0.83. The previous implementation ignored sr_variance entirely,
fabricated it from SR**2, deflated even at N=1, and clamped a
non-positive variance term into z~2,000,000 / DSR=1.0. Multiple testing
claimed a t-test but used the normal CDF (~21x anti-conservative at
df=3). PBO returned 0.0 for identical strategies and silently dropped
NaN folds.
"""

from __future__ import annotations

import math

import pytest

from apex.tournament.stats import (
    deflated_sharpe_ratio,
    multiple_testing,
    probability_of_backtest_overfitting,
)


def _dsr(sd, n_trials=19):
    return deflated_sharpe_ratio(
        0.03,
        n_observations=1000,
        n_trials=n_trials,
        skew=0.0,
        kurtosis=3.0,
        sr_variance=sd**2,
    )


def test_dsr_matches_blp_reference_values():
    assert _dsr(0.01)["dsr"] == pytest.approx(0.64, abs=0.01)
    assert _dsr(0.02)["dsr"] == pytest.approx(0.41, abs=0.01)
    assert _dsr(0.032)["dsr"] == pytest.approx(0.18, abs=0.01)
    assert _dsr(0.05)["dsr"] == pytest.approx(0.022, abs=0.01)


def test_dsr_single_trial_is_psr():
    result = _dsr(0.02, n_trials=1)
    assert result["sr0"] == 0.0
    assert result["dsr"] == pytest.approx(0.83, abs=0.01)


def test_dsr_uses_sr_variance_monotonically():
    values = [_dsr(sd)["dsr"] for sd in (0.005, 0.01, 0.02, 0.04, 0.08)]
    assert values == sorted(values, reverse=True)
    assert len(set(values)) == len(values)


def test_dsr_without_cross_trial_variance_unevaluable():
    result = deflated_sharpe_ratio(
        0.03, n_observations=1000, n_trials=19, skew=0.0, kurtosis=3.0
    )
    assert result["evaluated"] is False
    assert result["dsr"] is None
    assert "cross-trial" in result["reason"]


def test_dsr_non_positive_variance_term_unevaluable():
    # Extreme skew previously clamped into DSR=1.0.
    result = deflated_sharpe_ratio(
        0.5,
        n_observations=1000,
        n_trials=19,
        skew=10.0,
        kurtosis=3.0,
        sr_variance=0.0004,
    )
    assert result["evaluated"] is False
    assert result["dsr"] is None


def test_multiple_testing_uses_student_t():
    # Fold Sharpes [0, .3, .6, .9]: statistic 2.32, df=3.
    # Normal p would be 0.0101; Student-t p is ~0.051.
    result = multiple_testing({"A": [0.0, 0.3, 0.6, 0.9]}, min_folds=3)
    assert result["p_values"]["A"] == pytest.approx(0.051, abs=0.002)
    assert "Student-t" in result["method"]


def test_multiple_testing_unevaluable_counts_in_family():
    result = multiple_testing(
        {"A": [0.0, 0.3, 0.6, 0.9], "B": [0.0, 0.0, 0.0, 0.0], "C": [1.0]},
        min_folds=3,
    )
    assert result["n_tests"] == 3
    assert set(result["not_evaluated"]) == {"B", "C"}
    assert result["p_values"]["B"] == 1.0
    # Holm over the full family of 3, not the surviving 1.
    assert result["holm_p"]["A"] == pytest.approx(3 * result["p_values"]["A"], rel=0.01)
    assert result["evaluated"] is True


def test_multiple_testing_non_finite_fails_closed():
    result = multiple_testing({"A": [0.1, float("nan"), 0.3, 0.4]}, min_folds=3)
    assert result["not_evaluated"] == ["A"]
    assert result["p_values"]["A"] == 1.0
    assert result["evaluated"] is False


def test_pbo_identical_strategies_is_half():
    result = probability_of_backtest_overfitting(
        {"A": [1.0, 1.0, 1.0, 1.0], "B": [1.0, 1.0, 1.0, 1.0], "C": [1.0, 1.0, 1.0, 1.0]}
    )
    assert result["evaluated"] is True
    assert result["pbo"] == pytest.approx(0.5)


def test_pbo_nan_input_unevaluable():
    result = probability_of_backtest_overfitting(
        {
            "A": [1.0, float("nan"), 1.0, 1.0],
            "B": [1.0, 2.0, 1.0, 1.0],
            "C": [1.0, 1.0, 2.0, 1.0],
        }
    )
    assert result["evaluated"] is False
    assert result["pbo"] is None
    assert "non-finite" in result["reason"]


def test_pbo_ragged_input_unevaluable():
    result = probability_of_backtest_overfitting(
        {"A": [1.0, 2.0], "B": [1.0, 2.0, 3.0, 4.0], "C": [1.0, 2.0, 3.0, 4.0]}
    )
    assert result["evaluated"] is False
    assert result["pbo"] is None
    assert "ragged" in result["reason"]


def test_pbo_dominant_strategy_low():
    result = probability_of_backtest_overfitting(
        {
            "A": [3.0, 3.0, 3.0, 3.0],
            "B": [1.0, 1.0, 1.0, 1.0],
            "C": [0.0, 0.0, 0.0, 0.0],
            "D": [-1.0, -1.0, -1.0, -1.0],
        }
    )
    assert result["evaluated"] is True
    assert result["pbo"] == pytest.approx(0.0)
    assert math.isfinite(result["pbo"])
