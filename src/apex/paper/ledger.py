"""Paper-trading ledger backed by SQLite.

Fills are append-only and immutable; positions are derived from fills plus a
cash balance. Orders are lifecycle records with a terminal status: ``filled``,
``rejected``, or a non-terminal ``accepted`` state for legacy/foreign rows.
Rejected orders are retained as tombstones so order-ID resolution and duplicate
handling survive restart. An in-memory database is the default so a broker can
run without touching disk.

Accounting invariants (APEX-008 / A7):

* At most one fill per order, enforced by ``UNIQUE(order_id)`` in the
  schema (new databases) or a unique index added by migration (existing
  databases). A pre-existing duplicate makes opening the ledger fail
  closed with an explicit error — duplicates are never silently deleted
  or double-counted. Duplicate ``record_fill``/``record_filled_order``
  calls raise :class:`PaperOrderError` (explicit error, not idempotent
  return; idempotency lives in the broker's ``submit_order`` contract).
* Cash reconciles: ``cash == initial_cash + sum(fill.cash_flow)`` and each
  position's quantity/average cost/realized P&L equals replaying its
  fills in order. :meth:`PaperLedger.reconcile` verifies this and reports
  any mismatch instead of trusting stored state.
* Terminal orders (``filled``/``rejected``) cannot execute or resurrect.
* Partial fills are not implemented: a fill's quantity must equal its
  order's quantity and its status must be ``filled``; anything else is
  rejected before any state changes.
* Every write is one transaction (``BEGIN IMMEDIATE`` … commit); an
  exception mid-record rolls back order, fill, position, and cash
  together, leaving no partial state.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from .models import Fill, PaperOrderError, Position


_SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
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
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'accepted',
    rejection_reason TEXT,
    rejection_timestamp TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS fills (
    fill_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL UNIQUE,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    quantity REAL NOT NULL,
    price REAL NOT NULL,
    fees REAL NOT NULL,
    slippage REAL NOT NULL,
    timestamp TEXT,
    status TEXT NOT NULL,
    FOREIGN KEY (order_id) REFERENCES orders(order_id)
);
CREATE TABLE IF NOT EXISTS cash (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    amount REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS positions (
    symbol TEXT PRIMARY KEY,
    quantity REAL NOT NULL,
    average_cost REAL NOT NULL,
    realized_pnl REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _order_matches_fill(order: Any, fill: Fill) -> bool:
    """Return whether *fill* can be applied to *order* or an order row."""
    from .models import Order

    if isinstance(order, Order):
        symbol, side, quantity = order.symbol, order.normalized_side, float(order.quantity)
    else:
        symbol = str(order["symbol"])
        side = str(order["side"]).lower()
        quantity = float(order["quantity"])
    return (
        symbol == fill.symbol
        and side == fill.side.lower()
        and quantity == float(fill.quantity)
    )


def _order_payload_matches(stored: Mapping[str, Any], order: Any) -> bool:
    """Return whether an order row matches an accepted order payload."""
    from .models import Order

    if not isinstance(order, Order):
        return False
    limit_price = stored.get("limit_price")
    return (
        str(stored.get("symbol")) == order.symbol
        and str(stored.get("side", "")).lower() == order.normalized_side
        and float(stored.get("quantity", 0.0)) == float(order.quantity)
        and str(stored.get("order_type")) == order.order_type
        and (
            (limit_price is None and order.limit_price is None)
            or (
                limit_price is not None
                and order.limit_price is not None
                and float(limit_price) == float(order.limit_price)
            )
        )
        and bool(stored.get("reduce_only")) == bool(order.reduce_only)
    )


class PaperLedger:
    """SQLite-backed paper ledger.

    Parameters
    ----------
    path:
        SQLite path, ``":memory:"`` for an isolated ledger, or ``None`` for an
        in-memory ledger.
    initial_cash:
        Cash balance recorded at creation. Existing ledgers are not reset.
    """

    def __init__(self, path: str | Path | None = None, *, initial_cash: float = 0.0) -> None:
        self.path = ":memory:" if path is None else str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        try:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()
            self._check_no_duplicate_fills()
            self._migrate_orders()
            self._ensure_fill_unique_index()
        except Exception:
            self._conn.rollback()
            self._conn.close()
            raise
        with self._lock:
            row = self._conn.execute("SELECT amount FROM cash WHERE id = 1").fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO cash (id, amount) VALUES (1, ?)", (float(initial_cash),)
                )
                self._conn.execute(
                    "INSERT INTO meta (key, value) VALUES ('initial_cash', ?)", (str(float(initial_cash)),)
                )
                self._conn.commit()

    def _migrate_orders(self) -> None:
        """Add order lifecycle columns and backfill legacy statusless orders.

        New databases already have the columns. Existing databases get them
        added once. A legacy order with a fill is ``filled``; a legacy order
        without a fill is ``rejected`` with an explicit reason, because the
        synchronous broker never persisted a terminal accepted order and we
        must not silently allow one to execute after migration.

        The backfill runs only when the legacy schema lacks the ``status``
        column. If that column already exists it is authoritative: orders
        inserted after the migration (including terminal-accepted rows) must
        not be re-classified on every open.
        """
        with self._lock:
            try:
                columns = {
                    str(row["name"])
                    for row in self._conn.execute("PRAGMA table_info(orders)")
                }
                status_existed = "status" in columns
                additions = {
                    "status": "TEXT NOT NULL DEFAULT 'accepted'",
                    "rejection_reason": "TEXT",
                    "rejection_timestamp": "TEXT",
                    "updated_at": "TEXT",
                }
                for name, ddl in additions.items():
                    if name not in columns:
                        self._conn.execute(f"ALTER TABLE orders ADD COLUMN {name} {ddl}")
                if not status_existed:
                    self._conn.execute(
                        """
                        UPDATE orders
                           SET status = CASE
                                 WHEN EXISTS (
                                     SELECT 1 FROM fills WHERE fills.order_id = orders.order_id
                                 ) THEN 'filled' ELSE 'rejected' END,
                               rejection_reason = CASE
                                 WHEN EXISTS (
                                     SELECT 1 FROM fills WHERE fills.order_id = orders.order_id
                                 ) THEN NULL
                                 ELSE COALESCE(
                                     rejection_reason,
                                     'legacy statusless order; no fill recorded'
                                 )
                               END,
                               rejection_timestamp = CASE
                                 WHEN EXISTS (
                                     SELECT 1 FROM fills WHERE fills.order_id = orders.order_id
                                 ) THEN NULL
                                 ELSE COALESCE(rejection_timestamp, datetime('now'))
                               END,
                               updated_at = COALESCE(updated_at, datetime('now'))
                         WHERE status = 'accepted'
                           AND (
                               rejection_reason IS NULL
                               OR rejection_timestamp IS NULL
                               OR updated_at IS NULL
                           )
                        """
                    )
                self._conn.execute(
                    "INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', '2')"
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def _check_no_duplicate_fills(self) -> None:
        """Fail closed if a pre-existing database already double-counts.

        Runs before any migration writes. Duplicates are reported, never
        silently deleted: which fill is real is an operator decision, and
        cash/positions may already reflect either or both.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT order_id, COUNT(*) AS n FROM fills "
                "GROUP BY order_id HAVING n > 1 ORDER BY order_id"
            ).fetchall()
            if rows:
                detail = ", ".join(f"{row['order_id']} x{row['n']}" for row in rows)
                raise PaperOrderError(
                    "ledger has duplicate fills for order_id(s): "
                    f"{detail}; refusing to open rather than silently "
                    "delete or double-count them (APEX-008/A7)"
                )

    def _ensure_fill_unique_index(self) -> None:
        """Add the unique index to databases created before APEX-008.

        New databases already carry ``UNIQUE(order_id)`` in the table
        definition; the named index is then redundant but harmless. The
        duplicate check above guarantees index creation cannot fail on
        pre-existing duplicates.
        """
        with self._lock:
            try:
                self._conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS "
                    "idx_fills_order_id_unique ON fills (order_id)"
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "PaperLedger":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ---- writes -----------------------------------------------------
    def record_order(self, order: Any) -> None:
        """Low-level insert of an accepted order.

        Idempotent for an identical payload. If the row is terminal, the call is a
        no-op and does not resurrect the terminal state. A conflicting payload
        for the same order id raises :class:`PaperOrderError` rather than
        silently overwriting the existing row. The synchronous broker uses
        :meth:`record_filled_order` or :meth:`record_rejected_order` so the
        order row and its accounting effect commit together. This primitive
        does not execute or reconcile.
        """
        from .models import Order

        if not isinstance(order, Order):
            raise PaperOrderError("record_order expects an Order")
        with self._lock:
            # BEGIN IMMEDIATE takes the write lock up front so the
            # check-then-insert cannot race a second ledger instance.
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self._conn.execute(
                    "SELECT * FROM orders WHERE order_id = ?", (order.order_id,)
                ).fetchone()
            except Exception:
                self._conn.rollback()
                raise
            if existing is not None:
                self._conn.rollback()
                if not _order_payload_matches(dict(existing), order):
                    raise PaperOrderError(
                        f"order_id reused with different payload: {order.order_id}"
                    )
                return
            now = datetime.now(timezone.utc).isoformat()
            try:
                self._conn.execute(
                    """INSERT INTO orders
                       (order_id, symbol, side, quantity, order_type, limit_price,
                        reduce_only, timestamp, strategy, metadata, created_at,
                        status, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'accepted', ?)""",
                    (
                        order.order_id,
                        order.symbol,
                        order.normalized_side,
                        float(order.quantity),
                        order.order_type,
                        None if order.limit_price is None else float(order.limit_price),
                        int(bool(order.reduce_only)),
                        None if order.timestamp is None else str(order.timestamp),
                        order.strategy,
                        json.dumps(dict(order.metadata), default=str) if order.metadata else None,
                        now,
                        now,
                    ),
                )
                self._conn.commit()
            except Exception as exc:
                self._conn.rollback()
                if isinstance(exc, sqlite3.Error):
                    raise PaperOrderError(str(exc)) from exc
                raise

    def _apply_fill(self, fill: Fill) -> None:
        """Apply a fill to fills/positions/cash. Caller owns the transaction."""
        self._conn.execute(
            """INSERT INTO fills
               (order_id, symbol, side, quantity, price, fees, slippage,
                timestamp, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                fill.order_id,
                fill.symbol,
                fill.side,
                float(fill.quantity),
                float(fill.price),
                float(fill.fees),
                float(fill.slippage),
                None if fill.timestamp is None else str(fill.timestamp),
                fill.status,
            ),
        )
        signed = float(fill.quantity) if fill.side.lower() == "buy" else -float(fill.quantity)
        row = self._conn.execute(
            "SELECT quantity, average_cost, realized_pnl FROM positions WHERE symbol = ?",
            (fill.symbol,),
        ).fetchone()
        quantity = float(row["quantity"]) if row else 0.0
        average = float(row["average_cost"]) if row else 0.0
        realized = float(row["realized_pnl"]) if row else 0.0
        new_quantity = quantity + signed
        realized_pnl = realized
        same_direction = (quantity == 0.0) or ((quantity > 0.0) == (signed > 0.0))
        if same_direction:
            # Same-direction or opening fill: weighted average cost.
            if abs(new_quantity) < 1e-15:
                new_quantity = 0.0
                new_average = 0.0
            else:
                if quantity == 0.0:
                    new_average = float(fill.price)
                else:
                    new_average = (average * quantity + float(fill.price) * signed) / new_quantity
        else:
            # Reducing/flip: realize the closed portion.  A remaining
            # position keeps its original average cost; only a flip
            # establishes a new position at the execution price.
            closed = min(abs(quantity), abs(signed))
            if quantity > 0:
                realized_pnl += closed * (float(fill.price) - average)
            else:
                realized_pnl += closed * (average - float(fill.price))
            if abs(new_quantity) < 1e-15:
                new_quantity = 0.0
                new_average = 0.0
            elif (quantity > 0.0) == (new_quantity > 0.0):
                # Partial reduction: average cost of the remainder is
                # unchanged.
                new_average = average
            else:
                # Flip to the opposite side: the new position opens at the
                # execution price.
                new_average = float(fill.price)
        self._conn.execute(
            """INSERT INTO positions (symbol, quantity, average_cost, realized_pnl)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(symbol) DO UPDATE SET
                 quantity = excluded.quantity,
                 average_cost = excluded.average_cost,
                 realized_pnl = excluded.realized_pnl""",
            (fill.symbol, new_quantity, new_average, realized_pnl),
        )
        cash_delta = float(fill.cash_flow)
        self._conn.execute(
            "UPDATE cash SET amount = amount + ? WHERE id = 1", (cash_delta,)
        )

    def record_fill(self, fill: Fill) -> None:
        """Record a fill for an existing order and mark it filled.

        Low-level compatibility path. The synchronous broker uses
        :meth:`record_filled_order` so the order and fill commit atomically.
        Refuses an unknown, rejected, or already-filled order, a second fill,
        and a fill that does not match the order's symbol, side, and quantity
        (a quantity mismatch includes partial fills, which are unsupported).

        Duplicate semantics are an explicit error, not an idempotent
        return: this primitive has no retrying caller (the broker never
        calls it and provides idempotency at ``submit_order`` level), so a
        duplicate here signals a bug or tampering and must surface. The
        schema ``UNIQUE(order_id)`` is the backstop for direct SQL and
        racing instances.
        """
        if not isinstance(fill, Fill):
            raise PaperOrderError("record_fill expects a Fill")
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT status, symbol, side, quantity FROM orders "
                    "WHERE order_id = ?",
                    (fill.order_id,),
                ).fetchone()
                if row is None:
                    raise PaperOrderError(f"cannot record fill for unknown order {fill.order_id!r}")
                status = str(row["status"])
                if status == "rejected":
                    raise PaperOrderError(f"cannot fill rejected order {fill.order_id!r}")
                if status == "filled":
                    raise PaperOrderError(f"order {fill.order_id!r} is already filled")
                existing_fill = self._conn.execute(
                    "SELECT 1 FROM fills WHERE order_id = ? LIMIT 1", (fill.order_id,)
                ).fetchone()
                if existing_fill is not None:
                    raise PaperOrderError(f"order {fill.order_id!r} already has a fill")
                if not _order_matches_fill(row, fill):
                    raise PaperOrderError(
                        f"fill does not match order {fill.order_id!r}"
                    )
                self._apply_fill(fill)
                self._conn.execute(
                    "UPDATE orders SET status = 'filled', updated_at = datetime('now') WHERE order_id = ?",
                    (fill.order_id,),
                )
                self._conn.commit()
            except Exception as exc:
                self._conn.rollback()
                if isinstance(exc, sqlite3.Error):
                    raise PaperOrderError(str(exc)) from exc
                raise

    def record_filled_order(self, order: Any, fill: Fill) -> None:
        """Atomically record an order and its fill as a filled terminal state.

        Refuses a fill whose symbol, side, or quantity differs from the order.
        """
        from .models import Order

        if not isinstance(order, Order):
            raise PaperOrderError("record_filled_order expects an Order")
        if not isinstance(fill, Fill):
            raise PaperOrderError("record_filled_order expects a Fill")
        if fill.order_id != order.order_id:
            raise PaperOrderError("fill order_id does not match order")
        if not _order_matches_fill(order, fill):
            raise PaperOrderError(f"fill does not match order {order.order_id!r}")
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT status FROM orders WHERE order_id = ?", (order.order_id,)
                ).fetchone()
                if row is not None:
                    raise PaperOrderError(f"order_id already exists: {order.order_id}")
                now = datetime.now(timezone.utc).isoformat()
                self._conn.execute(
                    """INSERT INTO orders
                       (order_id, symbol, side, quantity, order_type, limit_price,
                        reduce_only, timestamp, strategy, metadata, created_at,
                        status, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'filled', ?)""",
                    (
                        order.order_id,
                        order.symbol,
                        order.normalized_side,
                        float(order.quantity),
                        order.order_type,
                        None if order.limit_price is None else float(order.limit_price),
                        int(bool(order.reduce_only)),
                        None if order.timestamp is None else str(order.timestamp),
                        order.strategy,
                        json.dumps(dict(order.metadata), default=str) if order.metadata else None,
                        now,
                        now,
                    ),
                )
                self._apply_fill(fill)
                self._conn.commit()
            except Exception as exc:
                self._conn.rollback()
                if isinstance(exc, sqlite3.Error):
                    raise PaperOrderError(str(exc)) from exc
                raise

    def record_rejected_order(self, order: Any, reason: str) -> None:
        """Atomically record an order as a rejected terminal tombstone."""
        from .models import Order

        if not isinstance(order, Order):
            raise PaperOrderError("record_rejected_order expects an Order")
        reason_text = str(reason).strip() or "rejected"
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT status FROM orders WHERE order_id = ?", (order.order_id,)
                ).fetchone()
                if row is not None:
                    raise PaperOrderError(f"order_id already exists: {order.order_id}")
                now = datetime.now(timezone.utc).isoformat()
                self._conn.execute(
                    """INSERT INTO orders
                       (order_id, symbol, side, quantity, order_type, limit_price,
                        reduce_only, timestamp, strategy, metadata, created_at,
                        status, rejection_reason, rejection_timestamp, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'rejected', ?, ?, ?)""",
                    (
                        order.order_id,
                        order.symbol,
                        order.normalized_side,
                        float(order.quantity),
                        order.order_type,
                        None if order.limit_price is None else float(order.limit_price),
                        int(bool(order.reduce_only)),
                        None if order.timestamp is None else str(order.timestamp),
                        order.strategy,
                        json.dumps(dict(order.metadata), default=str) if order.metadata else None,
                        now,
                        reason_text,
                        now,
                        now,
                    ),
                )
                self._conn.commit()
            except Exception as exc:
                self._conn.rollback()
                if isinstance(exc, sqlite3.Error):
                    raise PaperOrderError(str(exc)) from exc
                raise

    def get_position(self, symbol: str) -> Position:
        with self._lock:
            row = self._conn.execute(
                "SELECT symbol, quantity, average_cost, realized_pnl FROM positions WHERE symbol = ?",
                (symbol,),
            ).fetchone()
        if row is None:
            return Position(symbol=symbol)
        return Position(
            symbol=str(row["symbol"]),
            quantity=float(row["quantity"]),
            average_cost=float(row["average_cost"]),
            realized_pnl=float(row["realized_pnl"]),
        )

    def get_positions(self) -> dict[str, Position]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT symbol, quantity, average_cost, realized_pnl FROM positions"
            ).fetchall()
        return {
            str(row["symbol"]): Position(
                symbol=str(row["symbol"]),
                quantity=float(row["quantity"]),
                average_cost=float(row["average_cost"]),
                realized_pnl=float(row["realized_pnl"]),
            )
            for row in rows
            if abs(float(row["quantity"])) > 1e-15
        }

    def get_fills(self, order_id: str | None = None) -> list[Fill]:
        sql = "SELECT * FROM fills"
        params: tuple[Any, ...] = ()
        if order_id is not None:
            sql += " WHERE order_id = ?"
            params = (order_id,)
        sql += " ORDER BY fill_id"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            Fill(
                order_id=str(row["order_id"]),
                symbol=str(row["symbol"]),
                side=str(row["side"]),
                quantity=float(row["quantity"]),
                price=float(row["price"]),
                fees=float(row["fees"]),
                slippage=float(row["slippage"]),
                timestamp=row["timestamp"],
                status=str(row["status"]),
            )
            for row in rows
        ]

    @staticmethod
    def _order_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        if item.get("metadata"):
            try:
                item["metadata"] = json.loads(item["metadata"])
            except json.JSONDecodeError:
                item["metadata"] = {}
        if item.get("reduce_only") is not None:
            item["reduce_only"] = bool(item["reduce_only"])
        return item

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM orders WHERE order_id = ?", (order_id,)
            ).fetchone()
        return self._order_row_to_dict(row) if row is not None else None

    def get_rejections(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM orders WHERE status = 'rejected' ORDER BY created_at, rowid"
            ).fetchall()
        return [self._order_row_to_dict(row) for row in rows]

    def get_orders(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM orders ORDER BY created_at, rowid").fetchall()
        return [self._order_row_to_dict(row) for row in rows]

    def get_cash(self) -> float:
        with self._lock:
            row = self._conn.execute("SELECT amount FROM cash WHERE id = 1").fetchone()
        return float(row["amount"]) if row else 0.0

    def equity(self, prices: Mapping[str, float] | None = None) -> float:
        cash = self.get_cash()
        if prices is None:
            return cash
        total = cash
        for symbol, position in self.get_positions().items():
            if symbol in prices:
                total += position.quantity * float(prices[symbol])
        return float(total)

    def reconcile(self, *, tolerance: float = 1e-9) -> dict[str, Any]:
        """Verify stored cash/positions against the fill history.

        Replays every fill in ``fill_id`` order and checks: cash equals
        ``initial_cash + sum(cash_flow)``; each position's quantity,
        average cost, and realized P&L equals the replay; at most one
        fill per order; every ``filled`` order has exactly one fill and
        no ``rejected``/``accepted`` order has one. Returns a report dict
        with ``ok`` and a ``discrepancies`` tuple — it detects tampered
        or corrupted state, it never repairs it. An unknown
        ``initial_cash`` (missing meta row) is itself a discrepancy,
        because cash then cannot be verified.
        """
        discrepancies: list[str] = []
        with self._lock:
            meta = self._conn.execute(
                "SELECT value FROM meta WHERE key = 'initial_cash'"
            ).fetchone()
            orders = self._conn.execute(
                "SELECT order_id, status FROM orders"
            ).fetchall()
            fill_rows = self._conn.execute(
                "SELECT * FROM fills ORDER BY fill_id"
            ).fetchall()
            position_rows = self._conn.execute(
                "SELECT symbol, quantity, average_cost, realized_pnl FROM positions"
            ).fetchall()
            stored_cash = self.get_cash()
        fills: list[Fill] = []
        for row in fill_rows:
            try:
                fills.append(
                    Fill(
                        order_id=str(row["order_id"]),
                        symbol=str(row["symbol"]),
                        side=str(row["side"]),
                        quantity=float(row["quantity"]),
                        price=float(row["price"]),
                        fees=float(row["fees"]),
                        slippage=float(row["slippage"]),
                        timestamp=row["timestamp"],
                        status=str(row["status"]),
                    )
                )
            except PaperOrderError as exc:
                discrepancies.append(f"invalid fill row for {row['order_id']!r}: {exc}")
        by_order: dict[str, int] = {}
        for fill in fills:
            by_order[fill.order_id] = by_order.get(fill.order_id, 0) + 1
        for order_id, count in sorted(by_order.items()):
            if count > 1:
                discrepancies.append(f"order {order_id!r} has {count} fills")
        known = {str(row["order_id"]): str(row["status"]) for row in orders}
        for order_id, status in sorted(known.items()):
            count = by_order.get(order_id, 0)
            if status == "filled" and count != 1:
                discrepancies.append(
                    f"filled order {order_id!r} has {count} fill(s), expected 1"
                )
            elif status != "filled" and count:
                discrepancies.append(
                    f"{status} order {order_id!r} has {count} fill(s), expected 0"
                )
        for order_id in sorted(set(by_order) - set(known)):
            discrepancies.append(f"fill references unknown order {order_id!r}")
        expected_cash: float | None = None
        if meta is None:
            discrepancies.append("initial_cash meta row missing; cash cannot be verified")
        else:
            expected_cash = float(meta["value"]) + sum(fill.cash_flow for fill in fills)
            cash_tolerance = max(tolerance, 1e-9 * max(1.0, abs(expected_cash)))
            if abs(expected_cash - stored_cash) > cash_tolerance:
                discrepancies.append(
                    f"cash mismatch: stored {stored_cash!r}, "
                    f"initial_cash + fills = {expected_cash!r}"
                )
        # Replay positions exactly as _apply_fill maintains them.
        replay: dict[str, list[float]] = {}
        for fill in fills:
            quantity, average, realized = replay.get(fill.symbol, [0.0, 0.0, 0.0])
            signed = fill.signed_quantity
            new_quantity = quantity + signed
            if quantity == 0.0 or (quantity > 0.0) == (signed > 0.0):
                if abs(new_quantity) < 1e-15:
                    new_quantity, new_average = 0.0, 0.0
                elif quantity == 0.0:
                    new_average = float(fill.price)
                else:
                    new_average = (average * quantity + float(fill.price) * signed) / new_quantity
            else:
                closed = min(abs(quantity), abs(signed))
                if quantity > 0:
                    realized += closed * (float(fill.price) - average)
                else:
                    realized += closed * (average - float(fill.price))
                if abs(new_quantity) < 1e-15:
                    new_quantity, new_average = 0.0, 0.0
                elif (quantity > 0.0) == (new_quantity > 0.0):
                    new_average = average
                else:
                    new_average = float(fill.price)
            replay[fill.symbol] = [new_quantity, new_average, realized]
        stored = {
            str(row["symbol"]): (
                float(row["quantity"]),
                float(row["average_cost"]),
                float(row["realized_pnl"]),
            )
            for row in position_rows
        }
        for symbol in sorted(set(replay) | set(stored)):
            expected = replay.get(symbol, [0.0, 0.0, 0.0])
            actual = stored.get(symbol, (0.0, 0.0, 0.0))
            if any(
                abs(e - a) > max(tolerance, 1e-9 * max(1.0, abs(e)))
                for e, a in zip(expected, actual)
            ):
                discrepancies.append(
                    f"position {symbol!r} mismatch: stored "
                    f"(qty={actual[0]!r}, avg_cost={actual[1]!r}, "
                    f"realized={actual[2]!r}), fills replay to "
                    f"(qty={expected[0]!r}, avg_cost={expected[1]!r}, "
                    f"realized={expected[2]!r})"
                )
        return {
            "ok": not discrepancies,
            "discrepancies": tuple(discrepancies),
            "stored_cash": stored_cash,
            "expected_cash": expected_cash,
            "fills": len(fills),
            "orders": len(orders),
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "cash": self.get_cash(),
            "positions": {
                symbol: position.to_dict() for symbol, position in sorted(self.get_positions().items())
            },
            "fills": [fill.to_dict() for fill in self.get_fills()],
            "orders": self.get_orders(),
        }

    def __repr__(self) -> str:
        return f"PaperLedger(path={self.path!r}, cash={self.get_cash():.2f}, positions={len(self.get_positions())})"


__all__ = ["PaperLedger"]
