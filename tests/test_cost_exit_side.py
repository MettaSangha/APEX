"""Regression tests for exit cost side accounting.

An exit is the opposite side of the opening position.  Using the position
side in ``_ExecutionBook._close`` made long exits look like buys and short
exits look like sells, which changed the exit execution price and fee.
"""

from __future__ import annotations

import apex.backtest.engine as engine
from apex.backtest.engine import CostModel, RiskConfig, run_backtest, synthetic_panel


def _record_cost_sides(monkeypatch) -> list[int]:
    calls: list[int] = []
    original = engine.CostModel.execute

    def wrapper(cost_model, desired_quantity, open_price, bar_volume, side):
        calls.append(int(side))
        # Large volume keeps impact ~0 so this test isolates side accounting,
        # not the liquidity cap.
        return original(cost_model, desired_quantity, open_price, bar_volume, side)

    monkeypatch.setattr(engine.CostModel, "execute", wrapper)
    return calls


def _cost_model() -> CostModel:
    return CostModel(
        fee_bps=10.0,
        spread_bps=2.0,
        slippage_bps=3.0,
        impact_coef_bps=5.0,
    )


def test_long_exit_uses_sell_side_cost(monkeypatch) -> None:
    panel = synthetic_panel(bars=12, symbols=["AAA/USD"], seed=11)

    def strategy(view):
        return 1.0 if len(view.close) < 5 else 0.0

    calls = _record_cost_sides(monkeypatch)
    run_backtest(
        panel,
        strategy,
        initial_equity=10_000.0,
        cost_model=_cost_model(),
        risk_config=RiskConfig(),
    )

    assert calls, "expected cost calls"
    assert calls[-1] == -1, f"long exit must use the sell side, got {calls[-1]}: {calls}"


def test_short_exit_uses_buy_side_cost(monkeypatch) -> None:
    panel = synthetic_panel(bars=12, symbols=["AAA/USD"], seed=11)

    def strategy(view):
        return -1.0 if len(view.close) < 5 else 0.0

    calls = _record_cost_sides(monkeypatch)
    run_backtest(
        panel,
        strategy,
        initial_equity=10_000.0,
        cost_model=_cost_model(),
        risk_config=RiskConfig(allow_short=True),
    )

    assert calls, "expected cost calls"
    assert calls[-1] == 1, f"short exit must use the buy side, got {calls[-1]}: {calls}"