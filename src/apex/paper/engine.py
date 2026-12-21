"""Event-driven paper-trading engine.

The engine walks a panel bar by bar, lets a strategy submit paper orders, and
records fills, cash, positions, and an equity curve. It has no network or
live-order code path; every order goes through :class:`PaperBroker`.

Execution contract (APEX-003, aligned with the backtest engine): a strategy
decides on bar ``t`` using information through bar ``t``'s close; its orders
fill at bar ``t + 1``'s open (adjusted by slippage/fees), never on the
decision bar. Orders decided on the final bar expire unfilled with an
explicit rejection. Strategies receive an immutable snapshot
(:class:`PaperContext`) -- never the broker -- and cannot supply execution
or reference prices.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any

import numpy as np
import pandas as pd

from .broker import PaperBroker, Rejection
from .ledger import PaperLedger
from .models import (
    Fill,
    Order,
    PaperOrderError,
    Position,
    _numeric_to_float,
    order_from_any,
)

# Sentinel distinguishing "flag omitted" from "flag explicitly set to its
# default" in PaperEngine: with a supplied broker, an explicitly restated
# default that conflicts with the broker's configuration must raise rather
# than be silently ignored, while an omitted flag leaves the broker
# governing (Gate 4 A2).
_UNSET: Any = object()


class PaperContext:
    """Immutable decision-time snapshot exposed to a strategy on each bar.

    APEX-003 information boundary: the context holds copies of cash,
    positions, equity, and current-bar decision prices, plus a queue
    callback for orders. It holds no broker/ledger reference, so a
    strategy cannot reach broker internals, mutate account state, or
    dictate fill prices through any supported interface. ``submit``
    queues an order for next-bar-open execution and returns the queued
    order; fills are observable from the next bar's snapshot and in the
    run result.
    """

    __slots__ = (
        "index",
        "timestamp",
        "bar",
        "_prices",
        "_cash",
        "_positions",
        "_equity",
        "_queue",
    )

    def __init__(
        self,
        *,
        index: int,
        timestamp: Any,
        prices: Mapping[str, float],
        cash: float,
        positions: Mapping[str, Position],
        equity: float,
        queue: Callable[[Order], None],
        bar: Mapping[str, Any] | None = None,
    ) -> None:
        object.__setattr__(self, "index", int(index))
        object.__setattr__(self, "timestamp", timestamp)
        object.__setattr__(self, "bar", MappingProxyType(dict(bar)) if bar else None)
        object.__setattr__(
            self, "_prices", MappingProxyType({str(k): float(v) for k, v in prices.items()})
        )
        object.__setattr__(self, "_cash", float(cash))
        object.__setattr__(
            self,
            "_positions",
            {str(k): replace(v) for k, v in positions.items()},
        )
        object.__setattr__(self, "_equity", float(equity))
        object.__setattr__(self, "_queue", queue)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("PaperContext is an immutable snapshot")

    @property
    def prices(self) -> Mapping[str, float]:
        """Current-bar decision prices (read-only)."""
        return self._prices

    @property
    def cash(self) -> float:
        return self._cash

    def position(self, symbol: str) -> Position:
        """A copy of the snapshot position (flat if none)."""
        found = self._positions.get(str(symbol))
        return replace(found) if found is not None else Position(str(symbol))

    def positions(self) -> dict[str, Position]:
        """Copies of snapshot positions; mutating them affects nothing."""
        return {symbol: replace(pos) for symbol, pos in self._positions.items()}

    def equity(self) -> float:
        """Snapshot equity marked at current-bar closes."""
        return self._equity

    def market_value(self, symbol: str) -> float:
        return self.position(symbol).market_value(self._prices.get(str(symbol), 0.0))

    def order(self, symbol: str, side: str, quantity: float, **kwargs: Any) -> Order:
        return Order(symbol=symbol, side=side, quantity=quantity, **kwargs)

    def buy(self, symbol: str, quantity: float, **kwargs: Any) -> Order:
        return self.order(symbol, "buy", quantity, **kwargs)

    def sell(self, symbol: str, quantity: float, **kwargs: Any) -> Order:
        return self.order(symbol, "sell", quantity, **kwargs)

    def submit(self, order: Any) -> Order | list[Order]:
        """Queue ``order`` for next-bar-open execution; return it queued."""
        if isinstance(order, (list, tuple)):
            return [self.submit(item) for item in order]  # type: ignore[return-value]
        parsed = order_from_any(order)
        self._queue(parsed)
        return parsed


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
        ``initial_cash``/``fee_bps``/``slippage_bps``/``prices``/
        ``ledger``/``ledger_path``/``allow_short``. If supplied, those
        broker-construction flags must be left omitted (or restated at
        defaults matching the broker): a non-default or
        broker-conflicting value raises instead of being silently
        ignored, and ``allow_short`` must be exactly a bool either way.
        ``strategy`` and ``price_field`` are engine settings and remain
        usable with a supplied broker.
    strategy:
        Callable. The engine tries ``strategy(bar, context)`` and then
        ``strategy(context)``; either may return an ``Order``, an iterable of
        orders, or ``None``.
    price_field:
        ``"close"`` (default) or ``"open"``: which current-bar field is
        exposed as decision prices. Execution is always at the *next*
        bar's open (APEX-003), regardless of this setting. For close-only
        inputs the next bar's close proxies its open.
    """

    def __init__(
        self,
        broker: PaperBroker | None = None,
        *,
        strategy: Callable[..., Any] | None = None,
        initial_cash: float = _UNSET,
        fee_bps: float = _UNSET,
        slippage_bps: float = _UNSET,
        prices: Any = _UNSET,
        ledger: PaperLedger | None = _UNSET,
        ledger_path: str | None = _UNSET,
        allow_short: bool = _UNSET,
        price_field: str = "close",
    ) -> None:
        self.strategy = strategy
        self.price_field = price_field
        # Strict opt-in (N1/A2): allow_short must be exactly a bool even
        # when a broker is supplied -- "false" must not construct.
        if allow_short is not _UNSET and type(allow_short) is not bool:
            raise PaperOrderError("allow_short must be a bool")
        if broker is None:
            self.broker = PaperBroker(
                100_000.0 if initial_cash is _UNSET else initial_cash,
                fee_bps=5.0 if fee_bps is _UNSET else fee_bps,
                slippage_bps=2.0 if slippage_bps is _UNSET else slippage_bps,
                prices=None if prices is _UNSET else prices,
                ledger=None if ledger is _UNSET else ledger,
                ledger_path=None if ledger_path is _UNSET else ledger_path,
                allow_short=False if allow_short is _UNSET else allow_short,
            )
        else:
            # A2: broker-construction flags are not silently ignored
            # alongside a supplied broker. An explicit non-default
            # value raises (configure the broker instead); an explicit
            # default that conflicts with the broker's own setting
            # also raises, since honouring either reading would
            # misstate the account. Omitted flags, explicit defaults
            # matching the broker, and explicit None for the
            # object-valued flags preserve legitimate usage.
            for name, value, default in (
                ("initial_cash", initial_cash, 100_000.0),
                ("fee_bps", fee_bps, 5.0),
                ("slippage_bps", slippage_bps, 2.0),
            ):
                if value is _UNSET:
                    continue
                # Same numeric policy as the broker: bool/string/NaN
                # raise rather than compare equal to a default.
                numeric = _numeric_to_float(value, name)
                if numeric != default:
                    raise PaperOrderError(
                        f"{name} cannot be set with a supplied broker; "
                        "configure the broker instead"
                    )
                broker_value = getattr(broker, name, None)
                if numeric != broker_value:
                    raise PaperOrderError(
                        f"{name}={numeric!r} conflicts with supplied "
                        f"broker {name}={broker_value!r}; omit it or "
                        "configure the broker instead"
                    )
            if allow_short is not _UNSET:
                if allow_short is not False:
                    raise PaperOrderError(
                        "allow_short cannot be set with a supplied "
                        "broker; configure the broker instead"
                    )
                if getattr(broker, "allow_short", None) is not False:
                    raise PaperOrderError(
                        "allow_short=False conflicts with supplied "
                        "broker allow_short="
                        f"{getattr(broker, 'allow_short', None)!r}; "
                        "omit it or configure the broker instead"
                    )
            for name, value in (
                ("prices", prices),
                ("ledger", ledger),
                ("ledger_path", ledger_path),
            ):
                if value is not _UNSET and value is not None:
                    raise PaperOrderError(
                        f"{name} cannot be set with a supplied broker; "
                        "configure the broker instead"
                    )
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
        if field not in {"close", "open"}:
            raise ValueError("price_field must be 'close' or 'open'")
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
        prices: dict[str, float] = {}
        # Orders decided on bar t-1, executed at bar t's open (APEX-003).
        pending: list[Order] = []

        def record(result: Fill | Rejection, order: Order) -> None:
            if isinstance(result, Fill):
                fills.append(result)
                submitted.append(order)
            elif isinstance(result, Rejection):
                rejections.append(result)

        for index in range(start, end):
            timestamp = timestamps[index]
            open_prices = {str(s_): float(opens.iloc[index][s_]) for s_ in symbols}
            close_prices = {str(s_): float(closes.iloc[index][s_]) for s_ in symbols}
            prices = {str(s_): float(field_frame.iloc[index][s_]) for s_ in symbols}
            if opens.iloc[index].isna().any() or closes.iloc[index].isna().any():
                # Unobserved bar: pending orders cannot execute on it and
                # no decision is taken. Expire pending explicitly.
                for order in pending:
                    rejections.append(
                        Rejection(
                            order.order_id, order.symbol, order.normalized_side,
                            "expired: execution bar unobserved", persisted=False,
                        )
                    )
                pending = []
                equity_values.append(self.broker.get_equity(close_prices))
                timestamps_out.append(timestamp)
                continue
            # 1) Execute yesterday's decisions at today's open. The
            # reference price is derived from bar data by the engine;
            # strategies never supply it.
            for order in pending:
                try:
                    reference = open_prices.get(str(order.symbol))
                    if reference is None:
                        raise PaperOrderError(f"unknown symbol {order.symbol!r}")
                    result = self.broker._execute_at_reference(
                        order, reference_price=reference, timestamp=timestamp
                    )
                except Exception as exc:  # defensive: a bad order must not stop the run
                    result = _reject(order, str(exc))
                record(result, order)
            pending = []
            # 2) Decision snapshot through this bar's close; queue orders
            # for the next bar's open.
            next_pending: list[Order] = []
            context = PaperContext(
                index=index,
                timestamp=timestamp,
                prices=prices,
                cash=self.broker.get_cash(),
                positions=self.broker.get_positions(),
                equity=self.broker.get_equity(close_prices),
                queue=next_pending.append,
            )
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
                candidates = list(item) if isinstance(item, (list, tuple, set)) else [item]
                for candidate in candidates:
                    if candidate is None:
                        continue
                    try:
                        order = (
                            candidate
                            if isinstance(candidate, Order)
                            else order_from_any(candidate)
                        )
                    except (PaperOrderError, TypeError, ValueError) as exc:
                        rejections.append(_reject(candidate, str(exc)))
                        continue
                    next_pending.append(order)
            pending = next_pending
            equity_values.append(self.broker.get_equity(close_prices))
            timestamps_out.append(timestamp)
        # Final-bar decisions have no next bar: expire explicitly, unless
        # the order ID is already terminal in the ledger (idempotent
        # resubmission), in which case surface the original outcome.
        for order in pending:
            existing_fills = self.broker.get_fills(order.order_id)
            if existing_fills:
                fills.append(existing_fills[0])
                submitted.append(order)
                continue
            existing = self.broker.get_order(order.order_id)
            if existing is not None and str(existing.get("status")) == "rejected":
                rejections.append(
                    Rejection(
                        order.order_id, order.symbol, order.normalized_side,
                        str(existing.get("rejection_reason") or "rejected"),
                        persisted=True,
                    )
                )
                continue
            rejections.append(
                Rejection(
                    order.order_id, order.symbol, order.normalized_side,
                    "expired: no next bar for execution", persisted=False,
                )
            )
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
