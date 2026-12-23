"""Order, fill, position, and portfolio-result data models."""

from __future__ import annotations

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
        if not str(self.symbol).strip():
            raise PaperOrderError("symbol must not be empty")
        side = str(self.side).lower()
        if side not in {"buy", "sell", "hold"}:
            raise PaperOrderError(f"unsupported side {self.side!r}; expected buy or sell")
        if side == "hold":
            object.__setattr__(self, "quantity", 0.0)
            object.__setattr__(self, "order_type", "market")
        elif float(self.quantity) <= 0:
            raise PaperOrderError("quantity must be positive")
        if self.order_type not in {"market", "limit"}:
            raise PaperOrderError("order_type must be 'market' or 'limit'")
        if self.order_type == "limit" and self.limit_price is None:
            raise PaperOrderError("limit orders require limit_price")
        if self.limit_price is not None and float(self.limit_price) <= 0:
            raise PaperOrderError("limit_price must be positive")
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
        kwargs = dict(data)
        kwargs.pop("metadata", None)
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
        if float(self.quantity) <= 0:
            raise PaperOrderError("filled quantity must be positive")
        if float(self.price) <= 0:
            raise PaperOrderError("fill price must be positive")
        if float(self.fees) < 0 or float(self.slippage) < 0:
            raise PaperOrderError("fees and slippage must be non-negative")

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


def order_from_any(order: Any) -> Order:
    if isinstance(order, Order):
        return order
    if isinstance(order, Mapping):
        data = dict(order)
        if "action" in data:
            action = data.pop("action")
            if not isinstance(action, str) or not action:
                raise PaperOrderError("action must be a non-empty string")
            if "side" in data:
                side = data["side"]
                if not isinstance(side, str) or not side:
                    raise PaperOrderError("side must be a non-empty string")
                if side.lower() != action.lower():
                    raise PaperOrderError(
                        "conflicting 'side' and 'action' values"
                    )
            else:
                data["side"] = action
        elif "side" in data:
            side = data["side"]
            if not isinstance(side, str) or not side:
                raise PaperOrderError("side must be a non-empty string")
        if "side" not in data:
            raise PaperOrderError("order mapping must contain 'side' or 'action'")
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
