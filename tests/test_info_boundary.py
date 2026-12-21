"""APEX-003 reproduction/adversarial tests: information isolation.

Strategies must not reach future bars, broker internals, or arbitrary
execution prices, in either the backtest or the paper engine.
"""

from __future__ import annotations

import inspect

import pandas as pd
import pytest

from apex.backtest.engine import run_backtest
from apex.backtest.panel import build_panel
from apex.paper import Fill, Order, PaperBroker, PaperEngine, Rejection


def _panel(opens, closes, symbol="A"):
    bars = len(opens)
    return build_panel(
        pd.DataFrame(
            {
                "timestamp": pd.date_range("2024-01-01", periods=bars, freq="h"),
                "open": opens,
                "high": [max(o, c) + 1.0 for o, c in zip(opens, closes)],
                "low": [min(o, c) - 1.0 for o, c in zip(opens, closes)],
                "close": closes,
                "volume": [1000.0] * bars,
                "symbol": symbol,
                "timeframe": "1h",
            }
        )
    )


def test_panel_view_exposes_no_future_bars():
    panel = _panel([100.0, 200.0, 300.0, 400.0], [110.0, 210.0, 310.0, 410.0])
    view = panel.view(1)
    assert not hasattr(view, "panel")
    assert len(view.close) == 2
    assert float(view.close["A"].max()) == pytest.approx(210.0)
    assert len(view.timestamps) == 2
    assert view.symbols() == ["A"]
    assert view.timestamp == int(panel.timestamps[1])
    # Mutating the view must not mutate the underlying panel.
    view.close.iloc[0, 0] = -999.0
    assert float(panel.close.iloc[0, 0]) == pytest.approx(110.0)


def test_future_peeking_backtest_strategy_cannot_reach_future():
    panel = _panel([100.0] * 6, [100.0, 101.0, 102.0, 103.0, 104.0, 1000.0])
    attempts = []

    def peeking(history):
        for expr in (
            lambda: history.panel.close,
            lambda: history.close.iloc[history.current_index + 1],
        ):
            try:
                attempts.append(expr())
            except Exception as exc:  # noqa: BLE001 - recording the refusal
                attempts.append(type(exc).__name__)
        return 0.0

    run_backtest(panel, peeking, initial_equity=10_000.0)
    assert attempts, "strategy was never called"
    assert all(isinstance(a, str) for a in attempts), attempts


def test_paper_decision_fills_at_next_bar_open_not_same_bar_close():
    panel = _panel([100.0, 200.0, 300.0], [110.0, 210.0, 310.0])

    def strategy(prices, context):
        if context.index == 0:
            return Order("A", "buy", 1.0, order_id="buy-0")
        if context.index == 1:
            return Order("A", "sell", 1.0, order_id="sell-1")
        return None

    result = PaperEngine(
        initial_cash=10_000.0, fee_bps=0.0, slippage_bps=0.0
    ).run(panel, strategy=strategy)

    assert [f.order_id for f in result.fills] == ["buy-0", "sell-1"]
    assert result.fills[0].price == pytest.approx(200.0)  # open of bar 1
    assert result.fills[1].price == pytest.approx(300.0)  # open of bar 2
    assert int(result.fills[0].timestamp) == int(panel.timestamps[1])


def test_paper_order_on_final_bar_expires_without_fill():
    panel = _panel([100.0, 200.0], [110.0, 210.0])

    def strategy(prices, context):
        if context.index == 1:
            return Order("A", "buy", 1.0, order_id="too-late")
        return None

    result = PaperEngine(
        initial_cash=10_000.0, fee_bps=0.0, slippage_bps=0.0
    ).run(panel, strategy=strategy)
    assert result.fills == []
    assert len(result.rejections) == 1
    assert "next bar" in result.rejections[0].reason


def test_paper_context_exposes_no_broker_and_snapshot_is_immutable():
    panel = _panel([100.0, 200.0, 300.0], [110.0, 210.0, 310.0])
    seen = {}

    def strategy(prices, context):
        seen["has_broker"] = hasattr(context, "broker")
        try:
            context.prices["A"] = 1.0
            seen["prices_mutable"] = True
        except TypeError:
            seen["prices_mutable"] = False
        if context.index == 0:
            return Order("A", "buy", 1.0, order_id="buy-0")
        if context.index == 1:
            pos = context.position("A")
            pos.quantity = 999.0  # mutating the snapshot copy
            seen["cash_at_1"] = context.cash
            seen["equity_at_1"] = context.equity()
        return None

    engine = PaperEngine(initial_cash=10_000.0, fee_bps=0.0, slippage_bps=0.0)
    result = engine.run(panel, strategy=strategy)
    assert seen["has_broker"] is False
    assert seen["prices_mutable"] is False
    assert len(result.fills) == 1
    # Snapshot mutation did not reach the ledger.
    assert engine.broker.get_position("A").quantity == pytest.approx(1.0)
    assert seen["cash_at_1"] == pytest.approx(10_000.0 - 200.0)


def test_paper_context_submit_queues_for_next_bar_and_rejects_price_dictation():
    panel = _panel([100.0, 200.0, 300.0], [110.0, 210.0, 310.0])
    seen = {}

    def strategy(prices, context):
        if context.index == 0:
            seen["queued"] = context.submit(Order("A", "buy", 1.0, order_id="q-0"))
            seen["cash_same_bar"] = context.cash
            with pytest.raises(TypeError):
                context.order("A", "buy", 1.0, price=1.0)
            return {"symbol": "A", "side": "buy", "quantity": 1.0, "price": 1.0}
        return None

    result = PaperEngine(
        initial_cash=10_000.0, fee_bps=0.0, slippage_bps=0.0
    ).run(panel, strategy=strategy)
    assert seen["cash_same_bar"] == pytest.approx(10_000.0)  # not yet filled
    fills = [f for f in result.fills if f.order_id == "q-0"]
    assert len(fills) == 1
    assert fills[0].price == pytest.approx(200.0)
    # The price-dictating dict order was rejected, never filled at 1.0.
    assert all(f.price != pytest.approx(1.0) for f in result.fills)
    assert result.rejections


def test_broker_public_api_has_no_reference_price_parameter():
    for method in (PaperBroker.submit_order, PaperBroker.buy, PaperBroker.sell):
        assert "price" not in inspect.signature(method).parameters
    broker = PaperBroker(
        initial_cash=10_000.0, prices={"A": 100.0}, fee_bps=0.0, slippage_bps=0.0
    )
    with pytest.raises(TypeError):
        broker.submit_order(Order("A", "buy", 1.0), price=1.0)  # type: ignore[call-arg]
    fill = broker.submit_order(Order("A", "buy", 1.0, order_id="ok-1"))
    assert isinstance(fill, Fill)
    assert fill.price == pytest.approx(100.0)


def test_paper_limit_order_evaluated_at_next_bar_open():
    panel = _panel([100.0, 200.0, 300.0], [110.0, 210.0, 310.0])

    def strategy(prices, context):
        if context.index == 0:
            return Order(
                "A", "buy", 1.0, order_type="limit", limit_price=150.0,
                order_id="limit-0",
            )
        return None

    result = PaperEngine(
        initial_cash=10_000.0, fee_bps=0.0, slippage_bps=0.0
    ).run(panel, strategy=strategy)
    # Next open (200) is above the 150 limit: no fill, persisted rejection.
    assert result.fills == []
    assert len(result.rejections) == 1
    assert isinstance(result.rejections[0], Rejection)
    assert "limit" in result.rejections[0].reason
