"""Event-driven paper-trading engine.

The engine walks a panel bar by bar, lets a strategy submit paper orders, and
records fills, cash, positions, and an equity curve. It has no network or
live-order code path; every order goes through :class:`PaperBroker`.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from .broker import PaperBroker, Rejection
from .ledger import PaperLedger
from .models import Fill, Order, PaperOrderError, Position, order_from_any


@dataclass
class PaperContext:
    """State exposed to a strategy on each bar."""

    broker: PaperBroker
    index: int
    timestamp: Any
    prices: Mapping[str, float]
    bar: Mapping[str, Any] | None = None

    @property
    def cash(self) -> float:
        return self.broker.get_cash()

    def position(self, symbol: str) -> Position:
        return self.broker.get_position(symbol)

    def positions(self) -> dict[str, Position]:
        return self.broker.get_positions()

    def equity(self, prices: Mapping[str, float] | None = None) -> float:
        return self.broker.get_equity(prices if prices is not None else self.prices)

    def market_value(self, symbol: str, price: float | None = None) -> float:
        position = self.broker.get_position(symbol)
        return position.market_value(self.prices.get(symbol, price or 0.0))

    def order(self, symbol: str, side: str, quantity: float, **kwargs: Any) -> Order:
        return Order(symbol=symbol, side=side, quantity=quantity, **kwargs)

    def buy(self, symbol: str, quantity: float, **kwargs: Any) -> Order:
        return self.order(symbol, "buy", quantity, **kwargs)

    def sell(self, symbol: str, quantity: float, **kwargs: Any) -> Order:
        return self.order(symbol, "sell", quantity, **kwargs)

    def submit(self, order: Any) -> Fill | Rejection:
        if isinstance(order, (list, tuple)):
            fills: list[Fill | Rejection] = []
            for item in order:
                fills.append(self.submit(item))
            return fills  # type: ignore[return-value]
        return self.broker.submit_order(order, price=self.prices.get(str(order.symbol)) if isinstance(order, Order) else None)


@dataclass
class PaperRunResult:
    equity: pd.Series
    returns: pd.Series
    fills: list[Fill]
    rejections: list[Rejection]
    orders: list[Order]
    positions: pd.DataFrame
    timestamps: pd.Index
    initial_equity: float
    final_equity: float
    total_return: float
    annual_return: float
    annual_volatility: float
    sharpe: float
    max_drawdown: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "initial_equity": self.initial_equity,
            "final_equity": self.final_equity,
            "total_return": self.total_return,
            "annual_return": self.annual_return,
            "annual_volatility": self.annual_volatility,
            "sharpe": self.sharpe,
            "max_drawdown": self.max_drawdown,
            "equity": self.equity.to_dict(),
            "returns": self.returns.to_dict(),
            "fills": [fill.to_dict() for fill in self.fills],
            "rejections": [rejection.to_dict() for rejection in self.rejections],
            "orders": [order.to_dict() for order in self.orders],
            "positions": self.positions.to_dict(),
        }

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


def _panel_inputs(bars: Any) -> tuple[np.ndarray, list[str], pd.DataFrame, pd.DataFrame]:
    """Return (timestamps, symbols, closes, opens) for supported inputs."""
    from ..backtest.panel import Panel

    if isinstance(bars, Panel):
        closes = bars.close.astype(float)
        opens = bars.open.astype(float)
        return np.asarray(bars.timestamps), list(bars.symbols), closes, opens
    if isinstance(bars, pd.DataFrame):
        frame = bars.copy()
        if "symbol" in frame.columns:
            if "timestamp" not in frame.columns:
                raise ValueError("long-format bars require a timestamp column")
            frame["timestamp"] = pd.to_datetime(frame["timestamp"])
            wide_close = frame.pivot(index="timestamp", columns="symbol", values="close")
            wide_open = frame.pivot(index="timestamp", columns="symbol", values="open") if "open" in frame.columns else wide_close
            timestamps = wide_close.index.to_numpy()
            return timestamps, list(wide_close.columns), wide_close.astype(float), wide_open.astype(float)
        # Wide OHLCV columns with one symbol, or a MultiIndex (symbol, field).
        if isinstance(frame.columns, pd.MultiIndex):
            close = frame.xs("close", axis=1, level=1) if "close" in frame.columns.get_level_values(1) else frame
            open_ = frame.xs("open", axis=1, level=1) if "open" in frame.columns.get_level_values(1) else close
            symbols = [str(c) for c in close.columns]
            return frame.index.to_numpy(), symbols, close.astype(float), open_.astype(float)
        if "close" in frame.columns:
            # Single-symbol wide frame.
            symbol = str(frame.get("symbol", pd.Series(["asset"])).iloc[0]) if "symbol" in frame.columns else "asset"
            close = frame["close"].astype(float).to_frame(symbol)
            open_ = frame["open"].astype(float).to_frame(symbol) if "open" in frame.columns else close
            return frame.index.to_numpy(), [symbol], close, open_
        # A frame of closing prices.
        return frame.index.to_numpy(), [str(c) for c in frame.columns], frame.astype(float), frame.astype(float)
    raise TypeError(f"unsupported bars type {type(bars)!r}")


def _metric(equity: pd.Series) -> dict[str, float]:
    returns = equity.pct_change().fillna(0.0)
    peak = equity.cummax()
    drawdown = (equity / peak - 1.0).clip(upper=0.0)
    vol = float(returns.std(ddof=1) * math.sqrt(252)) if len(returns) > 1 else 0.0
    mean = float(returns.mean() * 252) if len(returns) > 1 else 0.0
    sharpe = float(mean / vol) if vol > 0 else 0.0
    mdd = float(-drawdown.min()) if len(drawdown) else 0.0
    return {
        "initial_equity": float(equity.iloc[0]) if len(equity) else 0.0,
        "final_equity": float(equity.iloc[-1]) if len(equity) else 0.0,
        "total_return": float(equity.iloc[-1] / equity.iloc[0] - 1.0) if len(equity) and equity.iloc[0] else 0.0,
        "annual_return": float((1.0 + float(equity.iloc[-1] / equity.iloc[0])) ** (252.0 / max(1, len(equity) - 1)) - 1.0) if len(equity) > 1 and equity.iloc[0] else 0.0,
        "annual_volatility": vol,
        "sharpe": sharpe,
        "max_drawdown": mdd,
    }


class PaperEngine:
    """Run a strategy over bars using a paper broker.

    Parameters
    ----------
    broker:
        Optional preconfigured broker. If omitted one is created with
        ``initial_cash``/``fee_bps``/``slippage_bps``.
    strategy:
        Callable. The engine tries ``strategy(bar, context)`` and then
        ``strategy(context)``; either may return an ``Order``, an iterable of
        orders, or ``None``.
    price_field:
        ``"close"`` (default) or ``"open"`` for the execution reference price.
    """

    def __init__(
        self,
        broker: PaperBroker | None = None,
        *,
        strategy: Callable[..., Any] | None = None,
        initial_cash: float = 100_000.0,
        fee_bps: float = 5.0,
        slippage_bps: float = 2.0,
        prices: Any = None,
        ledger: PaperLedger | None = None,
        ledger_path: str | None = None,
        allow_short: bool = False,
        price_field: str = "close",
    ) -> None:
        self.strategy = strategy
        self.price_field = price_field
        if broker is None:
            self.broker = PaperBroker(
                initial_cash,
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
                prices=prices,
                ledger=ledger,
                ledger_path=ledger_path,
                allow_short=allow_short,
            )
        else:
            self.broker = broker
        self._last_equity: list[float] = []

    def run(
        self,
        bars: Any,
        orders: Any = None,
        *,
        strategy: Callable[..., Any] | None = None,
        start: int = 0,
        end: int | None = None,
        price_field: str | None = None,
    ) -> PaperRunResult:
        strategy = strategy or self.strategy
        field = price_field or self.price_field
        timestamps, symbols, closes, opens = _panel_inputs(bars)
        if end is None:
            end = len(timestamps)
        if start < 0 or end > len(timestamps) or start > end:
            raise ValueError("invalid start/end range")
        field_frame = closes if field == "close" else opens
        fills: list[Fill] = []
        rejections: list[Rejection] = []
        submitted: list[Order] = []
        equity_values: list[float] = []
        timestamps_out: list[Any] = []
        for index in range(start, end):
            timestamp = timestamps[index]
            prices = {str(symbol): float(field_frame.iloc[index][symbol]) for symbol in symbols}
            if field_frame.iloc[index].isna().any():
                # Skip bars with an unobserved price for any selected symbol.
                equity_values.append(self.broker.get_equity(prices))
                timestamps_out.append(timestamp)
                continue
            context = PaperContext(self.broker, index, timestamp, prices)
            generated: list[Any] = []
            if orders is not None:
                if callable(orders):
                    try:
                        generated.extend(orders(index, prices, context) or [])
                    except TypeError:
                        generated.extend(orders(index, context) or [])
                else:
                    generated.extend(orders)
            if strategy is not None:
                try:
                    result = strategy(prices, context)
                except TypeError:
                    try:
                        result = strategy(context)
                    except TypeError:
                        result = strategy(timestamp, context)
                if result is not None:
                    generated.append(result)
            for item in generated:
                if item is None:
                    continue
                if isinstance(item, (list, tuple, set)):
                    candidates = list(item)
                else:
                    candidates = [item]
                for candidate in candidates:
                    if candidate is None:
                        continue
                    if isinstance(candidate, Order):
                        order = candidate
                    else:
                        try:
                            order = order_from_any(candidate)
                        except PaperOrderError as exc:
                            rejections.append(_reject(candidate, str(exc)))
                            continue
                    try:
                        price = prices.get(str(order.symbol))
                        result = self.broker.submit_order(order, price=price, timestamp=timestamp)
                    except Exception as exc:  # defensive: a bad strategy order must not stop the run
                        result = _reject(order, str(exc))
                    if isinstance(result, Fill):
                        fills.append(result)
                        submitted.append(order)
                    elif isinstance(result, Rejection):
                        rejections.append(result)
            equity_values.append(self.broker.get_equity(prices))
            timestamps_out.append(timestamp)
        equity = pd.Series(equity_values, index=pd.Index(timestamps_out, name="timestamp"), dtype="float64", name="equity")
        returns = equity.pct_change().fillna(0.0)
        metrics = _metric(equity)
        positions = pd.DataFrame(
            [
                {
                    "symbol": symbol,
                    "quantity": position.quantity,
                    "average_cost": position.average_cost,
                    "realized_pnl": position.realized_pnl,
                    "market_value": position.market_value(prices.get(symbol, 0.0)),
                }
                for symbol, position in sorted(self.broker.get_positions().items())
            ],
            columns=["symbol", "quantity", "average_cost", "realized_pnl", "market_value"],
        )
        # The broker is idempotent, but the engine may be called with a
        # strategy that resubmits the same order ID.  The ledger is the source
        # of truth; keep the result lists aligned with unique fills/orders.
        unique_fills = []
        seen_fill_orders = set()
        for fill in fills:
            if fill.order_id not in seen_fill_orders:
                seen_fill_orders.add(fill.order_id)
                unique_fills.append(fill)
        unique_orders = []
        seen_order_ids = set()
        for order in submitted:
            if order.order_id not in seen_order_ids:
                seen_order_ids.add(order.order_id)
                unique_orders.append(order)
        unique_rejections = []
        rejection_by_id: dict[str, Rejection] = {}
        for rejection in rejections:
            existing = rejection_by_id.get(rejection.order_id)
            if existing is None:
                rejection_by_id[rejection.order_id] = rejection
                unique_rejections.append(rejection)
            elif rejection.persisted and not existing.persisted:
                # A transient conflict must not hide the durable original
                # terminal outcome for the same order ID.
                index = unique_rejections.index(existing)
                unique_rejections[index] = rejection
                rejection_by_id[rejection.order_id] = rejection

        return PaperRunResult(
            equity=equity,
            returns=returns,
            fills=unique_fills,
            rejections=unique_rejections,
            orders=unique_orders,
            positions=positions,
            timestamps=pd.Index(timestamps_out, name="timestamp"),
            initial_equity=metrics["initial_equity"],
            final_equity=metrics["final_equity"],
            total_return=metrics["total_return"],
            annual_return=metrics["annual_return"],
            annual_volatility=metrics["annual_volatility"],
            sharpe=metrics["sharpe"],
            max_drawdown=metrics["max_drawdown"],
        )

    def run_bars(self, bars: Any, **kwargs: Any) -> PaperRunResult:
        return self.run(bars, **kwargs)


def _reject(order: Any, reason: str) -> Rejection:
    if isinstance(order, Order):
        return Rejection(order.order_id, order.symbol, order.normalized_side, reason)
    # Non-Order candidates have no stable order ID. Use a unique synthetic ID
    # so multiple malformed candidates are preserved instead of collapsing
    # into one rejection during the engine's per-ID deduplication.
    return Rejection(
        f"invalid-{uuid.uuid4().hex[:12]}",
        str(getattr(order, "symbol", order)),
        str(getattr(order, "side", "unknown")),
        reason,
    )


def run_paper_backtest(
    bars: Any,
    strategy: Callable[..., Any],
    *,
    initial_cash: float = 100_000.0,
    fee_bps: float = 5.0,
    slippage_bps: float = 2.0,
    prices: Any = None,
    ledger: PaperLedger | None = None,
    ledger_path: str | None = None,
    allow_short: bool = False,
    price_field: str = "close",
    **engine_kwargs: Any,
) -> PaperRunResult:
    """Convenience wrapper that builds a broker and runs ``strategy``."""
    engine = PaperEngine(
        None,
        initial_cash=initial_cash,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
        prices=prices,
        ledger=ledger,
        ledger_path=ledger_path,
        allow_short=allow_short,
        strategy=strategy,
        price_field=price_field,
        **engine_kwargs,
    )
    return engine.run(bars)


__all__ = ["PaperContext", "PaperEngine", "PaperRunResult", "run_paper_backtest"]
