"""Append-only paper-trading ledger backed by SQLite.

The ledger is the source of truth for cash and positions. Fills are immutable;
positions are derived from fills plus a cash balance. An in-memory database is
the default so a broker can run without touching disk.
"""

from __future__ import annotations

import json
import sqlite3
import threading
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
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fills (
    fill_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL,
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
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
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

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "PaperLedger":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ---- writes -----------------------------------------------------
    def record_order(self, order: Any) -> None:
        from .models import Order

        if not isinstance(order, Order):
            raise PaperOrderError("record_order expects an Order")
        with self._lock:
            exists = self._conn.execute(
                "SELECT 1 FROM orders WHERE order_id = ?", (order.order_id,)
            ).fetchone()
            if exists:
                return
            self._conn.execute(
                """INSERT INTO orders
                   (order_id, symbol, side, quantity, order_type, limit_price,
                    reduce_only, timestamp, strategy, metadata, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))""",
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
                ),
            )
            self._conn.commit()

    def record_fill(self, fill: Fill) -> None:
        if not isinstance(fill, Fill):
            raise PaperOrderError("record_fill expects a Fill")
        with self._lock:
            # The fill may reference an order that was skipped; keep the ledger
            # usable by recording the order skeleton only when missing.
            exists = self._conn.execute(
                "SELECT 1 FROM orders WHERE order_id = ?", (fill.order_id,)
            ).fetchone()
            if exists is None:
                raise PaperOrderError(f"cannot record fill for unknown order {fill.order_id!r}")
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
            self._conn.commit()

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

    def get_orders(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM orders ORDER BY created_at, rowid").fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            if item.get("metadata"):
                try:
                    item["metadata"] = json.loads(item["metadata"])
                except json.JSONDecodeError:
                    item["metadata"] = {}
            if item.get("reduce_only") is not None:
                item["reduce_only"] = bool(item["reduce_only"])
            result.append(item)
        return result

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
