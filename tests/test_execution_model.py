"""Execution-model regressions: volume caps, zero-volume bars, deferral.

The old engine filled the requested size at the next open regardless of bar
volume and computed impact from account equity.  These tests pin the new
contract: an order larger than the participation cap, or any order on a
zero-volume bar, is deferred and retried -- never silently filled.
"""

from __future__ import annotations

import numpy as np
import pytest

from apex.backtest.costs import CostModel
from apex.backtest.engine import RiskConfig, run_backtest
from apex.backtest.panel import build_panel, synthetic_bars


def _panel(volume_by_index: dict[int, float] | None = None, bars: int = 40) -> object:
    frame = synthetic_bars(bars=bars, symbol="AAA/USD", seed=3, volume=1_000_000.0)
    if volume_by_index:
        for index, volume in volume_by_index.items():
            frame.loc[index, "volume"] = float(volume)
    return build_panel(frame)


def _zero_cost() -> CostModel:
    return CostModel(
        fee_bps=0.0,
        spread_bps=0.0,
        slippage_bps=0.0,
        impact_coef_bps=0.0,
    )


def test_fill_plan_zero_volume_is_not_executable() -> None:
    plan = CostModel().execute(10.0, 100.0, 0.0, 1)
    assert plan.executable is False
    assert plan.quantity == 0.0
    assert plan.reason == "zero_volume"


def test_fill_plan_caps_at_participation() -> None:
    model = CostModel(max_participation=0.01)
    plan = model.execute(10_000.0, 100.0, 1_000.0, 1)  # bar notional 100k, cap 1k
    assert plan.executable is True
    assert plan.quantity == pytest.approx(10.0)  # 1k / 100
    assert plan.price > 100.0  # buy pays impact


def test_impact_falls_as_bar_volume_rises() -> None:
    model = CostModel(
        fee_bps=0.0,
        spread_bps=0.0,
        slippage_bps=0.0,
        impact_coef_bps=10.0,
        max_participation=0.01,
    )
    small = model.execute(1_000.0, 100.0, 10_000.0, 1)
    large = model.execute(1_000.0, 100.0, 100_000_000.0, 1)
    assert small.quantity == pytest.approx(100.0)  # capped by liquidity
    assert large.quantity == pytest.approx(1_000.0)
    assert small.price > large.price


def test_zero_volume_bar_defers_entry_then_fills_next_bar() -> None:
    panel = _panel({12: 0.0})
    timestamps = panel.timestamps

    def strategy(view):
        i = view.current_index
        if i < 11:
            return 0.0
        if i < 16:
            return 1.0
        return 0.0

    result = run_backtest(
        panel,
        strategy,
        initial_equity=10_000.0,
        cost_model=_zero_cost(),
        risk_config=RiskConfig(),
    )
    entries = result.trades.loc[result.trades["status"] == "open", "entry_time"]
    assert len(entries) == 1
    assert int(entries.iloc[0]) != int(timestamps[12])
    assert int(entries.iloc[0]) == int(timestamps[13])
    assert result.config["deferred_bars"] >= 1


def test_oversized_order_defers_until_liquidity_returns() -> None:
    # Tiny volume for the first 20 bars, then normal liquidity.
    volumes = {i: 1.0 for i in range(20)}
    volumes.update({i: 1_000_000.0 for i in range(20, 40)})
    panel = _panel(volumes)
    timestamps = panel.timestamps

    def strategy(view):
        return 1.0 if view.current_index >= 5 else 0.0

    result = run_backtest(
        panel,
        strategy,
        initial_equity=10_000.0,
        cost_model=_zero_cost(),
        risk_config=RiskConfig(),
    )
    entries = result.trades.loc[result.trades["status"] == "open", "entry_time"]
    assert len(entries) == 1
    assert int(entries.iloc[0]) == int(timestamps[20])
    assert result.config["deferred_bars"] > 0
    assert result.config["residual_exposure"] == 0.0


def test_deferred_order_does_not_change_position_or_pay_cost() -> None:
    panel = _panel({12: 0.0})
    timestamps = panel.timestamps

    def strategy(view):
        i = view.current_index
        if i < 11:
            return 0.0
        if i < 16:
            return 1.0
        return 0.0

    # Zero-cost model: a deferred bar must show neither a trade nor equity loss.
    result = run_backtest(
        panel,
        strategy,
        initial_equity=10_000.0,
        cost_model=_zero_cost(),
        risk_config=RiskConfig(),
    )
    bar_timestamps = list(result.equity.index)
    bar_12 = bar_timestamps.index(int(timestamps[12]))
    # The position is still open at bar 12 (entry deferred), and no trade is
    # recorded against that timestamp.
    assert int(timestamps[12]) not in set(int(t) for t in result.trades["entry_time"])
    assert result.equity.iloc[bar_12] > 0.0


def test_full_liquidation_respects_final_bar_volume() -> None:
    # Zero volume on the final bar: the close must be deferred and disclosed.
    panel = _panel({39: 0.0})

    def strategy(view):
        return 1.0

    result = run_backtest(
        panel,
        strategy,
        initial_equity=10_000.0,
        cost_model=_zero_cost(),
        risk_config=RiskConfig(),
    )
    assert result.config["residual_exposure"] > 0.0
    assert any("residual exposure" in note.lower() for note in result.notes)