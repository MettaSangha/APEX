"""Regression tests for paper order lifecycle and ledger consistency.

The contract is a tombstone contract: rejected orders persist as terminal
records with a reason and timestamp, order IDs are idempotency keys, and a
rejected ID cannot be executed later by a duplicate or a price/cash change.
"""

from __future__ import annotations

import sqlite3

import pandas as pd
import pytest

from apex.paper import Fill, Order, PaperBroker, PaperEngine, PaperLedger, Rejection
from apex.paper.models import PaperOrderError


def test_rejected_order_is_persisted_as_tombstone():
    broker = PaperBroker(initial_cash=1_000.0, fee_bps=0.0, slippage_bps=0.0)
    order = Order("A", "buy", 11.0, order_id="rejected-1")

    result = broker.submit_order(order, price=100.0)

    assert isinstance(result, Rejection)
    assert result.reason == "insufficient funds"
    assert result.persisted is True
    assert broker.get_cash() == pytest.approx(1_000.0)
    assert broker.get_position("A").is_flat

    orders = broker.get_orders()
    assert len(orders) == 1
    stored = orders[0]
    assert stored["order_id"] == "rejected-1"
    assert stored["status"] == "rejected"
    assert stored["rejection_reason"] == "insufficient funds"
    assert stored["quantity"] == pytest.approx(11.0)
    assert broker.get_fills("rejected-1") == []

    rejections = broker.get_rejections()
    assert len(rejections) == 1
    assert rejections[0].order_id == "rejected-1"
    assert rejections[0].status == "rejected"
    assert rejections[0].reason == "insufficient funds"
    assert broker.snapshot()["orders"][0]["status"] == "rejected"


def test_limit_rejection_is_persisted_and_not_retried_after_price_move():
    prices = {"A": 100.0}
    broker = PaperBroker(
        initial_cash=1_000.0, prices=prices, fee_bps=0.0, slippage_bps=0.0
    )
    order = Order(
        "A", "buy", 1.0, order_type="limit", limit_price=90.0, order_id="limit-1"
    )

    first = broker.submit_order(order)
    assert isinstance(first, Rejection)
    assert first.reason == "limit price not crossed"
    assert first.persisted is True
    assert broker.get_orders()[0]["status"] == "rejected"

    # A fresh order would fill at the new price, but the same order ID must
    # stay rejected and must not be revalidated against the new market.
    prices["A"] = 80.0
    second = broker.submit_order(
        Order("A", "buy", 1.0, order_type="limit", limit_price=90.0, order_id="limit-1")
    )
    assert isinstance(second, Rejection)
    assert second.reason == "limit price not crossed"
    assert second.persisted is True
    assert broker.get_cash() == pytest.approx(1_000.0)
    assert broker.get_position("A").is_flat
    assert len(broker.get_orders()) == 1
    assert len(broker.get_fills()) == 0


def test_oversell_rejection_is_persisted():
    broker = PaperBroker(initial_cash=1_000.0, fee_bps=0.0, slippage_bps=0.0)
    broker.submit_order(Order("A", "buy", 2.0, order_id="buy-2"), price=100.0)

    result = broker.submit_order(Order("A", "sell", 3.0, order_id="sell-3"), price=100.0)

    assert isinstance(result, Rejection)
    assert result.reason == "insufficient quantity"
    assert result.persisted is True
    orders = {order["order_id"]: order for order in broker.get_orders()}
    assert orders["buy-2"]["status"] == "filled"
    assert orders["sell-3"]["status"] == "rejected"
    assert orders["sell-3"]["rejection_reason"] == "insufficient quantity"
    assert len(broker.get_fills()) == 1
    assert broker.get_position("A").quantity == pytest.approx(2.0)
    assert broker.get_cash() == pytest.approx(800.0)


def test_rejected_order_survives_restart_and_stays_rejected(tmp_path):
    path = tmp_path / "paper.db"
    first = PaperBroker(
        initial_cash=1_000.0, prices={"A": 100.0}, ledger_path=path
    )
    order = Order(
        "A", "buy", 1.0, order_type="limit", limit_price=90.0, order_id="r1"
    )
    result = first.submit_order(order)
    assert isinstance(result, Rejection)
    assert result.persisted is True
    first.ledger.close()

    # A different initial cash and a market that would now allow the order must
    # not resurrect the rejected ID.
    second = PaperBroker(
        initial_cash=999_999.0, prices={"A": 80.0}, ledger_path=path
    )
    try:
        assert second.get_cash() == pytest.approx(1_000.0)
        stored = second.get_order("r1")
        assert stored is not None
        assert stored["status"] == "rejected"
        assert stored["rejection_reason"] == "limit price not crossed"

        again = second.submit_order(
            Order("A", "buy", 1.0, order_type="limit", limit_price=90.0, order_id="r1")
        )
        assert isinstance(again, Rejection)
        assert again.reason == "limit price not crossed"
        assert again.persisted is True
        assert second.get_cash() == pytest.approx(1_000.0)
        assert second.get_position("A").is_flat
        assert len(second.get_orders()) == 1
        assert len(second.get_fills()) == 0
    finally:
        second.ledger.close()


def test_filled_order_duplicate_after_restart_is_idempotent(tmp_path):
    path = tmp_path / "paper.db"
    first = PaperBroker(
        initial_cash=10_000.0,
        prices={"A": 100.0},
        ledger_path=path,
        slippage_bps=0.0,
        fee_bps=0.0,
    )
    fill = first.submit_order(Order("A", "buy", 10.0, order_id="f1"), price=100.0)
    assert isinstance(fill, Fill)
    first.ledger.close()

    second = PaperBroker(
        initial_cash=1.0,
        prices={"A": 100.0},
        ledger_path=path,
        slippage_bps=0.0,
    )
    try:
        again = second.submit_order(
            Order("A", "buy", 10.0, order_id="f1"), price=100.0
        )
        assert isinstance(again, Fill)
        assert again.order_id == "f1"
        assert second.get_cash() == pytest.approx(9_000.0)
        assert second.get_position("A").quantity == pytest.approx(10.0)
        assert len(second.get_fills()) == 1
        assert len(second.get_orders()) == 1
        assert second.get_orders()[0]["status"] == "filled"
    finally:
        second.ledger.close()


@pytest.mark.parametrize("original_kind", ["filled", "rejected"])
def test_conflicting_duplicate_order_id_does_not_modify_original(original_kind):
    if original_kind == "filled":
        broker = PaperBroker(initial_cash=10_000.0)
        first = broker.submit_order(Order("A", "buy", 1.0, order_id="x"), price=100.0)
        assert isinstance(first, Fill)
        original_quantity = 1.0
        original_status = "filled"
    else:
        broker = PaperBroker(initial_cash=10_000.0)
        first = broker.submit_order(
            Order(
                "A",
                "buy",
                11.0,
                order_type="limit",
                limit_price=90.0,
                order_id="x",
            ),
            price=100.0,
        )
        assert isinstance(first, Rejection)
        assert first.reason == "limit price not crossed"
        original_quantity = 11.0
        original_status = "rejected"

    before_cash = broker.get_cash()
    before_position = broker.get_position("A").quantity

    conflict = broker.submit_order(Order("B", "buy", 5.0, order_id="x"), price=100.0)

    assert isinstance(conflict, Rejection)
    assert "different payload" in conflict.reason
    assert conflict.persisted is False
    assert len(broker.get_orders()) == 1
    assert broker.get_orders()[0]["order_id"] == "x"
    assert broker.get_orders()[0]["quantity"] == pytest.approx(original_quantity)
    assert broker.get_orders()[0]["status"] == original_status
    assert broker.get_cash() == pytest.approx(before_cash)
    assert broker.get_position("A").quantity == pytest.approx(before_position)
    assert broker.get_position("B").is_flat


def test_rejection_and_fill_ledger_reconcile():
    broker = PaperBroker(
        initial_cash=1_000.0, fee_bps=10.0, slippage_bps=0.0
    )
    broker.submit_order(Order("A", "buy", 2.0, order_id="b2"), price=100.0)
    rejected = broker.submit_order(Order("A", "sell", 3.0, order_id="s3"), price=100.0)
    assert isinstance(rejected, Rejection)
    broker.submit_order(Order("A", "buy", 1.0, order_id="b1"), price=110.0)

    orders = broker.get_orders()
    assert len(orders) == 3
    assert {order["status"] for order in orders} == {"filled", "rejected"}
    assert len(broker.get_fills()) == 2
    assert len(broker.get_rejections()) == 1
    assert broker.get_cash() == pytest.approx(
        1_000.0 + sum(fill.cash_flow for fill in broker.get_fills())
    )
    assert broker.get_position("A").quantity == pytest.approx(
        sum(fill.signed_quantity for fill in broker.get_fills())
    )

    for order in orders:
        fills = broker.get_fills(order["order_id"])
        if order["status"] == "filled":
            assert len(fills) >= 1
            assert order["rejection_reason"] is None
        elif order["status"] == "rejected":
            assert fills == []
            assert order["rejection_reason"]
        else:
            pytest.fail(f"unexpected order status {order['status']!r}")


def test_engine_result_and_ledger_reject_consistent():
    index = pd.date_range("2026-01-01", periods=3, freq="D")
    bars = pd.DataFrame({"A": [100.0, 100.0, 100.0]}, index=index)

    def strategy(prices, context):
        if context.index == 0:
            return Order("A", "buy", 11.0, order_id="bad")
        if context.index == 1:
            return Order("A", "buy", 1.0, order_id="good")
        return None

    broker = PaperBroker(initial_cash=1_000.0, fee_bps=0.0, slippage_bps=0.0)
    engine = PaperEngine(broker=broker, strategy=strategy)
    result = engine.run(bars)

    assert [fill.order_id for fill in result.fills] == ["good"]
    assert [
        (rejection.order_id, rejection.reason, rejection.persisted)
        for rejection in result.rejections
    ] == [("bad", "insufficient funds", True)]
    assert [order.order_id for order in result.orders] == ["good"]

    statuses = {order["order_id"]: order["status"] for order in broker.get_orders()}
    assert statuses == {"bad": "rejected", "good": "filled"}
    assert broker.get_cash() == pytest.approx(900.0)
    assert broker.get_position("A").quantity == pytest.approx(1.0)


def test_engine_deduplicates_resubmitted_rejections():
    index = pd.date_range("2026-01-01", periods=3, freq="D")
    bars = pd.DataFrame({"A": [100.0, 100.0, 100.0]}, index=index)

    def strategy(prices, context):
        if context.index == 1:
            return Order("A", "buy", 1.0, order_id="good")
        return Order("A", "buy", 11.0, order_id="bad")

    broker = PaperBroker(initial_cash=1_000.0, fee_bps=0.0, slippage_bps=0.0)
    result = PaperEngine(broker=broker, strategy=strategy).run(bars)

    assert [rejection.order_id for rejection in result.rejections] == ["bad"]
    assert [fill.order_id for fill in result.fills] == ["good"]
    statuses = {order["order_id"]: order["status"] for order in broker.get_orders()}
    assert statuses == {"bad": "rejected", "good": "filled"}
    assert broker.get_cash() == pytest.approx(900.0)


def test_engine_prefers_durable_rejection_over_conflict():
    index = pd.date_range("2026-01-01", periods=3, freq="D")
    bars = pd.DataFrame({"A": [100.0, 100.0, 100.0]}, index=index)
    broker = PaperBroker(initial_cash=1_000.0, fee_bps=0.0, slippage_bps=0.0)
    original = Order(
        "A", "buy", 11.0, order_type="limit", limit_price=90.0, order_id="x"
    )
    first = broker.submit_order(original, price=100.0)
    assert isinstance(first, Rejection)

    def strategy(prices, context):
        if context.index == 0:
            # A transient conflict for the already-rejected ID.
            return Order("B", "buy", 1.0, order_id="x")
        if context.index == 1:
            # The durable original rejection for the same ID.
            return Order(
                "A", "buy", 11.0, order_type="limit", limit_price=90.0, order_id="x"
            )
        return None

    result = PaperEngine(broker=broker, strategy=strategy).run(bars)

    assert len(result.rejections) == 1
    rejection = result.rejections[0]
    assert rejection.order_id == "x"
    assert rejection.reason == "limit price not crossed"
    assert rejection.persisted is True
    assert {order["order_id"]: order["status"] for order in broker.get_orders()} == {
        "x": "rejected"
    }


def test_legacy_statusless_orders_are_migrated_to_terminal_states(tmp_path):
    path = tmp_path / "legacy.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE orders (
            order_id TEXT PRIMARY KEY,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            quantity REAL NOT NULL,
            order_type TEXT NOT NULL,
            limit_price REAL,
            reduce_only INTEGER NOT NULL DEFAULT 0,
            timestamp TEXT,
            strategy TEXT,
            metadata TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE fills (
            fill_id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            quantity REAL NOT NULL,
            price REAL NOT NULL,
            fees REAL NOT NULL,
            slippage REAL NOT NULL,
            timestamp TEXT,
            status TEXT NOT NULL
        );
        CREATE TABLE cash (id INTEGER PRIMARY KEY CHECK (id = 1), amount REAL NOT NULL);
        CREATE TABLE positions (
            symbol TEXT PRIMARY KEY,
            quantity REAL NOT NULL,
            average_cost REAL NOT NULL,
            realized_pnl REAL NOT NULL DEFAULT 0
        );
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO cash VALUES (1, 500.0);
        INSERT INTO meta VALUES ('initial_cash', '1000.0');
        INSERT INTO orders VALUES (
            'old-filled', 'A', 'buy', 1.0, 'market', NULL, 0,
            NULL, NULL, NULL, '2026-01-01T00:00:00Z'
        );
        INSERT INTO fills
            (order_id, symbol, side, quantity, price, fees, slippage, timestamp, status)
        VALUES (
            'old-filled', 'A', 'buy', 1.0, 100.0, 0.0, 0.0,
            '2026-01-01T00:00:00Z', 'filled'
        );
        INSERT INTO positions VALUES ('A', 1.0, 100.0, 0.0);
        INSERT INTO orders VALUES (
            'old-orphan', 'B', 'sell', 1.0, 'market', NULL, 0,
            NULL, NULL, NULL, '2026-01-01T00:00:00Z'
        );
        """
    )
    conn.commit()
    conn.close()

    ledger = PaperLedger(path)
    try:
        orders = {order["order_id"]: order for order in ledger.get_orders()}
        assert orders["old-filled"]["status"] == "filled"
        assert orders["old-orphan"]["status"] == "rejected"
        assert "legacy" in orders["old-orphan"]["rejection_reason"]
        assert ledger.get_cash() == pytest.approx(500.0)
        assert ledger.get_position("A").quantity == pytest.approx(1.0)
        assert ledger.get_position("B").is_flat
        assert len(ledger.get_rejections()) == 1

        ledger.close()
        reopened = PaperLedger(path)
        try:
            assert {
                order["order_id"]: order["status"]
                for order in reopened.get_orders()
            } == {"old-filled": "filled", "old-orphan": "rejected"}
        finally:
            reopened.close()
    finally:
        ledger.close()


def test_failed_fill_commit_rolls_back_without_accepted_order(tmp_path):
    path = tmp_path / "rollback.db"
    broker = PaperBroker(
        initial_cash=1_000.0, prices={"A": 100.0}, ledger_path=path
    )
    broker.ledger._conn.execute(
        "CREATE TRIGGER fail_fill BEFORE INSERT ON fills "
        "BEGIN SELECT RAISE(ABORT, 'boom'); END"
    )

    result = broker.submit_order(Order("A", "buy", 1.0, order_id="f1"))

    assert isinstance(result, Rejection)
    assert result.reason == "boom"
    assert result.persisted is False
    assert broker.get_orders() == []
    assert broker.get_fills() == []
    assert broker.get_cash() == pytest.approx(1_000.0)
    assert broker.get_position("A").is_flat
    broker.ledger.close()


def test_rejected_order_conflict_after_restart(tmp_path):
    path = tmp_path / "paper.db"
    first = PaperBroker(
        initial_cash=1_000.0, prices={"A": 100.0}, ledger_path=path
    )
    original = Order(
        "A", "buy", 11.0, order_type="limit", limit_price=90.0, order_id="r1"
    )
    result = first.submit_order(original)
    assert isinstance(result, Rejection)
    first.ledger.close()

    second = PaperBroker(
        initial_cash=999_999.0, prices={"A": 80.0}, ledger_path=path
    )
    try:
        before = second.get_order("r1")
        assert before is not None
        assert before["status"] == "rejected"

        conflict = second.submit_order(Order("B", "buy", 1.0, order_id="r1"), price=80.0)
        assert isinstance(conflict, Rejection)
        assert "different payload" in conflict.reason
        assert conflict.persisted is False

        stored = second.get_order("r1")
        assert stored is not None
        assert stored["status"] == "rejected"
        assert stored["symbol"] == "A"
        assert stored["quantity"] == pytest.approx(11.0)
        assert second.get_cash() == pytest.approx(1_000.0)
        assert second.get_position("A").is_flat
        assert second.get_position("B").is_flat
        assert len(second.get_orders()) == 1
    finally:
        second.ledger.close()


def test_failed_fill_retry_executes_once(tmp_path):
    path = tmp_path / "retry.db"
    broker = PaperBroker(
        initial_cash=1_000.0,
        prices={"A": 100.0},
        ledger_path=path,
        fee_bps=0.0,
        slippage_bps=0.0,
    )
    broker.ledger._conn.execute(
        "CREATE TRIGGER fail_fill BEFORE INSERT ON fills "
        "BEGIN SELECT RAISE(ABORT, 'boom'); END"
    )

    failed = broker.submit_order(Order("A", "buy", 1.0, order_id="retry-1"))
    assert isinstance(failed, Rejection)
    assert failed.persisted is False
    assert broker.get_orders() == []
    assert broker.get_fills() == []

    broker.ledger._conn.execute("DROP TRIGGER fail_fill")
    retried = broker.submit_order(Order("A", "buy", 1.0, order_id="retry-1"))

    assert isinstance(retried, Fill)
    assert retried.order_id == "retry-1"
    assert len(broker.get_orders()) == 1
    assert len(broker.get_fills()) == 1
    assert broker.get_cash() == pytest.approx(900.0)
    assert broker.get_position("A").quantity == pytest.approx(1.0)
    broker.ledger.close()


def test_record_order_is_payload_comparing_idempotent():
    ledger = PaperLedger(initial_cash=1_000.0)
    order = Order("A", "buy", 1.0, order_id="low-1")
    ledger.record_order(order)
    ledger.record_order(order)
    with pytest.raises(PaperOrderError):
        ledger.record_order(Order("B", "buy", 1.0, order_id="low-1"))
    orders = ledger.get_orders()
    assert len(orders) == 1
    assert orders[0]["order_id"] == "low-1"
    assert orders[0]["status"] == "accepted"
    ledger.close()


def test_migration_preserves_post_migration_accepted_order(tmp_path):
    path = tmp_path / "accepted.db"
    first = PaperLedger(path, initial_cash=1_000.0)
    first.record_order(Order("A", "buy", 1.0, order_id="accepted-1"))
    first.close()

    reopened = PaperLedger(path, initial_cash=1_000.0)
    try:
        stored = reopened.get_order("accepted-1")
        assert stored is not None
        assert stored["status"] == "accepted"
        assert reopened.get_orders()[0]["status"] == "accepted"
        assert reopened.get_fills() == []
        assert reopened.get_cash() == pytest.approx(1_000.0)
    finally:
        reopened.close()


def test_record_fill_rejects_second_fill_and_mismatch():
    ledger = PaperLedger(initial_cash=1_000.0)
    order = Order("A", "buy", 1.0, order_id="fill-1")
    fill = Fill(order_id="fill-1", symbol="A", side="buy", quantity=1.0, price=100.0)
    ledger.record_filled_order(order, fill)
    assert ledger.get_cash() == pytest.approx(900.0)

    with pytest.raises(PaperOrderError):
        ledger.record_fill(fill)
    assert len(ledger.get_fills("fill-1")) == 1
    assert ledger.get_cash() == pytest.approx(900.0)

    with pytest.raises(PaperOrderError):
        ledger.record_filled_order(
            Order("A", "buy", 1.0, order_id="bad-fill"),
            Fill(
                order_id="bad-fill",
                symbol="B",
                side="sell",
                quantity=5.0,
                price=100.0,
            ),
        )
    assert [order["order_id"] for order in ledger.get_orders()] == ["fill-1"]
    assert len(ledger.get_fills()) == 1
    assert ledger.get_cash() == pytest.approx(900.0)


def test_record_fill_rejects_mismatched_fill_for_accepted_order():
    ledger = PaperLedger(initial_cash=1_000.0)
    ledger.record_order(Order("A", "buy", 2.0, order_id="fill-mismatch"))
    with pytest.raises(PaperOrderError):
        ledger.record_fill(
            Fill(
                order_id="fill-mismatch",
                symbol="A",
                side="sell",
                quantity=2.0,
                price=100.0,
            )
        )
    stored = ledger.get_order("fill-mismatch")
    assert stored is not None
    assert stored["status"] == "accepted"
    assert ledger.get_fills("fill-mismatch") == []
    assert ledger.get_cash() == pytest.approx(1_000.0)
    ledger.close()


def test_record_order_does_not_resurrect_terminal_order():
    ledger = PaperLedger(initial_cash=1_000.0)
    order = Order("A", "buy", 1.0, order_id="terminal-1")
    ledger.record_rejected_order(order, "do not execute")
    ledger.record_order(order)
    stored = ledger.get_order("terminal-1")
    assert stored is not None
    assert stored["status"] == "rejected"
    assert stored["rejection_reason"] == "do not execute"
    assert ledger.get_cash() == pytest.approx(1_000.0)
    ledger.close()


def test_failed_cash_update_rolls_back_fill_and_order(tmp_path):
    path = tmp_path / "cash-rollback.db"
    broker = PaperBroker(
        initial_cash=1_000.0,
        prices={"A": 100.0},
        ledger_path=path,
        fee_bps=0.0,
        slippage_bps=0.0,
    )
    broker.ledger._conn.execute(
        "CREATE TRIGGER fail_cash BEFORE UPDATE OF amount ON cash "
        "BEGIN SELECT RAISE(ABORT, 'cash-boom'); END"
    )

    failed = broker.submit_order(Order("A", "buy", 1.0, order_id="cash-fail"))
    assert isinstance(failed, Rejection)
    assert failed.reason == "cash-boom"
    assert failed.persisted is False
    assert broker.get_orders() == []
    assert broker.get_fills() == []
    assert broker.get_positions() == {}
    assert broker.get_cash() == pytest.approx(1_000.0)
    broker.ledger.close()


def test_fills_unique_index_and_duplicate_precheck(tmp_path) -> None:
    """A7: one fill per order at the DB level; duplicates fail closed on open."""
    import sqlite3

    import pytest

    from apex.paper.ledger import PaperLedger
    from apex.paper.models import PaperOrderError

    path = tmp_path / "ledger.sqlite3"
    ledger = PaperLedger(str(path))
    conn = ledger._conn
    conn.execute(
        "INSERT INTO orders(order_id, symbol, side, quantity, order_type, created_at) "
        "VALUES ('O1','AAA/USD','buy',1.0,'market','2026-01-01T00:00:00Z')"
    )
    entries = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_fills_order_id'"
    ).fetchone()
    assert entries is not None, "unique index on fills(order_id) missing"

    fill_cols = "order_id, symbol, side, quantity, price, fees, slippage, status"
    conn.execute(
        f"INSERT INTO fills({fill_cols}) "
        "VALUES ('O1','AAA/USD','buy',1.0,100.0,0.0,0.0,'filled')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            f"INSERT INTO fills({fill_cols}) "
            "VALUES ('O1','AAA/USD','buy',1.0,100.0,0.0,0.0,'filled')"
        )
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM fills WHERE order_id='O1'").fetchone()[0] == 1
    ledger.close()

    # Simulate a pre-existing double-count: reopening must fail closed.
    ledger2 = PaperLedger(str(path))
    conn2 = ledger2._conn
    conn2.execute("DROP INDEX idx_fills_order_id")
    conn2.execute(
        f"INSERT INTO fills({fill_cols}) "
        "VALUES ('O1','AAA/USD','buy',1.0,100.0,0.0,0.0,'filled')"
    )
    conn2.commit()
    ledger2.close()
    with pytest.raises(PaperOrderError, match="duplicate"):
        PaperLedger(str(path))
