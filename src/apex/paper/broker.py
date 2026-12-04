"""Paper broker with explicit fill accounting and no live order paths."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import pandas as pd

from .ledger import PaperLedger
from .models import (
    Fill,
    InsufficientFunds,
    InsufficientQuantity,
    Order,
    PaperOrderError,
    Position,
    UnknownSymbol,
    order_from_any,
)


@dataclass(frozen=True)
class Rejection:
    order_id: str
    symbol: str
    side: str
    reason: str
    status: str = "rejected"

    @property
    def ok(self) -> bool:
        return False

    def to_dict(self) -> dict[str, Any]:
        return {
            "order_id": self.order_id,
            "symbol": self.symbol,
            "side": self.side,
            "reason": self.reason,
            "status": self.status,
        }


def _same_paper_order(order: Order, stored: Mapping[str, Any]) -> bool:
    """Compare the trade-identifying fields of an order and a stored order."""
    stored_limit = stored.get("limit_price")
    return (
        str(stored.get("symbol")) == order.symbol
        and str(stored.get("side", "")).lower() == order.normalized_side
        and float(stored.get("quantity", 0.0)) == float(order.quantity)
        and str(stored.get("order_type")) == order.order_type
        and (
            (stored_limit is None and order.limit_price is None)
            or (
                stored_limit is not None
                and order.limit_price is not None
                and float(stored_limit) == float(order.limit_price)
            )
        )
        and bool(stored.get("reduce_only")) == bool(order.reduce_only)
    )


class PaperBroker:
    """A deterministic, paper-only spot broker.

    Orders fill at a reference price adjusted by slippage, with fees charged on
    notional. Market orders execute immediately; limit orders execute only when
    the reference price is on the profitable side of the limit. The broker never
    submits an order to an exchange.
    """

    def __init__(
        self,
        initial_cash: float = 100_000.0,
        *,
        fee_bps: float = 5.0,
        slippage_bps: float = 2.0,
        commission: float = 0.0,
        prices: Mapping[str, float] | pd.Series | pd.DataFrame | Callable[[str], float] | None = None,
        ledger: PaperLedger | None = None,
        ledger_path: str | Path | None = None,
        allow_short: bool = False,
        market: str = "binanceus",
        timestamp: Any = None,
    ) -> None:
        if float(initial_cash) < 0:
            raise ValueError("initial_cash must be non-negative")
        if float(fee_bps) < 0 or float(slippage_bps) < 0 or float(commission) < 0:
            raise ValueError("fees, slippage, and commission must be non-negative")
        self.initial_cash = float(initial_cash)
        self.fee_bps = float(fee_bps)
        self.slippage_bps = float(slippage_bps)
        self.commission = float(commission)
        self.allow_short = bool(allow_short)
        self.market = str(market)
        self.timestamp = timestamp
        self._prices = prices
        self._rejections: list[Rejection] = []
        self._orders: list[Order] = []
        self._fills: list[Fill] = []
        if ledger is not None:
            self.ledger = ledger
        else:
            self.ledger = PaperLedger(ledger_path, initial_cash=self.initial_cash)

    # ---- pricing ------------------------------------------------------
    def _reference_price(self, symbol: str, price: float | None = None) -> float:
        if price is not None:
            value = float(price)
            if not math.isfinite(value) or value <= 0:
                raise PaperOrderError(f"invalid reference price for {symbol}")
            return value
        if self._prices is None:
            raise UnknownSymbol(f"no price source for {symbol}")
        try:
            if callable(self._prices):
                value = float(self._prices(symbol))
            elif isinstance(self._prices, pd.DataFrame):
                if symbol in self._prices.columns:
                    series = self._prices[symbol].dropna()
                    if series.empty:
                        raise UnknownSymbol(f"no price for {symbol}")
                    value = float(series.iloc[-1])
                else:
                    raise UnknownSymbol(f"symbol {symbol!r} not in price frame")
            elif isinstance(self._prices, pd.Series):
                if symbol in self._prices.index:
                    series = self._prices.dropna()
                    value = float(series.iloc[-1])
                else:
                    raise UnknownSymbol(f"symbol {symbol!r} not in price series")
            elif isinstance(self._prices, Mapping):
                if symbol not in self._prices:
                    raise UnknownSymbol(f"symbol {symbol!r} not in price map")
                value = float(self._prices[symbol])
            else:
                raise UnknownSymbol(f"unsupported price source for {symbol}")
        except UnknownSymbol:
            raise
        except Exception as exc:
            raise UnknownSymbol(f"cannot resolve price for {symbol}: {exc}") from exc
        if not math.isfinite(value) or value <= 0:
            raise UnknownSymbol(f"invalid price for {symbol}: {value}")
        return float(value)

    # ---- order entry --------------------------------------------------
    def submit_order(
        self,
        order: Order | Mapping[str, Any] | str,
        *,
        price: float | None = None,
        timestamp: Any = None,
    ) -> Fill | Rejection:
        """Submit an order and return a fill or a rejection.

        Valid orders are recorded in the ledger before execution and filled at
        the current reference price. Insufficient funds, unknown symbols, and
        over-selling returns a :class:`Rejection` rather than trading.
        """
        parsed = order_from_any(order)
        if parsed.normalized_side == "hold":
            return Rejection(parsed.order_id, parsed.symbol, parsed.side, "hold order has no target")
        if timestamp is not None:
            parsed = _replace_timestamp(parsed, timestamp)
        # Order IDs are idempotent only for the same payload.  A retry with a
        # different symbol/side/quantity must not be attributed to the original
        # fill or silently executed as the original order.
        existing_orders = [
            order
            for order in self.ledger.get_orders()
            if order.get("order_id") == parsed.order_id
        ]
        if existing_orders:
            original = existing_orders[0]
            if not _same_paper_order(parsed, original):
                return Rejection(
                    parsed.order_id,
                    parsed.symbol,
                    parsed.side,
                    "order_id reused with different payload",
                )
            existing_fills = self.ledger.get_fills(parsed.order_id)
            if existing_fills:
                return existing_fills[0]
        try:
            self.ledger.record_order(parsed)
        except PaperOrderError as exc:
            return Rejection(parsed.order_id, parsed.symbol, parsed.side, str(exc))
        try:
            reference = self._reference_price(parsed.symbol, price)
        except (PaperOrderError, UnknownSymbol) as exc:
            self._rejections.append(Rejection(parsed.order_id, parsed.symbol, parsed.side, str(exc)))
            return Rejection(parsed.order_id, parsed.symbol, parsed.side, str(exc))

        if parsed.order_type == "limit":
            if parsed.is_buy and parsed.limit_price is not None and parsed.limit_price < reference:
                self._rejections.append(
                    Rejection(parsed.order_id, parsed.symbol, parsed.side, "limit price not crossed")
                )
                return Rejection(parsed.order_id, parsed.symbol, parsed.side, "limit price not crossed")
            if parsed.is_sell and parsed.limit_price is not None and parsed.limit_price > reference:
                self._rejections.append(
                    Rejection(parsed.order_id, parsed.symbol, parsed.side, "limit price not crossed")
                )
                return Rejection(parsed.order_id, parsed.symbol, parsed.side, "limit price not crossed")
            execution_price = float(parsed.limit_price)
        else:
            execution_price = reference * (1.0 + self.slippage_bps / 10_000.0) if parsed.is_buy else reference * (1.0 - self.slippage_bps / 10_000.0)

        position = self.ledger.get_position(parsed.symbol)
        signed_quantity = float(parsed.quantity) if parsed.is_buy else -float(parsed.quantity)
        new_quantity = position.quantity + signed_quantity
        if new_quantity < -1e-15 and not self.allow_short:
            self._rejections.append(
                Rejection(parsed.order_id, parsed.symbol, parsed.side, "insufficient quantity")
            )
            return Rejection(parsed.order_id, parsed.symbol, parsed.side, "insufficient quantity")
        notional = float(parsed.quantity) * execution_price
        fees = notional * self.fee_bps / 10_000.0 + self.commission
        if parsed.is_buy and notional + fees > self.ledger.get_cash() + 1e-9:
            self._rejections.append(
                Rejection(parsed.order_id, parsed.symbol, parsed.side, "insufficient funds")
            )
            return Rejection(parsed.order_id, parsed.symbol, parsed.side, "insufficient funds")

        fill = Fill(
            order_id=parsed.order_id,
            symbol=parsed.symbol,
            side=parsed.normalized_side,
            quantity=float(parsed.quantity),
            price=float(execution_price),
            fees=float(fees),
            slippage=float(abs(execution_price - reference)),
            timestamp=timestamp if timestamp is not None else parsed.timestamp,
        )
        try:
            self.ledger.record_fill(fill)
        except PaperOrderError as exc:
            return Rejection(parsed.order_id, parsed.symbol, parsed.side, str(exc))
        self._orders.append(parsed)
        self._fills.append(fill)
        return fill

    def buy(
        self,
        symbol: str,
        quantity: float,
        *,
        price: float | None = None,
        order_type: str = "market",
        limit_price: float | None = None,
        timestamp: Any = None,
    ) -> Fill | Rejection:
        return self.submit_order(
            Order(
                symbol=symbol,
                side="buy",
                quantity=quantity,
                order_type=order_type,
                limit_price=limit_price,
                timestamp=timestamp,
            ),
            price=price,
            timestamp=timestamp,
        )

    def sell(
        self,
        symbol: str,
        quantity: float,
        *,
        price: float | None = None,
        order_type: str = "market",
        limit_price: float | None = None,
        timestamp: Any = None,
    ) -> Fill | Rejection:
        return self.submit_order(
            Order(
                symbol=symbol,
                side="sell",
                quantity=quantity,
                order_type=order_type,
                limit_price=limit_price,
                timestamp=timestamp,
            ),
            price=price,
            timestamp=timestamp,
        )

    def market_buy(self, symbol: str, quantity: float, **kwargs: Any) -> Fill | Rejection:
        return self.buy(symbol, quantity, **kwargs)

    def market_sell(self, symbol: str, quantity: float, **kwargs: Any) -> Fill | Rejection:
        return self.sell(symbol, quantity, **kwargs)

    # ---- reads --------------------------------------------------------
    def get_position(self, symbol: str) -> Position:
        return self.ledger.get_position(symbol)

    def get_positions(self) -> dict[str, Position]:
        return self.ledger.get_positions()

    def get_cash(self) -> float:
        return self.ledger.get_cash()

    def get_equity(self, prices: Mapping[str, float] | None = None) -> float:
        if prices is None and isinstance(self._prices, Mapping):
            prices = dict(self._prices)
        return self.ledger.equity(prices)

    def get_fills(self, order_id: str | None = None) -> list[Fill]:
        return self.ledger.get_fills(order_id)

    def get_orders(self) -> list[dict[str, Any]]:
        return self.ledger.get_orders()

    def get_rejections(self) -> list[Rejection]:
        return list(self._rejections)

    def get_ledger(self) -> PaperLedger:
        return self.ledger

    def snapshot(self) -> dict[str, Any]:
        return self.ledger.snapshot()


def _replace_timestamp(order: Order, timestamp: Any) -> Order:
    from dataclasses import replace

    return replace(order, timestamp=timestamp)


__all__ = ["PaperBroker", "Rejection"]
