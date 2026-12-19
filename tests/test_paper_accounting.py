"""Regression tests for paper ledger accounting and portfolio weight caps."""

from __future__ import annotations

import pytest

from apex.paper import Fill, Order, PaperBroker, PaperEngine, Rejection
from apex.portfolio import apply_constraints, rebalance_portfolio


def test_ledger_initial_cash_and_read_model():
    from apex.paper import PaperLedger

    ledger = PaperLedger(initial_cash=1234.5)
    try:
        assert ledger.get_cash() == pytest.approx(1234.5)
        assert ledger.equity() == pytest.approx(1234.5)
        assert ledger.snapshot()["cash"] == pytest.approx(1234.5)
    finally:
        ledger.close()


def test_broker_buy_records_cash_and_position():
    broker = PaperBroker(initial_cash=1_000.0, prices={"BTC/USD": 100.0}, fee_bps=0.0, slippage_bps=0.0)
    fill = broker.submit_order(Order("BTC/USD", "buy", 10.0))

    assert isinstance(fill, Fill)
    assert broker.get_cash() == pytest.approx(0.0)
    position = broker.get_position("BTC/USD")
    assert position.quantity == pytest.approx(10.0)
    assert position.average_cost == pytest.approx(100.0)


def test_duplicate_order_id_is_idempotent():
    broker = PaperBroker(initial_cash=10_000.0, prices={"BTC/USD": 100.0}, fee_bps=0.0, slippage_bps=0.0)
    order = Order("BTC/USD", "buy", 10.0, order_id="dup-1")

    first = broker.submit_order(order)
    second = broker.submit_order(order)

    assert isinstance(first, Fill)
    assert isinstance(second, Fill)
    assert second.order_id == "dup-1"
    assert broker.get_cash() == pytest.approx(9_000.0)
    assert broker.get_position("BTC/USD").quantity == pytest.approx(10.0)
    assert len(broker.get_fills()) == 1
    assert len(broker.get_orders()) == 1


def test_partial_long_close_keeps_original_average_cost():
    prices = {"BTC/USD": 100.0}
    broker = PaperBroker(initial_cash=1_000.0, prices=prices, fee_bps=0.0, slippage_bps=0.0)
    broker.submit_order(Order("BTC/USD", "buy", 10.0))
    prices["BTC/USD"] = 110.0
    broker.submit_order(Order("BTC/USD", "sell", 5.0))

    position = broker.get_position("BTC/USD")
    assert position.quantity == pytest.approx(5.0)
    assert position.average_cost == pytest.approx(100.0)
    assert position.realized_pnl == pytest.approx(50.0)
    assert broker.get_cash() == pytest.approx(550.0)


def test_buy_and_sell_fees_are_both_debited():
        broker = PaperBroker(
            initial_cash=100_000.0, prices={"BTC/USD": 100.0}, fee_bps=100.0, slippage_bps=0.0
        )
        broker.submit_order(Order("BTC/USD", "buy", 1.0))
        broker.submit_order(Order("BTC/USD", "sell", 1.0))

        # One buy fee and one sell fee; the sell fee must be debited, not credited.
        assert broker.get_cash() == pytest.approx(99_998.0)
        assert broker.get_position("BTC/USD").is_flat
        assert broker.get_position("BTC/USD").realized_pnl == pytest.approx(0.0)


def test_partial_short_close_keeps_original_average_cost():
    prices = {"BTC/USD": 100.0}
    broker = PaperBroker(
        initial_cash=1_000.0, prices=prices, fee_bps=0.0, slippage_bps=0.0, allow_short=True
    )
    broker.submit_order(Order("BTC/USD", "sell", 10.0))
    prices["BTC/USD"] = 90.0
    broker.submit_order(Order("BTC/USD", "buy", 5.0))

    position = broker.get_position("BTC/USD")
    assert position.quantity == pytest.approx(-5.0)
    assert position.average_cost == pytest.approx(100.0)
    assert position.realized_pnl == pytest.approx(50.0)
    assert broker.get_cash() == pytest.approx(1_550.0)


def test_long_to_short_flip_establishes_new_average_cost():
    prices = {"BTC/USD": 100.0}
    broker = PaperBroker(
        initial_cash=1_000.0, prices=prices, fee_bps=0.0, slippage_bps=0.0, allow_short=True
    )
    broker.submit_order(Order("BTC/USD", "buy", 5.0))
    prices["BTC/USD"] = 120.0
    broker.submit_order(Order("BTC/USD", "sell", 10.0))

    position = broker.get_position("BTC/USD")
    assert position.quantity == pytest.approx(-5.0)
    assert position.average_cost == pytest.approx(120.0)
    assert position.realized_pnl == pytest.approx(100.0)
    assert broker.get_cash() == pytest.approx(1_700.0)


def test_short_to_long_flip_establishes_new_average_cost():
    prices = {"BTC/USD": 100.0}
    broker = PaperBroker(
        initial_cash=1_000.0, prices=prices, fee_bps=0.0, slippage_bps=0.0, allow_short=True
    )
    broker.submit_order(Order("BTC/USD", "sell", 10.0))
    prices["BTC/USD"] = 90.0
    broker.submit_order(Order("BTC/USD", "buy", 15.0))

    position = broker.get_position("BTC/USD")
    assert position.quantity == pytest.approx(5.0)
    assert position.average_cost == pytest.approx(90.0)
    assert position.realized_pnl == pytest.approx(100.0)


def test_insufficient_cash_is_rejected_without_trade():
    broker = PaperBroker(initial_cash=1_000.0, prices={"BTC/USD": 100.0}, fee_bps=0.0, slippage_bps=0.0)
    result = broker.submit_order(Order("BTC/USD", "buy", 11.0))

    assert isinstance(result, Rejection)
    assert result.reason == "insufficient funds"
    assert broker.get_cash() == pytest.approx(1_000.0)
    assert broker.get_position("BTC/USD").is_flat


def test_oversell_without_shorting_is_rejected():
    broker = PaperBroker(initial_cash=1_000.0, prices={"BTC/USD": 100.0}, fee_bps=0.0, slippage_bps=0.0)
    broker.submit_order(Order("BTC/USD", "buy", 2.0))
    result = broker.submit_order(Order("BTC/USD", "sell", 3.0))

    assert isinstance(result, Rejection)
    assert result.reason == "insufficient quantity"
    assert broker.get_position("BTC/USD").quantity == pytest.approx(2.0)


@pytest.mark.parametrize("max_gross,expected", [(0.5, 0.5), (1.0, 1.0), (2.0, 1.0)])
def test_apply_constraints_gross_cap(max_gross, expected):
    weights = apply_constraints({"A": 1.0, "B": 1.0}, max_gross=max_gross)
    assert weights["A"] == pytest.approx(expected / 2.0)
    assert weights["B"] == pytest.approx(expected / 2.0)
    assert abs(weights.values.sum()) == pytest.approx(expected)


def test_rebalance_portfolio_respects_gross_cap():
    weights = rebalance_portfolio(
        {"A": 1.0}, {"A": 1.0, "B": 1.0}, max_gross=0.5
    )
    assert abs(weights.values.sum()) == pytest.approx(0.5)
    assert weights["A"] == pytest.approx(0.25)
    assert weights["B"] == pytest.approx(0.25)

def test_paper_engine_executes_buy_and_partial_close():
    import pandas as pd

    index = pd.date_range("2024-01-01", periods=5, freq="D")
    bars = pd.DataFrame(
        {"A": [100.0, 100.0, 100.0, 110.0, 110.0], "B": [50.0] * 5},
        index=index,
    )

    def strategy(prices, context):
        if context.index == 0:
            return Order("A", "buy", 10.0)
        if context.index == 3:
            return Order("A", "sell", 5.0)
        return None

    result = PaperEngine(
        initial_cash=1_000.0, fee_bps=0.0, slippage_bps=0.0
    ).run(bars, strategy=strategy)

    assert len(result.fills) == 2
    assert result.rejections == []
    assert result.fills[0].symbol == "A"
    assert result.fills[0].quantity == pytest.approx(10.0)
    assert result.fills[1].price == pytest.approx(110.0)
    assert result.equity.iloc[-1] == pytest.approx(1_100.0)
    final = result.positions.iloc[0]
    assert final["quantity"] == pytest.approx(5.0)
    assert final["average_cost"] == pytest.approx(100.0)
    assert final["realized_pnl"] == pytest.approx(50.0)


def test_order_id_reuse_with_different_symbol_is_rejected():
    broker = PaperBroker(initial_cash=100_000.0, prices={"BTC/USD": 100.0, "ETH/USD": 10.0}, fee_bps=0.0, slippage_bps=0.0)
    first = broker.submit_order(
        Order("BTC/USD", "buy", 1.0, order_id="shared")
    )
    assert isinstance(first, Fill)

    second = broker.submit_order(
        Order("ETH/USD", "buy", 10.0, order_id="shared")
    )
    assert isinstance(second, Rejection)
    assert "different payload" in second.reason
    assert broker.get_position("ETH/USD").is_flat
    assert len(broker.get_orders()) == 1
    assert len(broker.get_fills()) == 1
    assert broker.get_position("BTC/USD").quantity == 1.0


def test_paper_engine_deduplicates_idempotent_resubmissions():
    import pandas as pd

    index = pd.date_range("2026-01-01", periods=6, freq="h")
    bars = pd.DataFrame({"A": [100.0] * 6, "B": [50.0] * 6}, index=index)

    def strategy(prices, context):
        return Order("A", "buy", 1.0, order_id="fixed-1")

    result = PaperEngine(
        initial_cash=1_000.0, fee_bps=0.0, slippage_bps=0.0
    ).run(bars, strategy=strategy)

    assert len(result.fills) == 1
    assert len(result.orders) == 1
    assert result.fills[0].order_id == "fixed-1"
    assert result.orders[0].order_id == "fixed-1"


def test_engine_preserves_multiple_malformed_candidates():
    import pandas as pd

    index = pd.date_range("2026-01-01", periods=3, freq="h")
    bars = pd.DataFrame({"A": [100.0] * 3}, index=index)

    def strategy(prices, context):
        if context.index == 0:
            return [object(), object(), object()]
        return None

    result = PaperEngine(initial_cash=1_000.0).run(bars, strategy=strategy)

    assert len(result.rejections) == 3
    assert all(rejection.order_id.startswith("invalid-") for rejection in result.rejections)
