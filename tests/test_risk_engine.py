"""Tests for tail, exposure, correlation, regime, and scenario risk analytics."""

from __future__ import annotations

import math

import numpy as np
import pytest

from apex.risk_engine import (
    RiskError,
    annualized_return,
    annualized_volatility,
    check_exposure_limits,
    correlation_matrix,
    correlation_stress,
    drawdown_duration,
    drawdown_stop,
    enforce_exposure_limits,
    expected_shortfall,
    max_drawdown,
    regime_stress,
    risk_metrics,
    risk_report,
    scenario_stress,
    sharpe_ratio,
    sortino_ratio,
    stress_shock,
    var_historical,
)


def _returns() -> np.ndarray:
    return np.array([0.01, -0.02, 0.03, -0.01, 0.005])


def test_annualized_statistics_match_manual_calculations() -> None:
    returns = _returns()
    periods = 4
    expected_vol = float(np.std(returns, ddof=1) * math.sqrt(periods))
    expected_sharpe = float(np.mean(returns) / np.std(returns, ddof=1) * math.sqrt(periods))
    expected_sortino = float(
        np.mean(returns)
        / np.sqrt(np.mean(returns[returns < 0] ** 2))
        * math.sqrt(periods)
    )

    assert math.isclose(annualized_volatility(returns, periods), expected_vol)
    assert math.isclose(sharpe_ratio(returns, periods), expected_sharpe)
    assert math.isclose(sortino_ratio(returns, periods), expected_sortino)


def test_annualized_volatility_and_return_reject_degenerate_input() -> None:
    with pytest.raises(RiskError):
        annualized_volatility([0.01])
    with pytest.raises(RiskError):
        annualized_return([0.01], periods_per_year=0)
    with pytest.raises(RiskError):
        annualized_return([-1.5])


def test_max_drawdown_and_underwater_duration() -> None:
    equity = np.array([100.0, 120.0, 60.0, 90.0, 150.0])
    assert math.isclose(max_drawdown(equity), 0.5)
    duration = drawdown_duration(equity)
    assert duration == {
        "current_duration": 0,
        "max_duration": 2,
        "longest_duration": 2,
    }

    underwater = np.array([100.0, 80.0, 90.0])
    assert math.isclose(max_drawdown(underwater), 0.2)
    assert drawdown_duration(underwater)["current_duration"] == 2

    returns = np.array([0.0, -0.2, 0.1])
    assert math.isclose(max_drawdown(returns, is_returns=True), 0.2)
    assert drawdown_duration(returns, is_returns=True)["max_duration"] == 2


def test_exposure_limit_compat_exports_and_star_import() -> None:
    namespace: dict[str, object] = {}
    exec("from apex.risk_engine import *", namespace)
    assert namespace["limit_check"] is check_exposure_limits
    for name in __import__("apex.risk_engine", fromlist=["__all__"]).__all__:
        assert name in namespace


def test_exposure_limits_report_every_violation() -> None:
    result = check_exposure_limits(
        [0.6, -0.1, 0.3],
        max_weight=0.5,
        max_gross=0.8,
        max_net=0.5,
        allow_short=False,
    )
    assert not result.ok
    constraints = {item["constraint"] for item in result.violations}
    assert "max_weight" in constraints
    assert "allow_short" in constraints
    assert "max_gross" in constraints
    assert "max_net" in constraints
    assert math.isclose(result.gross, 1.0)
    assert math.isclose(result.net, 0.8)

    valid = check_exposure_limits([0.5, 0.4, 0.1], max_weight=0.5, max_gross=1.0)
    assert valid.ok


def test_enforce_exposure_limits_clips_gross_and_reserves_cash() -> None:
    clipped = enforce_exposure_limits(
        [0.6, 0.6, 0.2], max_weight=0.5, max_gross=1.0
    )
    assert math.isclose(np.sum(np.abs(clipped)), 1.0)
    assert np.all(clipped <= 0.5 + 1e-12)

    with_cash = enforce_exposure_limits(
        [1.0, 1.0, 1.0], max_weight=1.0, max_gross=1.0, cash_buffer=0.1
    )
    assert math.isclose(np.sum(np.abs(with_cash)), 0.9)
    assert np.allclose(with_cash, np.full(3, 1.0 / 3.0) * 0.9)

    bounded = enforce_exposure_limits([1.0, 1.0, 1.0], max_gross=0.5)
    assert math.isclose(np.sum(np.abs(bounded)), 0.5)

    with pytest.raises(RiskError):
        enforce_exposure_limits([1.0], cash_buffer=1.0)
    with pytest.raises(RiskError):
        enforce_exposure_limits([1.0], max_weight=0.0)


def test_enforce_exposure_limits_does_not_renormalize_past_max_weight() -> None:
    bounded = enforce_exposure_limits([0.9, 0.1], max_weight=0.4)

    assert np.allclose(bounded, [0.4, 0.1])
    assert bounded.sum() == pytest.approx(0.5)
    assert bounded.max() <= 0.4 + 1e-12


def test_enforce_exposure_limits_short_side_cap() -> None:
    bounded = enforce_exposure_limits([1.0, -1.0], max_weight=0.4, allow_short=True)

    assert np.all(np.abs(bounded) <= 0.4 + 1e-12)


def test_enforce_exposure_limits_max_gross_exceeds_cap_capacity() -> None:
    bounded = enforce_exposure_limits([0.9, 0.1], max_weight=0.4, max_gross=0.8)

    assert np.all(np.abs(bounded) <= 0.4 + 1e-12)
    assert bounded.sum() == pytest.approx(0.8)


def test_correlation_matrix_and_stress_scenarios() -> None:
    returns = np.array(
        [
            [0.01, 0.02],
            [-0.01, 0.01],
            [0.02, -0.02],
            [-0.02, -0.01],
            [0.01, 0.01],
        ]
    )
    baseline = correlation_matrix(returns)
    assert baseline.shape == (2, 2)
    assert math.isclose(baseline.iloc[0, 1], np.corrcoef(returns.T)[0, 1])

    stressed = correlation_stress(returns, scenarios={"independent": 0.0, "perfect": 1.0})
    perfect = stressed.scenarios[1]
    assert perfect["target_correlation"] == 1.0
    assert math.isclose(perfect["average_correlation"], 1.0)
    matrix = np.asarray(perfect["matrix"])
    assert np.allclose(np.diag(matrix), 1.0)
    assert np.allclose(matrix, 1.0)

    with pytest.raises(RiskError):
        correlation_stress(np.zeros((10, 1)))


def test_regime_stress_separates_calm_and_stress_periods() -> None:
    returns = np.array([0.01, 0.02, 0.01, 0.03, 0.005, 0.015] * 4)
    calm = np.zeros(24, dtype=bool)
    calm[:10] = True
    stress = ~calm
    result = regime_stress(
        returns,
        {"calm": calm, "stress": stress},
        periods_per_year=4,
    )
    assert result["n_observations"] == 24
    assert result["n_regimes"] == 2
    assert result["worst_regime"] == "stress"
    assert result["best_regime"] == "calm"
    assert result["pooled"]["n_observations"] == 24
    assert {row["regime"] for row in result["regimes"]} == {"calm", "stress"}


def test_scenario_stress_shocks_and_terminal_equity() -> None:
    returns = _returns()
    shocked = stress_shock(returns, -0.01)
    assert np.allclose(shocked, returns - 0.01)

    result = scenario_stress(returns, {"down": -0.01, "up": 0.01})
    assert result["base"] == returns.tolist()
    assert result["down"]["shock"] == -0.01
    assert result["down"]["terminal_equity"] == pytest.approx(
        float(np.prod(1.0 + returns - 0.01))
    )
    assert result["down"]["mean_return"] < result["up"]["mean_return"]
    assert math.isclose(
        result["down"]["max_drawdown"],
        max_drawdown(returns - 0.01, is_returns=True),
    )


def test_drawdown_stop_thresholds_and_validation() -> None:
    breached = drawdown_stop([100.0, 80.0, 120.0], 0.15)
    assert breached["breached"]
    assert math.isclose(breached["max_drawdown"], 0.2)

    not_breached = drawdown_stop([100.0, 95.0, 120.0], 0.30)
    assert not not_breached["breached"]

    from_returns = drawdown_stop([0.0, -0.2, 0.1], 0.15, is_returns=True)
    assert from_returns["breached"]
    assert math.isclose(from_returns["max_drawdown"], 0.2)

    for level in (-0.01, 1.0, 1.5):
        with pytest.raises(RiskError):
            drawdown_stop([100.0, 80.0], level)


def test_risk_metrics_and_report_include_drawdown_details() -> None:
    returns = _returns()
    metrics = risk_metrics(returns, periods_per_year=4)
    assert metrics.n_observations == 5
    assert metrics.annualized_volatility == pytest.approx(
        annualized_volatility(returns, periods_per_year=4)
    )
    assert 0.0 <= metrics.max_drawdown <= 1.0
    assert metrics.var_95 == pytest.approx(var_historical(returns, 0.95))
    assert metrics.expected_shortfall_95 == pytest.approx(
        expected_shortfall(returns, 0.95)
    )

    equity = np.array([100.0, 101.0, 99.0, 102.0, 103.0])
    implied = np.diff(equity) / equity[:-1]
    direct = risk_metrics(equity, periods_per_year=4, is_returns=False)
    implied_metrics = risk_metrics(implied, periods_per_year=4)
    assert direct.to_dict() == implied_metrics.to_dict()

    report = risk_report(returns, periods_per_year=4)
    assert set(report) >= {
        "drawdown_series",
        "drawdown_stats",
        "var_historical",
        "expected_shortfall",
        "confidence",
    }
    assert len(report["drawdown_series"]) == returns.size + 1
    assert report["drawdown_stats"]["max_duration"] >= 0