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
    _numeric_to_float,
    order_from_any,
)


@dataclass(frozen=True)
class Rejection:
    order_id: str
    symbol: str
    side: str
    reason: str
    status: str = "rejected"
    persisted: bool = False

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
            "persisted": self.persisted,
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
        # Strict opt-in (N1): allow_short must be exactly a bool, like
        # Order.reduce_only and the risk-engine flag. A truthy string such
        # as "false" (e.g. plumbed from config/env), 1, None, or
        # np.bool_(True) is not consent to short and fails closed before
        # any ledger is opened or created.
        if type(allow_short) is not bool:
            raise PaperOrderError("allow_short must be a bool")
        # Numeric policy (N3, same as models): Decimal/Fraction/NumPy
        # numbers convert to float with a finiteness check; booleans
        # (incl. np.bool_) and strings are never accepted as numbers, so
        # initial_cash=True or fee_bps="5" cannot silently misprice.
        self.initial_cash = _numeric_to_float(initial_cash, "initial_cash")
        self.fee_bps = _numeric_to_float(fee_bps, "fee_bps")
        self.slippage_bps = _numeric_to_float(slippage_bps, "slippage_bps")
        self.commission = _numeric_to_float(commission, "commission")
        if self.initial_cash < 0:
            raise ValueError("initial_cash must be non-negative")
        if self.fee_bps < 0 or self.slippage_bps < 0 or self.commission < 0:
            raise ValueError("fees, slippage, and commission must be non-negative")
        self.allow_short = allow_short
        self.market = str(market)
        self.timestamp = timestamp
        self._prices = prices
        if ledger is not None:
            self.ledger = ledger
        else:
            self.ledger = PaperLedger(ledger_path, initial_cash=self.initial_cash)

    # ---- pricing ------------------------------------------------------
    def _reference_price(self, symbol: str, price: float | None = None) -> float:
        # Every price source (explicit argument, callable, frame, series,
        # mapping) goes through the models numeric policy (N3): booleans
        # incl. np.bool_ and strings are rejected, never coerced via
        # float() — price=True/np.bool_(True) must not fill at 1.0 and
        # price="100" must not parse. Decimal/Fraction/NumPy numbers are
        # accepted by conversion with a finiteness check.
        if price is not None:
            value = _numeric_to_float(price, f"reference price for {symbol}")
            if value <= 0:
                raise PaperOrderError(f"invalid reference price for {symbol}")
            return value
        if self._prices is None:
            raise UnknownSymbol(f"no price source for {symbol}")
        try:
            if callable(self._prices):
                raw = self._prices(symbol)
            elif isinstance(self._prices, pd.DataFrame):
                if symbol in self._prices.columns:
                    series = self._prices[symbol].dropna()
                    if series.empty:
                        raise UnknownSymbol(f"no price for {symbol}")
                    raw = series.iloc[-1]
                else:
                    raise UnknownSymbol(f"symbol {symbol!r} not in price frame")
            elif isinstance(self._prices, pd.Series):
                # A Series price source is a symbol->price mapping: look
                # up the order's own symbol. Never drop NaNs and take
                # another element (that filled buy BTC at ETH's price,
                # and filled instead of rejecting when BTC was NaN).
                # A missing symbol raises here; a NaN/non-finite/bool/
                # string value is rejected by _numeric_to_float below;
                # duplicate index entries make loc return a Series,
                # which likewise fails closed as ambiguous.
                if symbol not in self._prices.index:
                    raise UnknownSymbol(f"symbol {symbol!r} not in price series")
                raw = self._prices.loc[symbol]
            elif isinstance(self._prices, Mapping):
                if symbol not in self._prices:
                    raise UnknownSymbol(f"symbol {symbol!r} not in price map")
                raw = self._prices[symbol]
            else:
                raise UnknownSymbol(f"unsupported price source for {symbol}")
            value = _numeric_to_float(raw, f"price for {symbol}")
        except UnknownSymbol:
            raise
        except PaperOrderError as exc:
            raise UnknownSymbol(str(exc)) from exc
        except Exception as exc:
            raise UnknownSymbol(f"cannot resolve price for {symbol}: {exc}") from exc
        if value <= 0:
            raise UnknownSymbol(f"invalid price for {symbol}: {value}")
        return value

    # ---- order entry --------------------------------------------------
    def _reject(self, order: Order, reason: str, *, persisted: bool = True) -> Rejection:
        """Return a rejection, optionally persisting it as a terminal tombstone."""
        if persisted:
            try:
                self.ledger.record_rejected_order(order, reason)
            except PaperOrderError as exc:
                return Rejection(
                    order.order_id,
                    order.symbol,
                    order.normalized_side,
                    f"{reason}; could not record rejection: {exc}",
                    persisted=False,
                )
        return Rejection(
            order.order_id,
            order.symbol,
            order.normalized_side,
            reason,
            persisted=persisted,
        )

    def submit_order(
        self,
        order: Order | Mapping[str, Any] | str,
        *,
        timestamp: Any = None,
    ) -> Fill | Rejection:
        """Submit an order and return a fill or a rejection.

        APEX-003: there is deliberately no reference-price parameter. The
        execution reference comes only from the broker's configured price
        source (operator-supplied market data) or, inside the paper
        engine, from bar data via :meth:`_execute_at_reference`. A caller
        -- in particular a strategy -- cannot dictate its own fill price.

        The order ID is the idempotency key. A duplicate with the same trade
        payload returns the original fill or rejection; a duplicate with a
        different payload is rejected without modifying the original. A
        validation rejection is persisted as a terminal tombstone with status
        ``rejected`` and a reason, so it remains rejected after restart and a
        retry cannot accidentally execute it. A fill commit is atomic with the
        order and accounting rows.
        """
        return self._submit(order, reference_price=None, timestamp=timestamp)

    def _execute_at_reference(
        self,
        order: Order | Mapping[str, Any] | str,
        *,
        reference_price: float,
        timestamp: Any = None,
    ) -> Fill | Rejection:
        """Engine-internal execution at a bar-derived reference price.

        Only the paper engine calls this, with the next bar's open. It is
        not part of the public/strategy surface: strategies never receive
        the broker (see PaperContext), so they cannot reach this method
        through any supported interface.
        """
        return self._submit(
            order, reference_price=float(reference_price), timestamp=timestamp
        )

    def _submit(
        self,
        order: Order | Mapping[str, Any] | str,
        *,
        reference_price: float | None,
        timestamp: Any = None,
    ) -> Fill | Rejection:
        parsed = order_from_any(order)
        if parsed.normalized_side == "hold":
            return Rejection(
                parsed.order_id,
                parsed.symbol,
                parsed.side,
                "hold order has no target",
                persisted=False,
            )
        if timestamp is not None:
            parsed = _replace_timestamp(parsed, timestamp)

        existing = self.ledger.get_order(parsed.order_id)
        if existing is not None:
            try:
                same_payload = _same_paper_order(parsed, existing)
            except (TypeError, ValueError, OverflowError):
                same_payload = False
            if not same_payload:
                return Rejection(
                    parsed.order_id,
                    parsed.symbol,
                    parsed.side,
                    "order_id reused with different payload",
                    persisted=False,
                )
            try:
                fills = self.ledger.get_fills(parsed.order_id)
            except PaperOrderError as exc:
                return Rejection(
                    parsed.order_id,
                    parsed.symbol,
                    parsed.side,
                    f"stored fill is invalid; ledger inconsistency: {exc}",
                    persisted=False,
                )
            if fills:
                if str(existing.get("status")) != "filled":
                    return Rejection(
                        parsed.order_id,
                        parsed.symbol,
                        parsed.side,
                        "order has fills but is not marked filled; ledger inconsistency",
                        persisted=False,
                    )
                if len(fills) > 1:
                    return Rejection(
                        parsed.order_id,
                        parsed.symbol,
                        parsed.side,
                        "order has multiple fills; ledger inconsistency",
                        persisted=False,
                    )
                return fills[0]
            status = str(existing.get("status"))
            if status == "rejected":
                return Rejection(
                    parsed.order_id,
                    parsed.symbol,
                    parsed.side,
                    str(existing.get("rejection_reason") or "rejected"),
                    persisted=True,
                )
            if status == "filled":
                return Rejection(
                    parsed.order_id,
                    parsed.symbol,
                    parsed.side,
                    "order marked filled but has no fill; ledger inconsistency",
                    persisted=False,
                )
            return Rejection(
                parsed.order_id,
                parsed.symbol,
                parsed.side,
                "duplicate order is not terminal; refusing to execute",
                persisted=False,
            )

        try:
            reference = self._reference_price(parsed.symbol, reference_price)
        except (PaperOrderError, UnknownSymbol) as exc:
            return self._reject(parsed, str(exc))

        if parsed.order_type == "limit":
            if parsed.is_buy and parsed.limit_price is not None and parsed.limit_price < reference:
                return self._reject(parsed, "limit price not crossed")
            if parsed.is_sell and parsed.limit_price is not None and parsed.limit_price > reference:
                return self._reject(parsed, "limit price not crossed")
            execution_price = float(parsed.limit_price)
        else:
            execution_price = reference * (1.0 + self.slippage_bps / 10_000.0) if parsed.is_buy else reference * (1.0 - self.slippage_bps / 10_000.0)

        position = self.ledger.get_position(parsed.symbol)
        signed_quantity = float(parsed.quantity) if parsed.is_buy else -float(parsed.quantity)
        new_quantity = position.quantity + signed_quantity
        if new_quantity < -1e-15 and not self.allow_short:
            return self._reject(parsed, "insufficient quantity")
        # Finite quantity/price can still overflow notional, fees, or the
        # execution price itself (extreme slippage). That is a rejection
        # under the Fill|Rejection contract, never an exception escaping
        # submit_order (M3) — for sells as well as buys.
        if not math.isfinite(execution_price) or execution_price <= 0:
            return self._reject(parsed, "non-finite execution price")
        notional = float(parsed.quantity) * execution_price
        fees = notional * self.fee_bps / 10_000.0 + self.commission
        if not math.isfinite(notional) or not math.isfinite(fees):
            return self._reject(parsed, "non-finite notional or fees")
        if parsed.is_buy and notional + fees > self.ledger.get_cash() + 1e-9:
            return self._reject(parsed, "insufficient funds")

        try:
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
        except PaperOrderError as exc:
            return self._reject(parsed, str(exc))
        try:
            self.ledger.record_filled_order(parsed, fill)
        except PaperOrderError as exc:
            return Rejection(
                parsed.order_id,
                parsed.symbol,
                parsed.side,
                str(exc),
                persisted=False,
            )
        return fill
    def buy(
        self,
        symbol: str,
        quantity: float,
        *,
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
            timestamp=timestamp,
        )

    def sell(
        self,
        symbol: str,
        quantity: float,
        *,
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

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        return self.ledger.get_order(order_id)

    def get_orders(self) -> list[dict[str, Any]]:
        return self.ledger.get_orders()

    def get_rejections(self) -> list[Rejection]:
        return [
            Rejection(
                order_id=str(row["order_id"]),
                symbol=str(row["symbol"]),
                side=str(row["side"]),
                reason=str(row.get("rejection_reason") or "rejected"),
                persisted=True,
            )
            for row in self.ledger.get_rejections()
        ]

    def get_ledger(self) -> PaperLedger:
        return self.ledger

    def snapshot(self) -> dict[str, Any]:
        return self.ledger.snapshot()


def _replace_timestamp(order: Order, timestamp: Any) -> Order:
    from dataclasses import replace

    return replace(order, timestamp=timestamp)


__all__ = ["PaperBroker", "Rejection"]
