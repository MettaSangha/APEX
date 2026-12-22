"""Order, fill, position, and portfolio-result data models.

Accounting invariants (APEX-008): an order is a single complete execution
or a terminal rejection — partial fills are not implemented and fail
closed. Quantities, prices, fees, and slippage are finite, as are a
fill's notional and cash flow (finite factors can still overflow when
multiplied); sides are exactly ``buy``/``sell`` (plus non-executing
``hold`` orders). ``order_id`` is a non-empty string, ``reduce_only`` is
exactly a ``bool``, and ``metadata`` is a mapping or ``None`` (normalized
to ``{}``). Malformed orders raise :class:`PaperOrderError` at
parse/construction time, before any ledger or portfolio mutation.

Price dictation (APEX-003, seam D5): ``metadata`` may not carry a price
field at any nesting depth (``price``/``reference_price``/
``execution_price``/``fill_price``/``limit_price`` and casing/separator
variants), and a market order may not carry a ``limit_price``. Such
fields were previously accepted, persisted, and silently ignored while
the order filled at the market/next-bar price; they now fail closed.
Execution prices are derived from bar/market data only, and the one
legitimate caller-supplied price is a limit order's ``limit_price``.

Numeric policy: ``Decimal``/``Fraction`` (and other ``numbers.Real``
values) are accepted for quantity/price/fees/slippage by conversion to
``float`` with a finiteness check — the same policy as exposure weights
and caps. Booleans and strings are never accepted as numbers.
"""

from __future__ import annotations

import json
import math
import unicodedata
from decimal import Decimal
from numbers import Real
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

import pandas as pd


class PaperOrderError(ValueError):
    """Raised when an order cannot be accepted."""


class InsufficientFunds(PaperOrderError):
    """Raised when a buy order would exceed available cash."""


class InsufficientQuantity(PaperOrderError):
    """Raised when a sell order exceeds a long position."""


class UnknownSymbol(PaperOrderError):
    """Raised when a symbol is not available to the broker."""


def _numeric_to_float(value: Any, name: str, *, allow_nonfinite: bool = False) -> float:
    """Convert a numeric field to ``float`` under the APEX-008 policy.

    ``Decimal``/``Fraction``/other ``Real`` values are accepted by
    conversion; booleans, strings, and complex values are rejected.
    Conversion overflow (e.g. a huge ``Fraction``/``int``) and, unless
    ``allow_nonfinite``, NaN/inf raise :class:`PaperOrderError`.
    """
    if isinstance(value, bool) or not isinstance(value, (Real, Decimal)):
        raise PaperOrderError(f"{name} must be a real number")
    try:
        converted = float(value)
    except (OverflowError, ValueError) as exc:
        raise PaperOrderError(f"{name} must be a finite real number") from exc
    if not allow_nonfinite and not math.isfinite(converted):
        raise PaperOrderError(f"{name} must be a finite real number")
    return converted


def _reject_metadata_price_fields(metadata: Mapping[str, Any]) -> None:
    """Fail closed on price fields buried in order ``metadata`` (D5).

    APEX-003 forbids a strategy dictating its execution/reference price.
    A top-level dict ``price`` already fails as an unknown field, but a
    price key inside ``metadata`` (any casing/separator variant, at any
    nesting depth, including inside lists) was accepted and persisted.
    Nothing reads it today; refusing it keeps the boundary structural
    rather than incidental. Keys are normalized by lowercasing and
    dropping non-alphanumerics, and any key that is or ends with
    ``price`` (``price``, ``referenceprice``, ``limitprice``, ...) is
    refused. Values are not inspected: a note mentioning prices is fine.
    The walk is iterative with a seen-set so cyclic metadata reaches the
    JSON-serializability check instead of recursing forever here.
    """
    stack: list[Any] = [metadata]
    seen: set[int] = set()
    while stack:
        node = stack.pop()
        if isinstance(node, Mapping):
            if id(node) in seen:
                continue
            seen.add(id(node))
            for key, value in node.items():
                if isinstance(key, str):
                    normalized = "".join(
                        char
                        for char in unicodedata.normalize("NFKC", key).lower()
                        if char.isalnum()
                    )
                    if normalized == "price" or normalized.endswith("price"):
                        raise PaperOrderError(
                            f"metadata must not carry a price field ({key!r}); "
                            "execution prices are derived from bar/market "
                            "data only"
                        )
                stack.append(value)
        elif isinstance(node, (list, tuple, set, frozenset)):
            if id(node) in seen:
                continue
            seen.add(id(node))
            stack.extend(node)


@dataclass(frozen=True)
class Order:
    symbol: str
    side: str
    quantity: float
    order_type: str = "market"
    limit_price: float | None = None
    reduce_only: bool = False
    timestamp: Any = None
    order_id: str = field(default_factory=lambda: f"ord_{uuid.uuid4().hex[:12]}")
    strategy: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise PaperOrderError("symbol must be a non-empty string")
        if not isinstance(self.side, str):
            raise PaperOrderError(f"unsupported side {self.side!r}; expected buy or sell")
        side = self.side.lower()
        if side not in {"buy", "sell", "hold"}:
            raise PaperOrderError(f"unsupported side {self.side!r}; expected buy or sell")
        if not isinstance(self.order_id, str) or not self.order_id:
            raise PaperOrderError("order_id must be a non-empty string")
        if type(self.reduce_only) is not bool:
            raise PaperOrderError("reduce_only must be a bool")
        if self.metadata is None:
            object.__setattr__(self, "metadata", {})
        elif not isinstance(self.metadata, Mapping):
            raise PaperOrderError("metadata must be a mapping or None")
        else:
            # Copy so later caller mutation cannot rewrite a frozen order,
            # and fail here (not inside the ledger transaction) if the
            # content cannot be persisted as JSON.
            metadata = dict(self.metadata)
            _reject_metadata_price_fields(metadata)
            try:
                json.dumps(metadata, default=str)
            except (TypeError, ValueError) as exc:
                raise PaperOrderError("metadata must be JSON-serializable") from exc
            object.__setattr__(self, "metadata", metadata)
        if self.strategy is not None and not isinstance(self.strategy, str):
            raise PaperOrderError("strategy must be a string or None")
        if side == "hold":
            # Hold is non-executing: quantity type is still validated, but
            # a NaN/inf placeholder quantity normalizes to zero.
            _numeric_to_float(self.quantity, "quantity", allow_nonfinite=True)
            object.__setattr__(self, "quantity", 0.0)
            object.__setattr__(self, "order_type", "market")
        else:
            quantity = _numeric_to_float(self.quantity, "quantity")
            if quantity <= 0:
                raise PaperOrderError("quantity must be positive and finite")
            object.__setattr__(self, "quantity", quantity)
        if not isinstance(self.order_type, str) or self.order_type not in {
            "market",
            "limit",
        }:
            raise PaperOrderError("order_type must be 'market' or 'limit'")
        if self.order_type == "limit" and self.limit_price is None:
            raise PaperOrderError("limit orders require limit_price")
        if self.order_type == "market" and self.limit_price is not None:
            # D5: a limit_price on a market order was persisted and
            # silently ignored while the order filled at market. Refuse
            # the ambiguous price claim instead of guessing intent;
            # callers wanting a limit must say order_type="limit".
            raise PaperOrderError(
                "market orders must not carry limit_price; "
                "use order_type='limit' for a limit order"
            )
        if self.limit_price is not None:
            limit_price = _numeric_to_float(self.limit_price, "limit_price")
            if limit_price <= 0:
                raise PaperOrderError("limit_price must be positive and finite")
            object.__setattr__(self, "limit_price", limit_price)
        if "limit_price" not in self.__dict__:
            object.__setattr__(self, "limit_price", None)

    @property
    def normalized_side(self) -> str:
        return str(self.side).lower()

    @property
    def is_buy(self) -> bool:
        return self.normalized_side == "buy"

    @property
    def is_sell(self) -> bool:
        return self.normalized_side == "sell"

    def to_dict(self) -> dict[str, Any]:
        data = {
            "order_id": self.order_id,
            "symbol": self.symbol,
            "side": self.normalized_side,
            "quantity": float(self.quantity),
            "order_type": self.order_type,
            "limit_price": self.limit_price,
            "reduce_only": bool(self.reduce_only),
            "timestamp": self.timestamp,
            "strategy": self.strategy,
        }
        if self.metadata:
            data["metadata"] = dict(self.metadata)
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Order":
        if not isinstance(data, Mapping):
            raise PaperOrderError("order data must be a mapping")
        kwargs = dict(data)
        # Sort by string form: unknown keys may mix types (e.g. 1 and "x"),
        # and sorting them directly would raise a raw TypeError.
        unknown = sorted(set(kwargs) - _ORDER_FIELDS, key=str)
        if unknown:
            raise PaperOrderError(f"unknown order field(s): {', '.join(map(str, unknown))}")
        missing = sorted({"symbol", "side", "quantity"} - set(kwargs))
        if missing:
            raise PaperOrderError(f"missing order field(s): {', '.join(missing)}")
        return cls(**kwargs)


@dataclass(frozen=True)
class Fill:
    order_id: str
    symbol: str
    side: str
    quantity: float
    price: float
    fees: float = 0.0
    slippage: float = 0.0
    timestamp: Any = None
    status: str = "filled"

    def __post_init__(self) -> None:
        # A fill is a complete execution of its order: partial fills are
        # not implemented, so anything but status "filled" (and a quantity
        # equal to the order's, enforced by the ledger) fails closed
        # instead of silently corrupting cash/positions.
        if not isinstance(self.order_id, str) or not self.order_id:
            raise PaperOrderError("fill order_id must be a non-empty string")
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise PaperOrderError("fill symbol must be a non-empty string")
        if not isinstance(self.side, str) or self.side.lower() not in {"buy", "sell"}:
            raise PaperOrderError(f"unsupported fill side {self.side!r}; expected buy or sell")
        if self.status != "filled":
            raise PaperOrderError(
                f"unsupported fill status {self.status!r}; partial fills are not implemented"
            )
        for name in ("quantity", "price", "fees", "slippage"):
            object.__setattr__(
                self, name, _numeric_to_float(getattr(self, name), f"fill {name}")
            )
        if self.quantity <= 0:
            raise PaperOrderError("filled quantity must be positive")
        if self.price <= 0:
            raise PaperOrderError("fill price must be positive")
        if self.fees < 0 or self.slippage < 0:
            raise PaperOrderError("fees and slippage must be non-negative")
        # Finite factors can still overflow: quantity * price (and the
        # resulting cash flow once fees are included) must be finite, or
        # recording the fill would write infinite cash/positions.
        if not math.isfinite(self.notional):
            raise PaperOrderError("fill notional (quantity * price) must be finite")
        if not math.isfinite(self.cash_flow):
            raise PaperOrderError("fill cash flow must be finite")

    @property
    def notional(self) -> float:
        return float(self.quantity) * float(self.price)

    @property
    def signed_quantity(self) -> float:
        return float(self.quantity) if self.side.lower() == "buy" else -float(self.quantity)

    @property
    def cash_flow(self) -> float:
        """Cash impact: negative for buys, positive for sells, fees included."""
        sign = -1.0 if self.side.lower() == "buy" else 1.0
        return sign * self.notional - self.fees

    def to_dict(self) -> dict[str, Any]:
        return {
            "order_id": self.order_id,
            "symbol": self.symbol,
            "side": self.side,
            "quantity": float(self.quantity),
            "price": float(self.price),
            "fees": float(self.fees),
            "slippage": float(self.slippage),
            "timestamp": self.timestamp,
            "status": self.status,
        }


@dataclass
class Position:
    symbol: str
    quantity: float = 0.0
    average_cost: float = 0.0
    realized_pnl: float = 0.0

    @property
    def is_flat(self) -> bool:
        return abs(float(self.quantity)) < 1e-15

    @property
    def signed_quantity(self) -> float:
        return float(self.quantity)

    def market_value(self, price: float) -> float:
        return float(self.quantity) * float(price)

    def unrealized_pnl(self, price: float) -> float:
        return float(self.quantity) * (float(price) - self.average_cost)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "quantity": float(self.quantity),
            "average_cost": float(self.average_cost),
            "realized_pnl": float(self.realized_pnl),
        }


@dataclass
class PortfolioResult:
    """Result of a paper or simple portfolio run.

    ``equity`` and ``returns`` are pandas Series indexed by timestamp, while
    ``weights`` is a timestamp x asset DataFrame. Mapping access keeps the
    result convenient in notebooks and tests.
    """

    equity: pd.Series
    returns: pd.Series
    weights: pd.DataFrame
    trades: list[Fill] | None = None
    cash: pd.Series | None = None
    positions: pd.DataFrame | None = None
    initial_equity: float = 0.0
    final_equity: float = 0.0
    total_return: float = 0.0
    annualized_return: float = 0.0
    annualized_volatility: float = 0.0
    sharpe: float = 0.0
    max_drawdown: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "initial_equity": self.initial_equity,
            "final_equity": self.final_equity,
            "total_return": self.total_return,
            "annualized_return": self.annualized_return,
            "annualized_volatility": self.annualized_volatility,
            "sharpe": self.sharpe,
            "max_drawdown": self.max_drawdown,
            "equity": self.equity.to_dict(),
            "returns": self.returns.to_dict(),
            "weights": self.weights.to_dict(),
            "trades": [trade.to_dict() for trade in (self.trades or [])],
            "cash": self.cash.to_dict() if self.cash is not None else None,
            "positions": self.positions.to_dict() if self.positions is not None else None,
        }

    def __getitem__(self, key: str) -> Any:
        if key in {"equity", "returns", "weights", "trades", "cash", "positions"}:
            return getattr(self, key)
        return getattr(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


_ORDER_FIELDS = frozenset(
    {
        "symbol",
        "side",
        "quantity",
        "order_type",
        "limit_price",
        "reduce_only",
        "timestamp",
        "order_id",
        "strategy",
        "metadata",
    }
)


def order_from_any(order: Any) -> Order:
    """Parse an order from an ``Order``, a mapping, or ``"SYMBOL side"``.

    Mapping contract (APEX-008 / A8): ``action`` is an alias for ``side``
    when ``side`` is absent. If both are present they must agree
    (case-insensitively); a conflict, an unknown action/side, an unknown
    field, or a missing required field raises :class:`PaperOrderError`
    before any ledger or portfolio state is touched. Parsing never
    guesses: malformed input is rejected, not repaired.
    """
    if isinstance(order, Order):
        return order
    if isinstance(order, Mapping):
        data = dict(order)
        # APEX-008/A8: `action` is an alias for `side` (must agree if both).
        if "action" in data:
            action = data.pop("action")
            if "side" in data:
                if str(data["side"]).lower() != str(action).lower():
                    raise PaperOrderError(
                        f"conflicting side {data['side']!r} and action {action!r}"
                    )
            else:
                data["side"] = action
        # APEX-003: fail closed on unknown keys. In particular a strategy
        # cannot smuggle an execution/reference ``price`` through a dict
        # order; fill prices are derived from bar/market data only.
        unknown = sorted(set(data) - _ORDER_FIELDS, key=repr)
        if unknown:
            raise PaperOrderError(f"unknown order fields: {unknown}")
        return Order.from_dict(data)
    if isinstance(order, str):
        parts = order.split()
        if len(parts) == 2:
            return Order(symbol=parts[0], side=parts[1], quantity=1.0)
        raise PaperOrderError(f"cannot parse order string {order!r}")
    raise PaperOrderError(f"unsupported order type {type(order)!r}")


__all__ = [
    "Fill",
    "InsufficientFunds",
    "InsufficientQuantity",
    "Order",
    "PaperOrderError",
    "PortfolioResult",
    "Position",
    "UnknownSymbol",
    "order_from_any",
]
