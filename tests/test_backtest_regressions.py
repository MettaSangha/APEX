"""Regression tests for the backtest layer and research imports."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from apex.backtest import (
    CostModel,
    build_panel,
    equal_weight,
    make_strategy,
    momentum,
    run_backtest,
    synthetic_bars,
    synthetic_panel,
    risk_report,
)


def flat_panel(symbols, bars, seed):
    frames = [
        synthetic_bars(
            bars=bars,
            symbol=symbol,
            seed=seed + index,
            drift=0.0,
            volatility=0.0,
        )
        for index, symbol in enumerate(symbols)
    ]
    return build_panel(pd.concat(frames, ignore_index=True))
from apex.research import run_research
from apex.research import engine as research_engine


def test_research_exports_are_consistent():
    assert run_research is research_engine.run_research


def test_multi_asset_signals_return_per_symbol_weights():
    panel = synthetic_panel(bars=100, symbols=["AAA/USD", "BBB/USD", "CCC/USD"], seed=3)
    view = panel.view(len(panel) - 1)
    for signal in (
        momentum(view, lookback=5, threshold=1e9),
        make_strategy("momentum", lookback=5, threshold=1e9)(view),
        make_strategy("moving_average_cross", fast=10, slow=20)(view),
        make_strategy("mean_reversion", lookback=10, zscore=10.0)(view),
    ):
        assert isinstance(signal, dict)
        assert set(signal) == {"AAA/USD", "BBB/USD", "CCC/USD"}
        assert all(0.0 <= weight <= 1.0 for weight in signal.values())


def test_multi_asset_backtest_runs_with_equal_weight():
    panel = synthetic_panel(bars=80, symbols=["AAA/USD", "BBB/USD", "CCC/USD"], seed=5)
    result = run_backtest(panel, equal_weight, initial_equity=10_000.0)
    assert len(result.trades) > 0
    assert result.final_equity > 0
    assert abs(result.metrics["initial_equity"] - 10_000.0) < 1e-9


def test_benchmark_is_equal_weight_buy_and_hold_not_scaled_by_symbol_count():
    panel = flat_panel(["AAA/USD", "BBB/USD"], bars=40, seed=9)
    result = run_backtest(
        panel,
        make_strategy("buy_and_hold"),
        initial_equity=10_000.0,
        cost_model=CostModel(fee_bps=0.0, spread_bps=0.0, slippage_bps=0.0, impact_coef_bps=0.0),
    )
    assert result.benchmark["benchmark"].iloc[0] == pytest.approx(10_000.0)
    assert result.benchmark["benchmark"].iloc[-1] == pytest.approx(10_000.0)
    # Free-cost buy-and-hold still pays the model's liquidation bookkeeping.
    assert result.final_equity == pytest.approx(10_000.0, rel=1e-12)


def test_equity_curve_starts_at_effective_start_when_min_bars_is_positive():
    panel = synthetic_panel(bars=60, symbols=["AAA/USD"], seed=4)
    result = run_backtest(
        panel,
        make_strategy("cash"),
        start=5,
        end=30,
        min_bars=10,
        cost_model=CostModel(fee_bps=0.0, spread_bps=0.0, slippage_bps=0.0, impact_coef_bps=0.0),
    )
    assert list(result.equity.index) == list(panel.timestamps[10:30])
    assert len(result.equity) == 20
    assert result.equity.iloc[0] == pytest.approx(10_000.0)


def test_rebalance_tolerance_suppresses_small_target_changes():
    def strategy(view):
        if len(view.close) < 3:
            return 0.5
        return 0.505

    panel = synthetic_panel(bars=25, symbols=["AAA/USD"], seed=11)
    zero = run_backtest(panel, strategy, rebalance_tolerance=0.0)
    tolerant = run_backtest(panel, strategy, rebalance_tolerance=0.01)
    assert len(zero.trades) > len(tolerant.trades)
    assert tolerant.final_equity > zero.final_equity
    assert tolerant.config["rebalance_tolerance"] == pytest.approx(0.01)


def test_zero_cost_flat_equity_benchmark_uses_notional_once():
    panel = flat_panel(["AAA/USD"], bars=20, seed=2)
    result = run_backtest(
        panel,
        make_strategy("cash"),
        initial_equity=1_000.0,
        cost_model=CostModel(fee_bps=0.0, spread_bps=0.0, slippage_bps=0.0, impact_coef_bps=0.0),
    )
    assert result.final_equity == pytest.approx(1_000.0)
    assert result.benchmark["benchmark"].iloc[-1] == pytest.approx(1_000.0)


def test_risk_report_resizes_mismatched_exposure_instead_of_raising():
    equity = pd.Series([10_000.0, 10_100.0, 9_900.0, 10_200.0, 10_300.0])
    exposure = [0.2, 0.4]
    report = risk_report(
        equity=equity,
        trades=pd.DataFrame(),
        periods_per_year=252,
        initial_equity=10_000.0,
        exposure=exposure,
    )
    expected = np.resize(np.asarray(exposure, dtype=float), len(equity))
    assert report["mean_exposure"] == pytest.approx(float(np.mean(np.abs(expected))))
    assert report["max_exposure"] == pytest.approx(float(np.max(np.abs(expected))))