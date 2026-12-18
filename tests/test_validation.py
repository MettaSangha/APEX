"""Regression and unit tests for the statistical validation layer."""

from __future__ import annotations

import math

import numpy as np
import pytest

from apex.validation import (
    benjamini_hochberg,
    bonferroni,
    bootstrap_confidence_interval,
    bootstrap_sharpe_confidence_interval,
    deflated_sharpe_ratio,
    drawdown_series,
    holm_bonferroni,
    max_drawdown,
    multiple_testing_correction,
    nested_cross_validation,
    probability_of_backtest_overfitting,
    purged_split,
    purged_walk_forward_splits,
    recovery_factor,
    sharpe_ratio,
    sortino_ratio,
)


def _returns(seed: int = 0, size: int = 60) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.normal(0.0005, 0.01, size=size)


def test_sharpe_and_sortino_match_manual_calculations() -> None:
    returns = np.array([0.01, 0.02, -0.01, -0.02, 0.03, 0.015])
    expected_sharpe = float(np.mean(returns) / np.std(returns, ddof=1))
    expected_sortino = float(
        np.mean(returns) / np.std(returns[returns < 0], ddof=1)
    )

    assert math.isclose(sharpe_ratio(returns, annualize=False), expected_sharpe)
    assert math.isclose(sortino_ratio(returns, annualize=False), expected_sortino)


def test_drawdown_helpers_and_recovery_factor() -> None:
    equity = np.array([100.0, 120.0, 60.0, 90.0, 150.0])
    drawdown = drawdown_series(equity)
    assert drawdown[-1] <= 0.0
    assert math.isclose(max_drawdown(equity), 0.5)
    assert math.isclose(recovery_factor(equity), (150.0 / 100.0 - 1.0) / 0.5)


def test_purged_splits_keep_training_and_test_apart() -> None:
    splits = purged_walk_forward_splits(
        100, n_folds=4, purge=3, embargo=2, min_train=5
    )
    assert len(splits) == 4
    for split in splits:
        assert split["train"][-1] < split["test"][0] - 5
        assert split.purge_bars == 3
        assert split.embargo_bars == 2


def test_purged_split_respects_explicit_gap() -> None:
    train, test = purged_split(10, purge=2, test_start=8, test_end=10)
    assert np.array_equal(train, np.arange(6))
    assert np.array_equal(test, np.arange(8, 10))


def test_pbo_is_zero_when_selected_strategy_is_always_best() -> None:
    matrix = np.vstack(
        [
            np.full(12, 10.0),
            np.zeros(12),
            np.zeros(12),
        ]
    )
    assert probability_of_backtest_overfitting(matrix, n_splits=2) == pytest.approx(0.0)


def test_pbo_is_one_when_selection_overfits_every_fold() -> None:
    # Trial 0 is the strongest in every expanding training window but the
    # weakest in every test window, so selection must overfit in both folds.
    matrix = np.vstack(
        [
            np.concatenate([np.full(4, 30.0), np.full(8, -10.0)]),
            np.zeros(12),
            np.zeros(12),
        ]
    )
    assert probability_of_backtest_overfitting(matrix, n_splits=2) == pytest.approx(1.0)


def test_pbo_single_strategy_and_invalid_splits() -> None:
    returns = _returns()
    assert probability_of_backtest_overfitting(returns, n_splits=2) == 0.0
    with pytest.raises(ValueError):
        probability_of_backtest_overfitting(np.vstack([returns, returns]), n_splits=1)


def test_multiple_testing_adjustments_are_known_values() -> None:
    p_values = [0.01, 0.04, 0.03]
    assert np.allclose(bonferroni(p_values), [0.03, 0.12, 0.09])
    assert np.allclose(holm_bonferroni(p_values), [0.03, 0.06, 0.06])
    assert np.allclose(benjamini_hochberg(p_values), [0.03, 0.04, 0.04])

    result = multiple_testing_correction(p_values, method="holm", alpha=0.05)
    assert result["n_tests"] == 3
    assert result["n_rejected"] == 1
    assert result["rejected"] == [True, False, False]


def test_bootstrap_interval_is_reproducible_and_sane() -> None:
    returns = _returns(seed=3, size=80)
    first = bootstrap_confidence_interval(
        returns, stat="mean", n_bootstraps=200, seed=11, method="stationary"
    )
    second = bootstrap_confidence_interval(
        returns, stat="mean", n_bootstraps=200, seed=11, method="stationary"
    )
    assert first == second
    assert first.lower < first.upper
    assert first.lower <= first.point_estimate <= first.upper
    assert first.method == "stationary"
    assert first.as_dict()["n_bootstraps"] == 200


def test_bootstrap_sharpe_interval_rejects_bad_inputs() -> None:
    with pytest.raises(ValueError):
        bootstrap_sharpe_confidence_interval([0.01], n_bootstraps=10)
    with pytest.raises(ValueError):
        bootstrap_sharpe_confidence_interval([0.01, 0.02], n_bootstraps=10, alpha=1.5)
    with pytest.raises(ValueError):
        bootstrap_sharpe_confidence_interval(
            _returns(), n_bootstraps=10, method="not-a-method"
        )


def test_deflated_sharpe_probability_is_bounded_and_shrinks_with_trials() -> None:
    rng = np.random.default_rng(3)
    returns = rng.normal(0.001, 0.01, size=200)
    one_trial = deflated_sharpe_ratio(returns, n_trials=1)
    many_trials = deflated_sharpe_ratio(returns, n_trials=50, sr_variance=0.02**2)
    # Cross-trial variance is required for the BLP benchmark (T9).
    with pytest.raises(ValueError):
        deflated_sharpe_ratio(returns, n_trials=50)
    assert 0.0 <= one_trial <= 1.0
    assert 0.0 <= many_trials <= 1.0
    assert many_trials <= one_trial
    with pytest.raises(ValueError):
        deflated_sharpe_ratio(returns, n_trials=0)


def test_nested_cross_validation_returns_honest_outer_scores() -> None:
    sklearn = pytest.importorskip("sklearn")
    from sklearn.linear_model import LinearRegression

    rng = np.random.default_rng(7)
    X = rng.normal(size=(48, 3))
    y = 2.0 * X[:, 0] - 1.5 * X[:, 1] + rng.normal(scale=0.1, size=48)
    result = nested_cross_validation(
        X,
        y,
        LinearRegression(),
        n_splits=3,
        inner_folds=3,
        random_state=0,
        scoring=lambda estimator, X_test, y_test: sklearn.metrics.r2_score(
            y_test, estimator.predict(X_test)
        ),
    )
    assert len(result["scores"]) == 3
    assert len(result["selected_models"]) == 3
    assert result["mean_score"] == pytest.approx(float(np.mean(result["scores"])))
    assert all(model in {0} for model in result["selected_models"])