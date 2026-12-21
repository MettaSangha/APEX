"""APEX-008 accounting invariants: A5 exposure caps, A7 fill uniqueness,
A8 order parsing, plus ledger reconciliation and failure atomicity.

Paper-only. These tests pin the documented semantics:

* caps are hard bounds; when caps cannot absorb the gross target the
  remainder stays in cash instead of violating the cap;
* at most one fill per order, enforced in the schema, with duplicate
  ``record_fill`` an explicit error (broker-level idempotency is separate);
* malformed orders are rejected before any state mutation;
* partial fills are unsupported and fail closed;
* stored cash/positions reconcile against the fill history, and tampered
  state is detected, never silently repaired.
"""

from __future__ import annotations

import math
import random
import sqlite3
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from apex.paper.broker import PaperBroker, Rejection
from apex.paper.engine import PaperEngine, run_paper_backtest
from apex.paper.ledger import PaperLedger
from apex.paper.models import Fill, Order, PaperOrderError, order_from_any
from apex.risk_engine import RiskError, check_exposure_limits, enforce_exposure_limits

EPS = 1e-12


# ---------------------------------------------------------------- A5 caps
def test_a5_renormalization_never_exceeds_max_weight():
    # Pre-fix this returned [0.8333, 0.1667] for max_weight=0.5.
    result = enforce_exposure_limits([0.9, 0.1], max_weight=0.5)
    assert np.all(result <= 0.5 + EPS)
    assert result.sum() == pytest.approx(1.0)
    assert result == pytest.approx([0.5, 0.5])


def test_a5_caps_cannot_absorb_target_leaves_cash():
    # n * max_weight = 0.6 < 1: sum stays below 1, cap is not violated.
    result = enforce_exposure_limits([1.0, 1.0], max_weight=0.3)
    assert result == pytest.approx([0.3, 0.3])
    assert result.sum() == pytest.approx(0.6)
    # A single name cannot exceed the cap even though target is 1.
    assert enforce_exposure_limits([1.0], max_weight=0.4) == pytest.approx([0.4])
    # Zero-weight names stay zero, so one live name caps out alone.
    result = enforce_exposure_limits([1.0, 0.0, 0.0], max_weight=0.5)
    assert result == pytest.approx([0.5, 0.0, 0.0])


def test_a5_max_gross_and_cash_buffer_are_hard_bounds():
    # Pre-fix [0.2, 0.2] with max_gross=0.5 renormalized to sum 1.0.
    result = enforce_exposure_limits([0.2, 0.2], max_gross=0.5)
    assert result.sum() == pytest.approx(0.5)
    result = enforce_exposure_limits(
        [0.9, 0.9], max_weight=0.4, max_gross=0.6, cash_buffer=0.25
    )
    assert np.all(result <= 0.4 + EPS)
    assert result.sum() == pytest.approx(0.45)


def test_a5_already_valid_weights_are_idempotent():
    weights = [0.5, 0.3, 0.2]
    assert enforce_exposure_limits(weights, max_weight=0.5) == pytest.approx(weights)
    result = enforce_exposure_limits([0.6, 0.6, 0.2], max_weight=0.5)
    assert enforce_exposure_limits(result, max_weight=0.5) == pytest.approx(result)


def test_a5_allow_short_caps_magnitude_and_preserves_sign():
    result = enforce_exposure_limits(
        [0.9, -0.9, 0.1], max_weight=0.4, allow_short=True
    )
    assert np.all(np.abs(result) <= 0.4 + EPS)
    assert result[0] > 0 and result[1] < 0 and result[2] > 0
    assert np.abs(result).sum() <= 1.0 + EPS


@pytest.mark.parametrize(
    "weights,kwargs",
    [
        ([], {}),
        ([0.0, 0.0], {}),  # all-zero: documented error, not a zero allocation
        ([0.5, float("nan")], {}),
        ([0.5, float("inf")], {}),
        ([0.5, -0.1], {}),  # negative without allow_short: no silent clip
        ([[0.5, 0.5]], {}),
        (["a", "b"], {}),
        ([True, False], {}),
        ([0.5, 0.5], {"max_weight": 0.0}),
        ([0.5, 0.5], {"max_weight": -0.1}),
        ([0.5, 0.5], {"max_weight": 1.5}),
        ([0.5, 0.5], {"max_weight": float("nan")}),
        ([0.5, 0.5], {"max_weight": float("inf")}),
        ([0.5, 0.5], {"max_gross": 0.0}),
        ([0.5, 0.5], {"max_gross": 1.5}),
        ([0.5, 0.5], {"max_gross": float("nan")}),
        ([0.5, 0.5], {"cash_buffer": 1.0}),
        ([0.5, 0.5], {"cash_buffer": -0.1}),
        ([0.5, 0.5], {"cash_buffer": float("nan")}),
    ],
)
def test_a5_invalid_inputs_fail_closed(weights, kwargs):
    with pytest.raises(RiskError):
        enforce_exposure_limits(weights, **kwargs)


def test_a5_randomized_cap_sum_nonnegativity_invariants():
    rng = random.Random(20261221)
    for _ in range(2000):
        n = rng.randint(1, 12)
        weights = [rng.choice([0.0, rng.random() * 2.0]) for _ in range(n)]
        if all(w == 0.0 for w in weights):
            weights[0] = 1.0
        max_weight = rng.uniform(0.05, 1.0)
        max_gross = rng.choice([None, rng.uniform(0.05, 1.0)])
        cash_buffer = rng.choice([0.0, rng.uniform(0.0, 0.9)])
        result = enforce_exposure_limits(
            weights,
            max_weight=max_weight,
            max_gross=max_gross,
            cash_buffer=cash_buffer,
        )
        target = (1.0 if max_gross is None else max_gross) * (1.0 - cash_buffer)
        assert np.all(result >= 0.0)
        assert np.all(result <= max_weight + EPS)
        assert result.sum() <= target + 1e-9
        assert result.sum() <= 1.0 + EPS
        # Zero-weight names never receive allocation.
        for raw, out in zip(weights, result):
            if raw == 0.0:
                assert out == 0.0
        # Either the target is reached or every live name is at the cap
        # (cash remainder), never anything in between.
        if result.sum() < target - 1e-9:
            for raw, out in zip(weights, result):
                if raw > 0.0:
                    assert out == pytest.approx(max_weight)


def test_a5_randomized_allow_short_invariants():
    rng = random.Random(7)
    for _ in range(500):
        n = rng.randint(1, 8)
        weights = [rng.uniform(-2.0, 2.0) for _ in range(n)]
        if all(abs(w) < 1e-9 for w in weights):
            weights[0] = 1.0
        max_weight = rng.uniform(0.05, 1.0)
        result = enforce_exposure_limits(
            weights, max_weight=max_weight, allow_short=True
        )
        assert np.all(np.abs(result) <= max_weight + EPS)
        assert np.abs(result).sum() <= 1.0 + EPS
        for raw, out in zip(weights, result):
            assert out == 0.0 or math.copysign(1.0, out) == math.copysign(1.0, raw)


# ------------------------------------------------------- A7 fill uniqueness
def _filled_ledger(path=None):
    ledger = PaperLedger(path, initial_cash=1_000.0)
    order = Order("A", "buy", 1.0, order_id="o1")
    fill = Fill(order_id="o1", symbol="A", side="buy", quantity=1.0, price=100.0)
    ledger.record_filled_order(order, fill)
    return ledger, order, fill


def test_a7_new_schema_has_unique_order_id(tmp_path):
    path = tmp_path / "ledger.db"
    ledger, _, fill = _filled_ledger(path)
    ledger.close()
    conn = sqlite3.connect(path)
    try:
        schema = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='fills'"
        ).fetchone()[0]
        assert "UNIQUE" in schema.upper()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO fills (order_id, symbol, side, quantity, price,"
                " fees, slippage, timestamp, status)"
                " VALUES ('o1', 'A', 'buy', 1.0, 100.0, 0, 0, NULL, 'filled')"
            )
    finally:
        conn.close()


def test_a7_duplicate_record_fill_is_explicit_error_same_and_second_instance(tmp_path):
    path = tmp_path / "ledger.db"
    ledger, _, fill = _filled_ledger(path)
    with pytest.raises(PaperOrderError):
        ledger.record_fill(fill)
    second = PaperLedger(path)
    try:
        with pytest.raises(PaperOrderError):
            second.record_fill(fill)
        # State unchanged by either duplicate attempt.
        assert len(second.get_fills()) == 1
        assert second.get_cash() == pytest.approx(900.0)
        assert second.get_position("A").quantity == pytest.approx(1.0)
    finally:
        second.close()
        ledger.close()


def _legacy_db(path, *, duplicate_fills: bool):
    """Pre-APEX-008 schema: no UNIQUE(order_id), no order status column."""
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE orders (
            order_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, side TEXT NOT NULL,
            quantity REAL NOT NULL, order_type TEXT NOT NULL, limit_price REAL,
            reduce_only INTEGER NOT NULL DEFAULT 0, timestamp TEXT,
            strategy TEXT, metadata TEXT, created_at TEXT NOT NULL
        );
        CREATE TABLE fills (
            fill_id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT NOT NULL,
            symbol TEXT NOT NULL, side TEXT NOT NULL, quantity REAL NOT NULL,
            price REAL NOT NULL, fees REAL NOT NULL, slippage REAL NOT NULL,
            timestamp TEXT, status TEXT NOT NULL
        );
        CREATE TABLE cash (id INTEGER PRIMARY KEY CHECK (id = 1), amount REAL NOT NULL);
        CREATE TABLE positions (
            symbol TEXT PRIMARY KEY, quantity REAL NOT NULL,
            average_cost REAL NOT NULL, realized_pnl REAL NOT NULL DEFAULT 0
        );
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO cash VALUES (1, 900.0);
        INSERT INTO meta VALUES ('initial_cash', '1000.0');
        INSERT INTO orders VALUES (
            'old-1', 'A', 'buy', 1.0, 'market', NULL, 0,
            NULL, NULL, NULL, '2026-01-01T00:00:00Z'
        );
        INSERT INTO fills
            (order_id, symbol, side, quantity, price, fees, slippage, timestamp, status)
        VALUES ('old-1', 'A', 'buy', 1.0, 100.0, 0.0, 0.0, NULL, 'filled');
        INSERT INTO positions VALUES ('A', 1.0, 100.0, 0.0);
        """
    )
    if duplicate_fills:
        conn.execute(
            "INSERT INTO fills (order_id, symbol, side, quantity, price, fees,"
            " slippage, timestamp, status)"
            " VALUES ('old-1', 'A', 'buy', 1.0, 100.0, 0.0, 0.0, NULL, 'filled')"
        )
    conn.commit()
    conn.close()


def test_a7_migration_adds_unique_index_to_clean_legacy_db(tmp_path):
    path = tmp_path / "legacy.db"
    _legacy_db(path, duplicate_fills=False)
    ledger = PaperLedger(path)
    try:
        assert len(ledger.get_fills()) == 1
        assert ledger.reconcile()["ok"]
    finally:
        ledger.close()
    conn = sqlite3.connect(path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO fills (order_id, symbol, side, quantity, price,"
                " fees, slippage, timestamp, status)"
                " VALUES ('old-1', 'A', 'buy', 1.0, 100.0, 0, 0, NULL, 'filled')"
            )
    finally:
        conn.close()


def test_a7_migration_fails_closed_on_preexisting_duplicates(tmp_path):
    path = tmp_path / "legacy-dup.db"
    _legacy_db(path, duplicate_fills=True)
    with pytest.raises(PaperOrderError, match="duplicate fills"):
        PaperLedger(path)
    # Nothing was silently deleted or repaired.
    conn = sqlite3.connect(path)
    try:
        count = conn.execute(
            "SELECT COUNT(*) FROM fills WHERE order_id = 'old-1'"
        ).fetchone()[0]
        assert count == 2
    finally:
        conn.close()


def test_a7_failure_mid_record_leaves_no_partial_state(tmp_path):
    path = tmp_path / "atomic.db"
    ledger = PaperLedger(path, initial_cash=1_000.0)
    ledger._conn.execute(
        "CREATE TRIGGER fail_cash BEFORE UPDATE OF amount ON cash "
        "BEGIN SELECT RAISE(ABORT, 'cash-boom'); END"
    )
    order = Order("A", "buy", 1.0, order_id="atomic-1")
    fill = Fill(order_id="atomic-1", symbol="A", side="buy", quantity=1.0, price=100.0)
    with pytest.raises(PaperOrderError, match="cash-boom"):
        ledger.record_filled_order(order, fill)
    assert ledger.get_orders() == []
    assert ledger.get_fills() == []
    assert ledger.get_positions() == {}
    assert ledger.get_cash() == pytest.approx(1_000.0)
    assert ledger.reconcile()["ok"]
    ledger.close()


def test_terminal_orders_cannot_execute_or_resurrect():
    ledger = PaperLedger(initial_cash=1_000.0)
    rejected = Order("A", "buy", 1.0, order_id="term-1")
    ledger.record_rejected_order(rejected, "no")
    with pytest.raises(PaperOrderError):
        ledger.record_fill(
            Fill(order_id="term-1", symbol="A", side="buy", quantity=1.0, price=100.0)
        )
    ledger.record_order(rejected)  # no-op, does not resurrect
    assert ledger.get_order("term-1")["status"] == "rejected"
    assert ledger.get_fills() == []
    assert ledger.get_cash() == pytest.approx(1_000.0)
    ledger.close()


def test_partial_fills_fail_closed_without_mutation():
    ledger = PaperLedger(initial_cash=1_000.0)
    ledger.record_order(Order("A", "buy", 2.0, order_id="partial-1"))
    # Quantity below the order's: a partial fill, unsupported.
    with pytest.raises(PaperOrderError):
        ledger.record_fill(
            Fill(order_id="partial-1", symbol="A", side="buy", quantity=1.0, price=100.0)
        )
    # Explicit partial status cannot even be constructed.
    with pytest.raises(PaperOrderError, match="partial"):
        Fill(
            order_id="partial-1",
            symbol="A",
            side="buy",
            quantity=2.0,
            price=100.0,
            status="partial",
        )
    assert ledger.get_order("partial-1")["status"] == "accepted"
    assert ledger.get_fills() == []
    assert ledger.get_cash() == pytest.approx(1_000.0)
    assert ledger.get_positions() == {}
    ledger.close()


# ------------------------------------------------------------------ A8 parse
def test_a8_action_is_alias_for_side():
    order = order_from_any({"symbol": "A", "action": "buy", "quantity": 1.0})
    assert order.normalized_side == "buy"
    order = order_from_any(
        {"symbol": "A", "side": "BUY", "action": "buy", "quantity": 1.0}
    )
    assert order.normalized_side == "buy"


@pytest.mark.parametrize(
    "payload",
    [
        {"symbol": "A", "side": "buy", "action": "sell", "quantity": 1.0},
        {"symbol": "A", "action": "launch", "quantity": 1.0},
        {"symbol": "A", "side": "launch", "quantity": 1.0},
        {"symbol": "A", "side": "buy", "quantity": 1.0, "bogus": 1},
        {"symbol": "A", "side": "buy"},  # missing quantity
        {"side": "buy", "quantity": 1.0},  # missing symbol
        {"symbol": "A", "quantity": 1.0},  # missing side/action
        {"symbol": "A", "side": "buy", "quantity": float("nan")},
        {"symbol": "A", "side": "buy", "quantity": float("inf")},
        {"symbol": "A", "side": "buy", "quantity": -1.0},
        {"symbol": "A", "side": "buy", "quantity": True},
        {"symbol": "", "side": "buy", "quantity": 1.0},
        {"symbol": "A", "side": "buy", "quantity": 1.0, "metadata": "nope"},
    ],
)
def test_a8_malformed_orders_raise_paper_order_error(payload):
    with pytest.raises(PaperOrderError):
        order_from_any(payload)


def test_a8_metadata_round_trips():
    order = order_from_any(
        {
            "symbol": "A",
            "action": "buy",
            "quantity": 1.0,
            "metadata": {"source": "test"},
        }
    )
    assert dict(order.metadata) == {"source": "test"}
    assert Order.from_dict(order.to_dict()).metadata == order.metadata


def test_a8_malformed_order_leaves_broker_state_unchanged():
    broker = PaperBroker(initial_cash=1_000.0, prices={"A": 100.0}, fee_bps=0.0)
    good = broker.submit_order(
        {"symbol": "A", "action": "buy", "quantity": 1.0, "order_id": "good-1"}
    )
    assert not isinstance(good, Rejection)
    before = broker.ledger.snapshot()
    for payload in (
        {"symbol": "A", "side": "buy", "action": "sell", "quantity": 1.0},
        {"symbol": "A", "action": "launch", "quantity": 1.0},
        {"symbol": "A", "side": "buy", "quantity": float("nan")},
        {"symbol": "A", "side": "buy", "quantity": 1.0, "bogus": 1},
    ):
        with pytest.raises(PaperOrderError):
            broker.submit_order(payload)
    assert broker.ledger.snapshot() == before
    assert broker.ledger.reconcile()["ok"]


# ------------------------------------------------------------- reconciliation
def test_reconcile_ok_after_mixed_buy_sell_and_rejection():
    market = {"A": 100.0}
    broker = PaperBroker(initial_cash=1_000.0, prices=market, fee_bps=10.0)
    broker.submit_order(Order("A", "buy", 2.0, order_id="r1"))
    market["A"] = 120.0  # market data moves; caller cannot dictate fill price
    broker.submit_order(Order("A", "sell", 1.0, order_id="r2"))
    rejected = broker.submit_order(Order("A", "sell", 5.0, order_id="r3"))
    assert isinstance(rejected, Rejection)
    report = broker.ledger.reconcile()
    assert report["ok"], report["discrepancies"]
    assert report["expected_cash"] == pytest.approx(broker.get_cash())


@pytest.mark.parametrize(
    "tamper",
    [
        "UPDATE cash SET amount = amount + 50.0 WHERE id = 1",
        "UPDATE positions SET quantity = quantity + 1.0 WHERE symbol = 'A'",
        "UPDATE positions SET average_cost = 1.0 WHERE symbol = 'A'",
        "UPDATE positions SET realized_pnl = 999.0 WHERE symbol = 'A'",
        "UPDATE orders SET status = 'rejected' WHERE order_id = 'o1'",
        "DELETE FROM positions WHERE symbol = 'A'",
    ],
)
def test_reconcile_detects_tampered_state(tmp_path, tamper):
    path = tmp_path / "tamper.db"
    ledger, _, _ = _filled_ledger(path)
    assert ledger.reconcile()["ok"]
    ledger._conn.execute(tamper)
    ledger._conn.commit()
    report = ledger.reconcile()
    assert not report["ok"]
    assert report["discrepancies"]
    ledger.close()


# ------------------------------------------- adversarial-review regressions
# H1: magnitude normalization at extreme scales.
@pytest.mark.parametrize(
    "weights,kwargs,expected",
    [
        ([1e-320, 1e-320], {"max_weight": 0.6}, [0.5, 0.5]),
        ([5e-324] * 3, {"max_weight": 0.9}, [1 / 3, 1 / 3, 1 / 3]),
        ([1e308, 1e308], {"max_weight": 0.5}, [0.5, 0.5]),
        # Cap redistribution reaches the tiny name: exact water-fill.
        ([1e-320, 1e308], {"max_weight": 0.6}, [0.4, 0.6]),
        ([1e308, 1e-320], {"max_weight": 0.6}, [0.6, 0.4]),
        (
            [1e-320, -1e-320],
            {"max_weight": 0.6, "allow_short": True},
            [0.5, -0.5],
        ),
        (
            [1e308, -1e308],
            {"max_weight": 0.5, "allow_short": True},
            [0.5, -0.5],
        ),
        (
            [1e-320, -1e308],
            {"max_weight": 0.6, "allow_short": True},
            [0.4, -0.6],
        ),
    ],
)
def test_h1_extreme_magnitudes_satisfy_cap_and_gross(weights, kwargs, expected):
    result = enforce_exposure_limits(weights, **kwargs)
    assert result == pytest.approx(expected)
    assert np.all(np.abs(result) <= kwargs["max_weight"] + EPS)
    assert np.abs(result).sum() <= 1.0 + EPS
    assert np.any(result != 0.0)  # non-zero input never silently zeroed


def test_h1_extreme_magnitudes_with_gross_and_buffer():
    result = enforce_exposure_limits(
        [1e-320, 1e308], max_weight=0.9, max_gross=0.5, cash_buffer=0.2
    )
    assert np.all(result <= 0.9 + EPS)
    assert result.sum() == pytest.approx(0.4)
    assert result.sum() <= 0.4 + EPS


# H2: strict bool opt-in; bool/string weights rejected in any container;
# Decimal/Fraction accepted consistently by float conversion.
@pytest.mark.parametrize("allow_short", ["false", "true", 1, 0, None, np.bool_(True)])
def test_h2_allow_short_must_be_exactly_bool(allow_short):
    with pytest.raises(RiskError):
        enforce_exposure_limits([1.0, -1.0], allow_short=allow_short)


@pytest.mark.parametrize(
    "weights",
    [
        pd.DataFrame({"w": [True, False]}),
        pd.DataFrame({"w": pd.array([True, False], dtype=object)}),
        pd.Series([True, False]),
        [np.bool_(True), 1.0],
        np.array([True, 1.0], dtype=object),
        np.array([True, False]),
        ["0.5", "0.5"],
        pd.Series(["0.5", "0.5"]),
        pd.DataFrame({"w": ["0.5", "0.5"]}),
        np.array(["0.5", "0.5"], dtype=object),
        [None, 1.0],
        [1.0 + 1.0j, 1.0],
    ],
)
def test_h2_bool_and_string_weights_rejected_in_any_container(weights):
    with pytest.raises(RiskError):
        enforce_exposure_limits(weights)


def test_h2_decimal_fraction_policy_accepted_consistently():
    # Weights and caps: Decimal/Fraction convert to float, finite-checked.
    result = enforce_exposure_limits(
        [Decimal("0.5"), Fraction(1, 2)],
        max_weight=Decimal("0.6"),
        max_gross=Fraction(4, 5),
        cash_buffer=Decimal("0.25"),
    )
    assert result == pytest.approx([0.3, 0.3])
    with pytest.raises(RiskError):
        enforce_exposure_limits([Decimal("NaN"), 1.0])
    with pytest.raises(RiskError):
        enforce_exposure_limits([1.0, 1.0], max_weight=Decimal("Infinity"))
    with pytest.raises(RiskError):
        enforce_exposure_limits([1.0, 1.0], max_weight="0.5")
    with pytest.raises(RiskError):
        enforce_exposure_limits([1.0, 1.0], max_weight=np.bool_(True))
    # Order/fill fields and ledger cash follow the same policy.
    order = Order(
        "A", "buy", Decimal("1.5"), order_type="limit",
        limit_price=Fraction(201, 2), order_id="dec-1",
    )
    assert order.quantity == pytest.approx(1.5)
    assert order.limit_price == pytest.approx(100.5)
    fill = Fill("dec-1", "A", "buy", Decimal("1.5"), Fraction(201, 2),
                fees=Decimal("0.10"))
    assert fill.notional == pytest.approx(150.75)
    ledger = PaperLedger(initial_cash=Decimal("1000"))
    ledger.record_filled_order(order, fill)
    assert ledger.reconcile()["ok"]
    ledger.close()
    with pytest.raises(PaperOrderError):
        Order("A", "buy", Decimal("NaN"))
    with pytest.raises(PaperOrderError):
        PaperLedger(initial_cash=Decimal("Infinity"))


# M2: duplicate check before any migration writes.
def test_m2_duplicate_legacy_db_refused_with_zero_writes(tmp_path):
    path = tmp_path / "legacy-dup-minimal.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE orders (
            order_id TEXT PRIMARY KEY, symbol TEXT, side TEXT, quantity REAL,
            order_type TEXT, limit_price REAL, reduce_only INTEGER,
            timestamp TEXT, strategy TEXT, metadata TEXT, created_at TEXT
        );
        CREATE TABLE fills (
            fill_id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT,
            symbol TEXT, side TEXT, quantity REAL, price REAL, fees REAL,
            slippage REAL, timestamp TEXT, status TEXT
        );
        INSERT INTO orders VALUES (
            'o1', 'A', 'buy', 1.0, 'market', NULL, 0, NULL, NULL, NULL,
            '2026-01-01T00:00:00Z'
        );
        INSERT INTO fills (order_id, symbol, side, quantity, price, fees,
                           slippage, timestamp, status)
        VALUES ('o1', 'A', 'buy', 1.0, 100.0, 0.0, 0.0, NULL, 'filled'),
               ('o1', 'A', 'buy', 1.0, 100.0, 0.0, 0.0, NULL, 'filled');
        """
    )
    conn.commit()
    conn.close()
    before = path.read_bytes()
    with pytest.raises(PaperOrderError, match="duplicate fills.*o1"):
        PaperLedger(path)
    # Zero writes: identical bytes, no sidecars, no migration tables.
    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == [path.name]
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        # sqlite_sequence comes from the fixture's AUTOINCREMENT; the
        # migration tables (cash/meta/positions) must not have appeared.
        assert tables == {"orders", "fills", "sqlite_sequence"}
    finally:
        conn.close()


def test_m2_legacy_db_missing_tables_opens_and_migrates(tmp_path):
    empty = tmp_path / "empty.db"
    empty.touch()
    ledger = PaperLedger(empty, initial_cash=500.0)
    assert ledger.get_cash() == pytest.approx(500.0)
    assert ledger.reconcile()["ok"]
    ledger.close()

    only_orders = tmp_path / "only-orders.db"
    conn = sqlite3.connect(only_orders)
    conn.executescript(
        """
        CREATE TABLE orders (
            order_id TEXT PRIMARY KEY, symbol TEXT, side TEXT, quantity REAL,
            order_type TEXT, limit_price REAL, reduce_only INTEGER,
            timestamp TEXT, strategy TEXT, metadata TEXT, created_at TEXT
        );
        INSERT INTO orders VALUES (
            'old-9', 'A', 'buy', 1.0, 'market', NULL, 0, NULL, NULL, NULL,
            '2026-01-01T00:00:00Z'
        );
        """
    )
    conn.commit()
    conn.close()
    ledger = PaperLedger(only_orders, initial_cash=500.0)
    assert ledger.get_order("old-9")["status"] == "rejected"
    assert ledger.reconcile()["ok"]
    ledger.close()

    only_fills = tmp_path / "only-fills.db"
    conn = sqlite3.connect(only_fills)
    conn.execute(
        "CREATE TABLE fills (fill_id INTEGER PRIMARY KEY, order_id TEXT,"
        " symbol TEXT, side TEXT, quantity REAL, price REAL, fees REAL,"
        " slippage REAL, timestamp TEXT, status TEXT)"
    )
    conn.commit()
    conn.close()
    ledger = PaperLedger(only_fills, initial_cash=500.0)
    assert ledger.get_fills() == []
    assert ledger.reconcile()["ok"]
    ledger.close()


# M3: non-finite notional/cash-flow rejected; reconcile never certifies it.
def test_m3_fill_overflow_rejected_at_construction():
    with pytest.raises(PaperOrderError, match="notional"):
        Fill("big1", "BTC", "buy", 1e308, 1e308)
    with pytest.raises(PaperOrderError, match="cash flow"):
        Fill("big2", "BTC", "buy", 1.0, 1e308, fees=1e308)


def test_m3_record_time_overflow_rejected_without_mutation():
    ledger = PaperLedger(initial_cash=1_000.0)
    order = Order("BTC", "buy", 1e308, order_id="big1")
    fill = Fill("big1", "BTC", "buy", 1e308, 1.0)
    object.__setattr__(fill, "price", 1e308)  # mutated after construction
    before = ledger.snapshot()
    with pytest.raises(PaperOrderError, match="notional"):
        ledger.record_filled_order(order, fill)
    assert ledger.snapshot() == before

    # Finite cash flow that would overflow the stored cash balance.
    rich = PaperLedger(initial_cash=1e308)
    rich.record_order(Order("A", "sell", 1.0, order_id="s1"))
    with pytest.raises(PaperOrderError, match="non-finite"):
        rich.record_fill(Fill("s1", "A", "sell", 1.0, 1e308))
    assert rich.get_cash() == 1e308
    assert rich.get_fills() == []
    assert rich.get_order("s1")["status"] == "accepted"
    ledger.close()
    rich.close()


def test_m3_reconcile_treats_nonfinite_as_discrepancy():
    ledger, _, _ = _filled_ledger()
    assert ledger.reconcile()["ok"]
    # Stored and expected both -inf/inf must not compare as equal-ok.
    ledger._conn.execute("UPDATE cash SET amount = 9e999 WHERE id = 1")
    ledger._conn.execute(
        "UPDATE meta SET value = 'inf' WHERE key = 'initial_cash'"
    )
    ledger._conn.commit()
    report = ledger.reconcile()
    assert not report["ok"]
    assert any("non-finite" in item for item in report["discrepancies"])
    ledger.close()

    ledger, _, _ = _filled_ledger()
    ledger._conn.execute("UPDATE positions SET quantity = 9e999 WHERE symbol = 'A'")
    ledger._conn.commit()
    assert not ledger.reconcile()["ok"]
    ledger.close()

    # A stored fill row whose notional overflows is invalid, not ok.
    ledger, _, _ = _filled_ledger()
    ledger._conn.execute(
        "UPDATE fills SET quantity = 1e308, price = 1e308 WHERE order_id = 'o1'"
    )
    ledger._conn.commit()
    report = ledger.reconcile()
    assert not report["ok"]
    assert report["discrepancies"]
    ledger.close()


def test_m3_broker_sell_overflow_returns_rejection_not_raise():
    broker = PaperBroker(
        initial_cash=1_000.0, prices={"BTC": 1e308}, fee_bps=0.0,
        slippage_bps=0.0, allow_short=True,
    )
    result = broker.submit_order(Order("BTC", "sell", 1e308, order_id="sell-big"))
    assert isinstance(result, Rejection)
    assert broker.get_cash() == pytest.approx(1_000.0)
    assert broker.get_positions() == {}
    assert broker.get_fills() == []
    assert broker.ledger.reconcile()["ok"]
    # Buy side and extreme-slippage execution price follow the same contract.
    broker2 = PaperBroker(
        initial_cash=1_000.0, prices={"BTC": 1e308}, fee_bps=0.0,
        slippage_bps=0.0,
    )
    assert isinstance(
        broker2.submit_order(Order("BTC", "buy", 1e308, order_id="buy-big")),
        Rejection,
    )
    broker3 = PaperBroker(
        initial_cash=1_000.0, prices={"BTC": 1e308}, fee_bps=0.0,
        slippage_bps=1e308,
    )
    assert isinstance(
        broker3.submit_order(Order("BTC", "buy", 1.0, order_id="slip-big")),
        Rejection,
    )


# M4: order_id / reduce_only / metadata validation, no mutation on rejection.
@pytest.mark.parametrize(
    "kwargs",
    [
        {"order_id": None},
        {"order_id": 123},
        {"order_id": ""},
        {"reduce_only": "false"},
        {"reduce_only": 1},
        {"metadata": "evil"},
        {"metadata": [("a", 1)]},
    ],
)
def test_m4_direct_order_field_validation(kwargs):
    with pytest.raises(PaperOrderError):
        Order("A", "buy", 1.0, **kwargs)
    # metadata=None is the documented alternative to a mapping.
    assert Order("A", "buy", 1.0, metadata=None).metadata == {}


@pytest.mark.parametrize(
    "payload",
    [
        {"symbol": "A", "side": "buy", "quantity": 1.0, "order_id": None},
        {"symbol": "A", "side": "buy", "quantity": 1.0, "order_id": 123},
        {"symbol": "A", "side": "buy", "quantity": 1.0, "order_id": ""},
        {"symbol": "A", "side": "buy", "quantity": 1.0, "reduce_only": "false"},
        {"symbol": "A", "side": "buy", "quantity": 1.0, "metadata": "evil"},
        # Mixed-type unknown keys: PaperOrderError, not raw TypeError.
        {"symbol": "BTC", "side": "buy", "quantity": 1, 1: "a", "x": 2},
    ],
)
def test_m4_mapping_order_validation_no_broker_mutation(payload):
    broker = PaperBroker(initial_cash=1_000.0, prices={"A": 100.0}, fee_bps=0.0)
    broker.submit_order({"symbol": "A", "side": "buy", "quantity": 1.0,
                         "order_id": "good-1"})
    before = broker.ledger.snapshot()
    with pytest.raises(PaperOrderError):
        order_from_any(payload)
    with pytest.raises(PaperOrderError):
        broker.submit_order(payload)
    assert broker.ledger.snapshot() == before
    assert broker.ledger.reconcile()["ok"]


# L2 (accounting): unknown order status; locked-DB error wrapping.
def test_l2_record_fill_refuses_unknown_order_status():
    ledger = PaperLedger(initial_cash=1_000.0)
    ledger.record_order(Order("A", "buy", 1.0, order_id="w1"))
    ledger._conn.execute("UPDATE orders SET status = 'weird' WHERE order_id = 'w1'")
    ledger._conn.commit()
    before = ledger.snapshot()
    with pytest.raises(PaperOrderError, match="unknown status"):
        ledger.record_fill(Fill("w1", "A", "buy", 1.0, 100.0))
    assert ledger.snapshot() == before
    assert not ledger.reconcile()["ok"]  # unknown status is a discrepancy
    # The non-terminal contract states still execute.
    ledger._conn.execute(
        "UPDATE orders SET status = 'pending' WHERE order_id = 'w1'"
    )
    ledger._conn.commit()
    ledger.record_fill(Fill("w1", "A", "buy", 1.0, 100.0))
    assert ledger.get_cash() == pytest.approx(900.0)
    assert ledger.reconcile()["ok"]
    ledger.close()


def test_l2_record_order_locked_db_raises_paper_order_error(tmp_path):
    path = tmp_path / "locked.db"
    ledger = PaperLedger(path, initial_cash=100.0)
    external = sqlite3.connect(path)
    external.execute("BEGIN IMMEDIATE")
    external.execute("UPDATE cash SET amount = amount WHERE id = 1")
    ledger._conn.execute("PRAGMA busy_timeout = 0")
    try:
        with pytest.raises(PaperOrderError, match="locked"):
            ledger.record_order(Order("A", "buy", 1.0, order_id="lock-1"))
        with pytest.raises(PaperOrderError, match="locked"):
            ledger.record_fill(Fill("lock-1", "A", "buy", 1.0, 100.0))
    finally:
        external.rollback()
        external.close()
        ledger.close()


# N1 (re-review): PaperBroker.allow_short must be exactly a bool — the H2
# fail-open pattern ("false" enabling shorting) must not survive in the
# broker. PaperEngine/run_paper_backtest inherit via pass-through.
@pytest.mark.parametrize(
    "allow_short", ["false", "true", 1, 0, None, np.bool_(True), [], 1.0]
)
def test_n1_broker_allow_short_must_be_exactly_bool(allow_short, tmp_path):
    ledger_path = tmp_path / "never-created.db"
    with pytest.raises(PaperOrderError, match="allow_short must be a bool"):
        PaperBroker(
            100_000.0,
            prices={"BTC": 100.0},
            allow_short=allow_short,
            ledger_path=ledger_path,
        )
    # Rejected before any ledger is opened or created.
    assert not ledger_path.exists()
    with pytest.raises(PaperOrderError, match="allow_short must be a bool"):
        PaperEngine(allow_short=allow_short)
    with pytest.raises(PaperOrderError, match="allow_short must be a bool"):
        run_paper_backtest(
            pd.DataFrame({"BTC": [100.0]}),
            lambda prices, context: None,
            allow_short=allow_short,
        )


def test_n1_broker_allow_short_true_and_false_semantics():
    shorting = PaperBroker(
        100_000.0, prices={"BTC": 100.0}, fee_bps=0.0, slippage_bps=0.0,
        allow_short=True,
    )
    fill = shorting.submit_order(Order("BTC", "sell", 1, order_id="s1"))
    assert isinstance(fill, Fill)
    assert shorting.get_position("BTC").quantity == pytest.approx(-1.0)

    long_only = PaperBroker(
        100_000.0, prices={"BTC": 100.0}, fee_bps=0.0, slippage_bps=0.0,
        allow_short=False,
    )
    result = long_only.submit_order(Order("BTC", "sell", 1, order_id="s1"))
    assert isinstance(result, Rejection)
    assert long_only.get_position("BTC").quantity == 0.0
    assert long_only.get_cash() == pytest.approx(100_000.0)


# N3 (re-review): broker numeric inputs follow the models policy — bool
# (incl. np.bool_) and string values are rejected, never coerced via
# float() (no silent fill at price 1.0); Decimal/Fraction/NumPy numbers
# are accepted by conversion with a finiteness check.
@pytest.mark.parametrize(
    "kwargs",
    [
        {"initial_cash": True},
        {"initial_cash": "1000"},
        {"initial_cash": np.bool_(True)},
        {"initial_cash": None},
        {"initial_cash": float("nan")},
        {"initial_cash": float("inf")},
        {"fee_bps": "5"},
        {"fee_bps": True},
        {"slippage_bps": "2"},
        {"slippage_bps": np.bool_(False)},
        {"commission": "1"},
        {"commission": False},
    ],
)
def test_n3_broker_constructor_numerics_reject_bool_and_string(kwargs):
    with pytest.raises(PaperOrderError):
        PaperBroker(**{"initial_cash": 1_000.0, **kwargs})


def test_n3_broker_constructor_numerics_accept_decimal_fraction_numpy():
    broker = PaperBroker(
        Decimal("1000"),
        fee_bps=Fraction(5, 1),
        slippage_bps=np.float64(2.0),
        commission=np.int64(1),
    )
    assert broker.initial_cash == pytest.approx(1000.0)
    assert broker.fee_bps == pytest.approx(5.0)
    assert broker.slippage_bps == pytest.approx(2.0)
    assert broker.commission == pytest.approx(1.0)


@pytest.mark.parametrize("price", [True, np.bool_(True), "100", Decimal("NaN")])
def test_n3_explicit_price_bool_or_string_rejected_not_filled_at_one(price):
    broker = PaperBroker(1_000.0, fee_bps=0.0, slippage_bps=0.0)
    # APEX-003 removed the reference-price parameter entirely: any explicit
    # price (valid or not) is refused before execution, never filled.
    with pytest.raises(TypeError):
        broker.submit_order(Order("BTC", "buy", 1, order_id="p1"), price=price)
    assert broker.get_fills() == []
    assert broker.get_position("BTC").quantity == 0.0
    assert broker.get_cash() == pytest.approx(1_000.0)


@pytest.mark.parametrize(
    "prices",
    [
        {"BTC": True},
        {"BTC": "100"},
        {"BTC": np.bool_(True)},
        lambda symbol: True,
        lambda symbol: "100",
        pd.DataFrame({"BTC": [True]}),
        pd.Series([True], index=["BTC"]),
        pd.DataFrame({"BTC": ["100"]}),
    ],
)
def test_n3_price_sources_reject_bool_and_string(prices):
    broker = PaperBroker(1_000.0, prices=prices, fee_bps=0.0, slippage_bps=0.0)
    result = broker.submit_order(Order("BTC", "buy", 1, order_id="p1"))
    assert isinstance(result, Rejection)
    assert broker.get_fills() == []
    assert broker.get_cash() == pytest.approx(1_000.0)


@pytest.mark.parametrize(
    "price", [Decimal("100"), Fraction(200, 2), np.float64(100.0), np.int64(100)]
)
def test_n3_price_sources_accept_decimal_fraction_numpy(price):
    broker = PaperBroker(
        1_000.0, prices={"BTC": price}, fee_bps=0.0, slippage_bps=0.0
    )
    fill = broker.submit_order(Order("BTC", "buy", 1, order_id="p1"))
    assert isinstance(fill, Fill)
    assert fill.price == pytest.approx(100.0)
    # Equity mark prices follow the same policy.
    assert broker.get_equity({"BTC": Decimal("110")}) == pytest.approx(1_010.0)
    with pytest.raises(PaperOrderError):
        broker.get_equity({"BTC": True})
    with pytest.raises(PaperOrderError):
        broker.get_equity({"BTC": "110"})


# N2 (re-review): duplicate-ledger refusal never modifies database/WAL
# bytes. Clean state (no hot sidecar): immutable=1 pre-check creates no
# sidecars at all (also pinned by test_m2_..._zero_writes above).
# Crash-copy hot-WAL state: the pre-check must read the WAL (mode=ro);
# the only file that may appear is a -shm beside the resolved file.
def _legacy_duplicate_ledger(path, *, wal: bool):
    conn = sqlite3.connect(path)
    if wal:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA wal_autocheckpoint = 0")
    conn.executescript(
        """
        CREATE TABLE orders (
            order_id TEXT PRIMARY KEY, symbol TEXT, side TEXT, quantity REAL,
            order_type TEXT, limit_price REAL, reduce_only INTEGER,
            timestamp TEXT, strategy TEXT, metadata TEXT, created_at TEXT
        );
        CREATE TABLE fills (
            fill_id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT,
            symbol TEXT, side TEXT, quantity REAL, price REAL, fees REAL,
            slippage REAL, timestamp TEXT, status TEXT
        );
        INSERT INTO orders VALUES (
            'o1', 'A', 'buy', 1.0, 'market', NULL, 0, NULL, NULL, NULL,
            '2026-01-01T00:00:00Z'
        );
        """
    )
    conn.commit()
    if wal:
        # Checkpoint the schema so only the duplicate fills live in the
        # WAL that the crash copy will carry.
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.executescript(
        """
        INSERT INTO fills (order_id, symbol, side, quantity, price, fees,
                           slippage, timestamp, status)
        VALUES ('o1', 'A', 'buy', 1.0, 100.0, 0.0, 0.0, NULL, 'filled'),
               ('o1', 'A', 'buy', 1.0, 100.0, 0.0, 0.0, NULL, 'filled');
        """
    )
    conn.commit()
    return conn


def test_n2_clean_duplicate_ledger_creates_no_sidecars(tmp_path):
    path = tmp_path / "legacy-dup-clean.db"
    _legacy_duplicate_ledger(path, wal=False).close()
    before = path.read_bytes()
    with pytest.raises(PaperOrderError, match="duplicate fills.*o1"):
        PaperLedger(path)
    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == [path.name]


def test_n2_crash_copy_hot_wal_duplicate_refused_bytes_identical(tmp_path):
    source = tmp_path / "source.db"
    conn = _legacy_duplicate_ledger(source, wal=True)
    try:
        wal_bytes = (tmp_path / "source.db-wal").read_bytes()
        assert wal_bytes  # duplicates are uncheckpointed in the WAL
        crash_dir = tmp_path / "crash"
        crash_dir.mkdir()
        copied = crash_dir / "ledger.db"
        copied.write_bytes(source.read_bytes())
        (crash_dir / "ledger.db-wal").write_bytes(wal_bytes)
    finally:
        conn.close()
    db_before = copied.read_bytes()
    wal_before = (crash_dir / "ledger.db-wal").read_bytes()
    # Refused: the duplicate check read the hot WAL (immutable=1 would
    # have missed the duplicates entirely).
    with pytest.raises(PaperOrderError, match="duplicate fills.*o1"):
        PaperLedger(copied)
    # Database and WAL bytes are identical; the only permitted new file
    # is the documented -shm sidecar beside the resolved file.
    assert copied.read_bytes() == db_before
    assert (crash_dir / "ledger.db-wal").read_bytes() == wal_before
    assert {p.name for p in crash_dir.iterdir()} <= {
        "ledger.db",
        "ledger.db-wal",
        "ledger.db-shm",
    }


# N4 (re-review): check_exposure_limits parses weights/caps under the
# same policy as enforce_exposure_limits.
@pytest.mark.parametrize(
    "weights",
    [
        ["0.5", "0.5"],
        [True, True],
        [np.bool_(True), 0.5],
        np.array([True, False]),
        pd.Series([True, False]),
        pd.Series(["0.5", "0.5"]),
        pd.DataFrame({"w": [True, False]}),
        [None, 0.5],
    ],
)
def test_n4_check_exposure_limits_rejects_bool_and_string_weights(weights):
    with pytest.raises(RiskError):
        check_exposure_limits(weights)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_weight": "0.5"},
        {"max_weight": True},
        {"max_weight": np.bool_(True)},
        {"max_gross": "1.0"},
        {"max_net": False},
        {"max_weight": float("nan")},
    ],
)
def test_n4_check_exposure_limits_rejects_bool_and_string_caps(kwargs):
    with pytest.raises(RiskError):
        check_exposure_limits([0.5, 0.5], **kwargs)


def test_n4_check_exposure_limits_accepts_decimal_fraction_and_fails_closed():
    result = check_exposure_limits(
        [Decimal("0.5"), Fraction(1, 2)],
        max_weight=Decimal("0.6"),
        max_gross=Fraction(1, 1),
    )
    assert result.ok
    assert result.gross == pytest.approx(1.0)
    # Gross overflow remains fail-closed: inf gross, ok=False.
    with np.errstate(over="ignore"):
        overflow = check_exposure_limits([1e308, 1e308], max_gross=1.0)
    assert math.isinf(overflow.gross)
    assert not overflow.ok


# Gate 4 A1: a Series price source is a symbol->price mapping. The lookup
# must use the order's symbol, never another element (pre-fix it dropped
# NaNs and filled at the last element's price, e.g. buy BTC at ETH's 999).
def test_a1_series_price_lookup_uses_symbol_not_last_element():
    prices = pd.Series({"BTC": 100.0, "ETH": 999.0})
    # Default fee 5bps / slippage 2bps: BTC fills at 100 * 1.0002.
    broker = PaperBroker(100_000.0, prices=prices)
    fill = broker.submit_order(Order("BTC", "buy", 1, order_id="a1-btc"))
    assert isinstance(fill, Fill)
    assert fill.price == pytest.approx(100.02)
    assert fill.fees == pytest.approx(100.02 * 5.0 / 10_000.0)
    assert broker.get_position("BTC").quantity == pytest.approx(1.0)
    assert broker.get_position("ETH").quantity == 0.0
    assert broker.get_cash() == pytest.approx(100_000.0 - 100.02 - fill.fees)

    eth_broker = PaperBroker(100_000.0, prices=prices)
    eth_fill = eth_broker.submit_order(Order("ETH", "buy", 1, order_id="a1-eth"))
    assert isinstance(eth_fill, Fill)
    assert eth_fill.price == pytest.approx(999.0 * 1.0002)


@pytest.mark.parametrize(
    "prices",
    [
        pd.Series({"ETH": 999.0}),  # symbol missing entirely
        pd.Series({"BTC": float("nan"), "ETH": 999.0}),
        pd.Series({"BTC": float("inf"), "ETH": 999.0}),
        pd.Series({"BTC": float("-inf"), "ETH": 999.0}),
        pd.Series({"BTC": 0.0, "ETH": 999.0}),
        pd.Series({"BTC": -100.0, "ETH": 999.0}),
        pd.Series([True, 999.0], index=["BTC", "ETH"], dtype=object),
        pd.Series(["100", 999.0], index=["BTC", "ETH"], dtype=object),
        pd.Series([None, 999.0], index=["BTC", "ETH"], dtype=object),
        # Ambiguous duplicate symbol entries must not pick one silently.
        pd.Series([100.0, 101.0], index=["BTC", "BTC"]),
    ],
)
def test_a1_series_malformed_or_missing_price_rejects_no_accounting_mutation(prices):
    broker = PaperBroker(100_000.0, prices=prices)
    before = broker.ledger.snapshot()
    result = broker.submit_order(Order("BTC", "buy", 1, order_id="a1-bad"))
    assert isinstance(result, Rejection)
    # No partial accounting mutation: cash, positions, and fills are
    # exactly as before (the only ledger change is the intentional
    # terminal rejection tombstone, per the order-lifecycle contract).
    after = broker.ledger.snapshot()
    assert after["cash"] == before["cash"]
    assert after["positions"] == before["positions"]
    assert after["fills"] == before["fills"] == []
    assert broker.get_cash() == pytest.approx(100_000.0)
    assert broker.get_positions() == {}
    assert broker.get_fills() == []
    assert broker.ledger.reconcile()["ok"]
    assert [order["status"] for order in after["orders"]] == ["rejected"]


# Gate 4 A2: PaperEngine broker-construction flags must not be silently
# ignored when a broker is supplied. Non-default values, and explicit
# defaults that conflict with the supplied broker, raise; omitted flags
# (and explicit defaults matching the broker) preserve legitimate usage.
def test_a2_engine_allow_short_false_conflicts_with_shorting_broker():
    broker = PaperBroker(
        100_000.0, prices={"BTC": 100.0}, fee_bps=0.0, slippage_bps=0.0,
        allow_short=True,
    )
    with pytest.raises(PaperOrderError, match="allow_short"):
        PaperEngine(broker=broker, allow_short=False)
    # Omitting the flag leaves the supplied broker governing.
    assert PaperEngine(broker=broker).broker is broker


@pytest.mark.parametrize(
    "allow_short", ["false", "true", 1, 0, None, np.bool_(True), [], 1.0]
)
def test_a2_engine_allow_short_strict_bool_even_with_supplied_broker(allow_short):
    broker = PaperBroker(100_000.0, prices={"BTC": 100.0})
    with pytest.raises(PaperOrderError, match="allow_short must be a bool"):
        PaperEngine(broker=broker, allow_short=allow_short)


@pytest.mark.parametrize(
    "flag,kwargs",
    [
        ("initial_cash", {"initial_cash": 1_000.0}),
        ("initial_cash", {"initial_cash": "100000"}),
        ("initial_cash", {"initial_cash": True}),
        ("fee_bps", {"fee_bps": 0.0}),
        ("fee_bps", {"fee_bps": "5"}),
        ("fee_bps", {"fee_bps": float("nan")}),
        ("slippage_bps", {"slippage_bps": 0.0}),
        ("slippage_bps", {"slippage_bps": "2"}),
        ("prices", {"prices": {"BTC": 100.0}}),
        ("ledger", {"ledger": PaperLedger(initial_cash=100_000.0)}),
        ("allow_short", {"allow_short": True}),
    ],
)
def test_a2_engine_nondefault_broker_flags_raise_with_supplied_broker(flag, kwargs):
    broker = PaperBroker(100_000.0, prices={"BTC": 100.0})
    with pytest.raises(PaperOrderError, match=flag):
        PaperEngine(broker=broker, **kwargs)


def test_a2_engine_ledger_path_raises_with_supplied_broker(tmp_path):
    broker = PaperBroker(100_000.0, prices={"BTC": 100.0})
    ledger_path = tmp_path / "never-created.db"
    with pytest.raises(PaperOrderError, match="ledger_path"):
        PaperEngine(broker=broker, ledger_path=str(ledger_path))
    assert not ledger_path.exists()


@pytest.mark.parametrize(
    "flag,kwargs",
    [
        ("initial_cash", {"initial_cash": 100_000.0}),
        ("fee_bps", {"fee_bps": 5.0}),
        ("slippage_bps", {"slippage_bps": 2.0}),
    ],
)
def test_a2_engine_explicit_default_conflicting_with_broker_raises(flag, kwargs):
    broker = PaperBroker(
        1_000.0, prices={"BTC": 100.0}, fee_bps=0.0, slippage_bps=0.0
    )
    with pytest.raises(PaperOrderError, match=flag):
        PaperEngine(broker=broker, **kwargs)


def test_a2_engine_supplied_broker_with_defaults_preserved():
    broker = PaperBroker(100_000.0, prices={"BTC": 100.0})
    engine = PaperEngine(
        broker=broker,
        strategy=lambda prices, context: None,
        price_field="open",
        initial_cash=100_000.0,
        fee_bps=5.0,
        slippage_bps=2.0,
        prices=None,
        ledger=None,
        ledger_path=None,
        allow_short=False,
    )
    assert engine.broker is broker
    # Engine-owned settings remain usable with a supplied broker.
    assert engine.price_field == "open"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"initial_cash": True},
        {"initial_cash": "1000"},
        {"initial_cash": float("nan")},
        {"fee_bps": "5"},
        {"fee_bps": True},
        {"slippage_bps": "2"},
        {"slippage_bps": np.bool_(False)},
        {"allow_short": "false"},
        {"allow_short": 1},
        {"allow_short": None},
    ],
)
def test_a2_engine_internal_broker_flag_validation(kwargs):
    with pytest.raises(PaperOrderError):
        PaperEngine(**kwargs)


def test_a2_engine_internal_broker_defaults_and_explicit_flags():
    default_engine = PaperEngine()
    assert default_engine.broker.initial_cash == pytest.approx(100_000.0)
    assert default_engine.broker.fee_bps == pytest.approx(5.0)
    assert default_engine.broker.slippage_bps == pytest.approx(2.0)
    assert default_engine.broker.allow_short is False

    explicit_engine = PaperEngine(
        initial_cash=1_000.0, fee_bps=0.0, slippage_bps=0.0, allow_short=True
    )
    assert explicit_engine.broker.initial_cash == pytest.approx(1_000.0)
    assert explicit_engine.broker.fee_bps == pytest.approx(0.0)
    assert explicit_engine.broker.slippage_bps == pytest.approx(0.0)
    assert explicit_engine.broker.allow_short is True
