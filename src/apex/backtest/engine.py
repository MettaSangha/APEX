"""Event-driven, multi-asset backtest engine for APEX.

Execution timing
----------------
A signal is computed from a completed bar's close.  The resulting target is
executed at the *next* bar's open.  The engine also earns the close-to-open
gap with the previously held weights, so a signal is never filled at the price
that generated it.  All costs are charged on the executable notional and are
separately visible in the trade ledger.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from .costs import CostModel
from .errors import BacktestError, BacktestStrategyError
from .panel import Panel, PanelView
from .metrics import periods_per_year, risk_report
from .signals import Strategy

TRADE_COLUMNS = [
    "symbol",
    "side",
    "qty",
    "entry_time",
    "exit_time",
    "entry_price",
    "exit_price",
    "notional",
    "fee",
    "cost_bps",
    "pnl",
    "status",
]


@dataclass(frozen=True)
class RiskConfig:
    """Deterministic portfolio risk limits, independent of model output."""

    max_weight: float = 1.0
    max_leverage: float = 1.0
    allow_short: bool = False
    drawdown_stop: float = 0.0

    def __post_init__(self) -> None:
        if not (0 < self.max_weight <= 1.0):
            raise BacktestError("risk.max_weight must be in (0, 1]")
        if not (self.max_leverage >= self.max_weight):
            raise BacktestError("risk.max_leverage must be >= risk.max_weight")
        if self.drawdown_stop < 0 or self.drawdown_stop >= 1:
            raise BacktestError("risk.drawdown_stop must be in [0, 1)")


@dataclass
class _Position:
    symbol: str
    qty: float
    entry_time: int
    entry_price: float
    entry_cost: float


@dataclass
class BacktestResult:
    run_id: str
    strategy_name: str
    strategy_version: str
    panel: Panel
    initial_equity: float
    final_equity: float
    equity: pd.DataFrame
    trades: pd.DataFrame
    prices: pd.DataFrame
    returns: pd.DataFrame
    benchmark: pd.DataFrame
    metrics: dict[str, object]
    data_quality: dict[str, object]
    config: dict[str, object]
    validation: dict[str, str]
    notes: list[str] = field(default_factory=list)

    @property
    def total_return(self) -> float:
        return float(self.final_equity / self.initial_equity - 1.0)

    def summary(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "strategy_name": self.strategy_name,
            "strategy_version": self.strategy_version,
            "initial_equity": self.initial_equity,
            "final_equity": self.final_equity,
            "total_return": self.total_return,
            "sharpe": self.metrics.get("sharpe"),
            "max_drawdown": self.metrics.get("max_drawdown"),
            "trade_count": int(len(self.trades)),
            "validation": self.validation["status"],
        }

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return (
            f"BacktestResult(run_id={self.run_id!r}, strategy={self.strategy_name!r}, "
            f"final_equity={self.final_equity:.2f}, total_return={self.total_return:.4%})"
        )


def _empty_trades() -> pd.DataFrame:
    return pd.DataFrame(columns=TRADE_COLUMNS)


def _as_weights(
    target: float | Mapping[str, float],
    symbols: Sequence[str],
    allow_short: bool,
) -> np.ndarray:
    symbol_list = list(symbols)
    if isinstance(target, Mapping):
        unknown = sorted(set(target) - set(symbol_list))
        if unknown:
            raise BacktestStrategyError(f"strategy returned unknown symbols: {unknown}")
        values = []
        for symbol in symbol_list:
            raw = float(target.get(symbol, 0.0))
            if not math.isfinite(raw):
                raise BacktestStrategyError(f"non-finite target weight for {symbol}")
            if not allow_short:
                raw = max(0.0, raw)
            values.append(raw)
        weights = np.asarray(values, dtype=float)
    else:
        if isinstance(target, np.ndarray):
            weights = np.asarray(target, dtype=float)
            if weights.ndim != 1 or weights.size != len(symbol_list):
                raise BacktestStrategyError("target weight array has the wrong shape")
            return weights
        if len(symbol_list) != 1:
            raise BacktestStrategyError(
                "a scalar strategy target is only valid for a one-symbol panel"
            )
        raw = float(target)
        if not math.isfinite(raw):
            raise BacktestStrategyError("non-finite target weight")
        if not allow_short:
            raw = max(0.0, raw)
        weights = np.asarray([raw], dtype=float)
    if weights.size != len(symbol_list):
        raise BacktestStrategyError("target weight vector has the wrong length")
    return weights


def _normalize_weights(
    weights: np.ndarray,
    risk: RiskConfig,
) -> np.ndarray:
    if not np.isfinite(weights).all():
        raise BacktestStrategyError("target weights contain non-finite values")
    if not risk.allow_short:
        weights = np.maximum(weights, 0.0)
    if not risk.allow_short:
        weights = np.minimum(weights, 1.0)
    gross = float(np.abs(weights).sum())
    if gross > risk.max_leverage:
        weights = weights * (risk.max_leverage / gross)
    if risk.max_weight < 1.0:
        # Cap each leg in absolute terms so short legs respect max_weight too.
        weights = np.sign(weights) * np.minimum(np.abs(weights), risk.max_weight)
    # Re-check after per-asset caps; caps cannot increase leverage.
    gross = float(np.abs(weights).sum())
    if gross > risk.max_leverage:
        weights = weights * (risk.max_leverage / gross)
    return weights


def _cost_components(
    cost_model: CostModel,
    *,
    price: float,
    quantity: float,
    side: int,
    bar_volume: float,
    equity: float,
) -> tuple[float, float, float, float]:
    """Return (execution price, fee, cost, cost_bps) for one net order.

    Liquidity is measured against the bar's volume, not account equity: the
    old equity-based participation scaled impact with account size and let any
    order "fit".  ``equity`` is accepted for call-site compatibility and does
    not affect the fill.
    """
    del equity  # liquidity is volume-based; account size must not gate a fill
    plan = cost_model.execute(quantity, price, bar_volume, side)
    if not plan.executable:
        return price, 0.0, 0.0, 0.0
    return plan.price, plan.fee, plan.cost, plan.cost_bps


class _ExecutionBook:
    def __init__(
        self,
        *,
        cost_model: CostModel,
        risk: RiskConfig,
    ) -> None:
        self.cost_model = cost_model
        self.risk = risk
        self.positions: dict[str, _Position] = {}
        self.trades: list[dict[str, object]] = []

    def _record(
        self,
        *,
        symbol: str,
        qty: float,
        side: int,
        timestamp: int,
        price: float,
        execution_price: float,
        fee: float,
        total_cost: float,
        entry_time: int | None = None,
        entry_price: float | None = None,
        exit_time: int | None = None,
        exit_price: float | None = None,
        pnl: float = 0.0,
        status: str = "open",
    ) -> None:
        base_notional = abs(qty) * price
        self.trades.append(
            {
                "symbol": symbol,
                "side": "buy" if side > 0 else "sell",
                "qty": float(qty),
                "entry_time": int(entry_time if entry_time is not None else timestamp),
                "exit_time": int(exit_time if exit_time is not None else -1),
                "entry_price": float(entry_price if entry_price is not None else price),
                "exit_price": float(exit_price if exit_price is not None else price),
                "notional": float(base_notional),
                "fee": float(fee),
                "cost_bps": float(total_cost / base_notional * 10_000.0) if base_notional > 0 else 0.0,
                "pnl": float(pnl),
                "status": status,
            }
        )

    def _apply(
        self,
        symbol: str,
        delta: float,
        price: float,
        bar_volume: float,
        timestamp: int,
        equity: float,
    ) -> tuple[float, bool]:
        """Apply one net order of ``delta`` units, or defer if not fillable.

        Returns (cost, executed).  A non-executable or size-capped order changes
        nothing: the caller keeps the target pending.  A flip is one net order
        charged once, with the new position carrying the target's sign.
        """
        if abs(delta) < 1e-15:
            return 0.0, True
        side = 1 if delta > 0 else -1
        plan = self.cost_model.execute(abs(delta), price, bar_volume, side)
        if not plan.executable:
            return 0.0, False
        # Atomic: if the bar cannot absorb the full target change, defer the
        # whole order rather than opening a partial position.
        if plan.quantity < abs(delta) - 1e-15:
            return 0.0, False
        signed_qty = plan.quantity if delta > 0 else -plan.quantity

        position = self.positions.get(symbol)
        if position is None:
            self.positions[symbol] = _Position(
                symbol=symbol,
                qty=float(signed_qty),
                entry_time=int(timestamp),
                entry_price=float(plan.price),
                entry_cost=float(plan.cost),
            )
            self._record(
                symbol=symbol,
                qty=plan.quantity,
                side=side,
                timestamp=timestamp,
                price=price,
                execution_price=plan.price,
                fee=plan.fee,
                total_cost=plan.cost,
                entry_time=timestamp,
                entry_price=plan.price,
                status="open",
            )
            return plan.cost, True

        new_qty = position.qty + signed_qty
        if position.qty * new_qty < 0:
            # Flip: one net order, charged once.  The closed leg's pnl excludes
            # the order cost because it is booked on the new position.
            pnl = (plan.price - position.entry_price) * position.qty - position.entry_cost
            self._record(
                symbol=symbol,
                qty=-position.qty,
                side=-side,
                timestamp=timestamp,
                price=price,
                execution_price=plan.price,
                fee=0.0,
                total_cost=0.0,
                entry_time=position.entry_time,
                entry_price=position.entry_price,
                exit_time=timestamp,
                exit_price=plan.price,
                pnl=float(pnl),
                status="closed",
            )
            self.positions[symbol] = _Position(
                symbol=symbol,
                qty=float(signed_qty),
                entry_time=int(timestamp),
                entry_price=float(plan.price),
                entry_cost=float(plan.cost),
            )
            self._record(
                symbol=symbol,
                qty=plan.quantity,
                side=side,
                timestamp=timestamp,
                price=price,
                execution_price=plan.price,
                fee=plan.fee,
                total_cost=plan.cost,
                entry_time=timestamp,
                entry_price=plan.price,
                status="open",
            )
            return plan.cost, True

        if abs(new_qty) < 1e-14:
            pnl = (
                (plan.price - position.entry_price) * position.qty
                - position.entry_cost
                - plan.cost
            )
            self._record(
                symbol=symbol,
                qty=-position.qty,
                side=-side,
                timestamp=timestamp,
                price=price,
                execution_price=plan.price,
                fee=plan.fee,
                total_cost=plan.cost,
                entry_time=position.entry_time,
                entry_price=position.entry_price,
                exit_time=timestamp,
                exit_price=plan.price,
                pnl=float(pnl),
                status="closed",
            )
            del self.positions[symbol]
            return plan.cost, True

        position.qty = float(new_qty)
        position.entry_cost += float(plan.cost)
        self._record(
            symbol=symbol,
            qty=plan.quantity,
            side=side,
            timestamp=timestamp,
            price=price,
            execution_price=plan.price,
            fee=plan.fee,
            total_cost=plan.cost,
            entry_time=position.entry_time,
            entry_price=position.entry_price,
            status="open",
        )
        return plan.cost, True

    def _close(
        self,
        symbol: str,
        price: float,
        bar_volume: float,
        timestamp: int,
        equity: float,
    ) -> tuple[float, bool]:
        position = self.positions.get(symbol)
        if position is None:
            return 0.0, True
        return self._apply(symbol, -position.qty, price, bar_volume, timestamp, equity)

    def weights(self, prices: pd.Series, equity: float) -> np.ndarray:
        """Actual post-trade weights, never the intended target."""
        return np.asarray(
            [
                0.0
                if symbol not in self.positions
                else self.positions[symbol].qty * float(prices[symbol]) / equity
                for symbol in prices.index
            ],
            dtype=float,
        )

    def rebalance_symbols(
        self,
        *,
        symbols: Sequence[str],
        target_weights: np.ndarray,
        prices: pd.Series,
        volumes: pd.Series,
        timestamp: int,
        equity: float,
    ) -> tuple[float, np.ndarray]:
        target = np.asarray(target_weights, dtype=float)
        if target.size != len(symbols):
            raise BacktestError("target weight vector does not match the symbol list")
        total_cost = 0.0
        for symbol, target_weight in zip(symbols, target, strict=True):
            price = float(prices[symbol])
            volume = float(volumes[symbol])
            raw_target = float(target_weight)
            if abs(raw_target) < 1e-14:
                if symbol in self.positions:
                    cost, _ = self._close(symbol, price, volume, timestamp, equity)
                    total_cost += cost
                continue
            target_qty = raw_target * equity / price
            position = self.positions.get(symbol)
            delta = target_qty if position is None else target_qty - position.qty
            # A deferred order changes nothing; the target stays pending and is
            # retried next bar with that bar's liquidity.
            cost, _ = self._apply(symbol, delta, price, volume, timestamp, equity)
            total_cost += cost
        return total_cost, self.weights(prices, equity)

    def close_all(
        self,
        prices: pd.Series,
        volumes: pd.Series,
        timestamp: int,
        equity: float,
    ) -> tuple[float, float]:
        """Liquidate at the last bar; return (cost, residual_exposure)."""
        total_cost = 0.0
        residual = 0.0
        for symbol in list(self.positions):
            price = float(prices[symbol])
            volume = float(volumes[symbol])
            cost, executed = self._close(symbol, price, volume, timestamp, equity)
            total_cost += cost
            if not executed:
                position = self.positions.get(symbol)
                if position is not None:
                    residual += abs(position.qty) * price / equity
        return total_cost, residual


def _extract_target(
    strategy: Strategy,
    history: PanelView,
    symbols: Sequence[str],
    allow_short: bool,
    risk: RiskConfig,
) -> np.ndarray:
    target = strategy(history)
    weights = _as_weights(target, symbols, allow_short)
    return _normalize_weights(weights, risk)


def _empty_result(
    *,
    run_id: str,
    strategy_name: str,
    strategy_version: str,
    panel: Panel,
    initial_equity: float,
    config: dict[str, object],
) -> BacktestResult:
    empty = _empty_trades()
    empty_equity = pd.DataFrame(
        {"equity": [float(initial_equity)]},
        index=pd.Index([int(panel.timestamps[0])], name="timestamp"),
    )
    prices = panel.close.iloc[:1].copy()
    benchmark = empty_equity.copy()
    metrics = risk_report(
        equity=empty_equity["equity"],
        trades=empty,
        periods_per_year=periods_per_year(panel.timestamps),
        initial_equity=initial_equity,
        exposure=np.zeros(1),
        benchmark_equity=benchmark["equity"],
    )
    return BacktestResult(
        run_id=run_id,
        strategy_name=strategy_name,
        strategy_version=strategy_version,
        panel=panel,
        initial_equity=float(initial_equity),
        final_equity=float(initial_equity),
        equity=empty_equity,
        trades=empty,
        prices=prices,
        returns=pd.DataFrame(index=prices.index, columns=panel.symbols, dtype=float),
        benchmark=benchmark,
        metrics=metrics,
        data_quality=panel.quality().as_dict(),
        config=config,
        validation={
            "status": "NOT_RUN",
            "reason": "Run a purged walk-forward and statistical validation layer before drawing conclusions.",
        },
        notes=["No bars were in the requested run range."],
    )


def run_backtest(
    panel: Panel,
    strategy: Strategy,
    *,
    cost_model: CostModel | None = None,
    initial_equity: float = 10_000.0,
    risk_config: RiskConfig | None = None,
    start: int = 0,
    end: int | None = None,
    min_bars: int = 0,
    rebalance_tolerance: float = 0.01,
    run_id: str | None = None,
    strategy_name: str | None = None,
    strategy_version: str = "1.0.0",
) -> BacktestResult:
    """Run a timestamp-safe event-driven backtest.

    ``start`` and ``end`` are inclusive/exclusive integer bar indices into the
    panel.  Signals at bar ``i`` are filled at the open of bar ``i + 1``.  Use
    ``min_bars`` when the strategy needs warmup history; the strategy is not
    called until that many bars are available.
    """
    if not isinstance(panel, Panel):
        raise BacktestError("panel must be an apex.backtest.panel.Panel")
    if end is None:
        end = len(panel)
    if not isinstance(start, int) or not isinstance(end, int):
        raise BacktestError("start and end must be integer bar indices")
    if start < 0 or end > len(panel) or start >= end:
        raise BacktestError(
            f"invalid run range: start={start}, end={end}, panel_length={len(panel)}"
        )
    if initial_equity <= 0 or not math.isfinite(initial_equity):
        raise BacktestError("initial_equity must be positive and finite")
    if min_bars < 0:
        raise BacktestError("min_bars must be >= 0")
    if rebalance_tolerance < 0:
        raise BacktestError("rebalance_tolerance must be >= 0")
    if not callable(strategy):
        raise BacktestError("strategy must be callable")
    effective_start = max(0, start, min_bars)
    if effective_start >= end:
        return _empty_result(
            run_id=run_id or uuid.uuid4().hex[:12],
            strategy_name=strategy_name or getattr(strategy, "__name__", "callable"),
            strategy_version=strategy_version,
            panel=panel,
            initial_equity=initial_equity,
            config={
                "cost_model": cost_model,
                "risk_config": risk_config,
                "initial_equity": initial_equity,
                "start": start,
                "end": end,
                "min_bars": min_bars,
                "strategy_name": strategy_name,
                "strategy_version": strategy_version,
                "panel_fingerprint": panel.provenance.get("fingerprint"),
            },
        )

    cost_model = cost_model or CostModel()
    risk = risk_config or RiskConfig()
    run_id = run_id or uuid.uuid4().hex[:12]
    strategy_name = strategy_name or getattr(strategy, "__name__", "callable")
    symbols = list(panel.symbols)
    book = _ExecutionBook(cost_model=cost_model, risk=risk)
    timestamps = panel.timestamps[start:end]
    equity_values: list[float] = []
    exposures: list[float] = []
    current = np.zeros(len(symbols), dtype=float)
    pending = np.zeros(len(symbols), dtype=float)
    deferred_bars = 0
    deferred_units = 0.0
    equity = float(initial_equity)
    peak = equity
    blocked = False
    previous_close: float | None = None
    exposure_history: list[float] = []

    for local_index in range(effective_start, end):
        view = panel.view(local_index)
        symbol_prices = view.close.iloc[local_index].astype(float)
        open_prices = view.open.iloc[local_index].astype(float)
        if local_index > effective_start:
            gap_returns = open_prices.astype(float) / previous_close.astype(float) - 1.0
            equity *= 1.0 + float(np.dot(current, gap_returns.to_numpy(dtype=float)))
            if risk.drawdown_stop > 0 and not blocked:
                peak = max(peak, equity)
                if equity <= peak * (1.0 - risk.drawdown_stop):
                    blocked = True
            pending_target = pending if not blocked else np.zeros(len(symbols), dtype=float)
            needs_trade = blocked or bool(
                np.any(np.abs(pending_target - current) > rebalance_tolerance)
            )
            if needs_trade:
                execution_cost, current = book.rebalance_symbols(
                    symbols=symbols,
                    target_weights=pending_target,
                    prices=open_prices,
                    volumes=view.volume.iloc[local_index].astype(float),
                    timestamp=int(view.timestamps[local_index]),
                    equity=equity,
                )
                equity -= execution_cost
                if not np.allclose(current, pending_target, atol=1e-12, rtol=0.0):
                    deferred_bars += 1
                    residual = pending_target - current
                    deferred_units += float(np.abs(residual).sum())
            close_returns = symbol_prices.astype(float) / open_prices.astype(float) - 1.0
            equity *= 1.0 + float(np.dot(current, close_returns.to_numpy(dtype=float)))
        else:
            # First selected bar: no position and no gap. Targets are still
            # refreshed below after the close so the first fill is one bar late.
            pass
        if local_index < end - 1 and not blocked:
            pending = _extract_target(strategy, view, symbols, risk.allow_short, risk)
        else:
            pending = np.zeros(len(symbols), dtype=float)
        exposure_history.append(float(np.abs(current).sum()))
        equity_values.append(float(equity))
        peak = max(peak, equity)
        previous_close = symbol_prices
        if local_index == end - 1:
            pending = np.zeros(len(symbols), dtype=float)

    # Liquidate the final portfolio at the last close so the ledger and equity
    # curve end flat, with costs included in the final value.
    final_prices = panel.close.iloc[end - 1].astype(float)
    final_volumes = panel.volume.iloc[end - 1].astype(float)
    liquidation_cost, residual_exposure = book.close_all(
        final_prices,
        final_volumes,
        int(panel.timestamps[end - 1]),
        equity,
    )
    equity -= liquidation_cost
    if equity_values:
        equity_values[-1] = float(equity)

    equity_series = pd.Series(
        np.asarray(equity_values, dtype=float),
        index=pd.Index(panel.timestamps[effective_start:end], name="timestamp"),
        name="equity",
    )
    trades_df = pd.DataFrame(book.trades, columns=TRADE_COLUMNS)
    if trades_df.empty:
        trades_df = _empty_trades()
    prices_df = panel.close.iloc[effective_start:end].copy()
    returns_df = prices_df.pct_change(fill_method=None)
    # Equal-weight buy-and-hold benchmark: fixed start weights, no rebalancing.
    start_prices = prices_df.iloc[0].astype(float)
    benchmark_values = (
        initial_equity
        * (prices_df / start_prices).mean(axis=1)
    )
    benchmark_series = pd.Series(
        np.asarray(benchmark_values, dtype=float),
        index=prices_df.index,
        name="benchmark",
    )
    exposure_array = np.asarray(exposure_history, dtype=float)
    if len(exposure_array) != len(equity_series):
        exposure_array = np.resize(exposure_array, len(equity_series))
    metrics = risk_report(
        equity=equity_series,
        trades=trades_df,
        periods_per_year=periods_per_year(panel.timestamps),
        initial_equity=initial_equity,
        exposure=exposure_array,
        benchmark_equity=benchmark_series,
    )
    config = {
        "cost_model": {
            "fee_bps": cost_model.fee_bps,
            "spread_bps": cost_model.spread_bps,
            "slippage_bps": cost_model.slippage_bps,
            "impact_coef_bps": cost_model.impact_coef_bps,
            "max_participation": cost_model.max_participation,
        },
        "risk_config": {
            "max_weight": risk.max_weight,
            "max_leverage": risk.max_leverage,
            "allow_short": risk.allow_short,
            "drawdown_stop": risk.drawdown_stop,
        },
        "initial_equity": float(initial_equity),
        "start": int(start),
        "end": int(end),
        "min_bars": int(min_bars),
        "effective_start": int(effective_start),
        "rebalance_tolerance": float(rebalance_tolerance),
        "strategy_name": strategy_name,
        "strategy_version": strategy_version,
        "run_id": run_id,
        "panel_fingerprint": panel.provenance.get("fingerprint"),
        "panel_symbols": symbols,
        "panel_timeframe": panel.timeframe,
        "execution_model": "volume_capped_atomic_net_orders",
        "deferred_bars": int(deferred_bars),
        "deferred_weight_units": float(deferred_units),
        "residual_exposure": float(residual_exposure),
    }
    notes: list[str] = []
    if bool(str(panel.source).startswith("synthetic")) or "synthetic" in str(panel.source):
        notes.append(
            "This panel is explicitly synthetic. Results are pipeline evidence, "
            "not market evidence."
        )
    if deferred_bars:
        notes.append(
            f"{deferred_bars} bar(s) had target changes deferred for liquidity or "
            "zero volume and retried on a later bar; "
            f"residual weight units deferred={deferred_units:.6f}."
        )
    if residual_exposure > 0:
        notes.append(
            f"Final liquidation left residual exposure {residual_exposure:.6f} "
            "of equity because the last bar could not absorb the exit within "
            "the participation cap; the position remains marked, not closed."
        )
    if trades_df.empty:
        notes.append("No trades were generated; the result is not evidence of alpha.")
    return BacktestResult(
        run_id=run_id,
        strategy_name=strategy_name,
        strategy_version=strategy_version,
        panel=panel,
        initial_equity=float(initial_equity),
        final_equity=float(equity),
        equity=equity_series,
        trades=trades_df,
        prices=prices_df,
        returns=returns_df,
        benchmark=benchmark_series.to_frame("benchmark"),
        metrics=metrics,
        data_quality=panel.quality(
            start=effective_start,
            end=end - 1,
            expected_symbols=list(symbols),
        ).as_dict(),
        config=config,
        validation={
            "status": "NOT_RUN",
            "reason": "Run a purged walk-forward and statistical validation layer before drawing conclusions.",
        },
        notes=notes,
    )


def synthetic_panel(
    *,
    bars: int = 500,
    symbols: Sequence[str] | None = None,
    timeframe: str = "1h",
    start: str | None = None,
    seed: int = 7,
) -> Panel:
    """Build a deterministic synthetic multi-asset panel.

    Synthetic data is for tests, smoke runs, and interface validation only.
    It must never be presented as market evidence.
    """
    from .panel import build_panel, synthetic_bars

    symbol_list = list(symbols) if symbols is not None else ["BTC/USD", "ETH/USD", "SOL/USD"]
    if not symbol_list:
        raise BacktestError("at least one symbol is required")
    frames = []
    for index, symbol in enumerate(symbol_list):
        drift = 0.0001 + 0.00002 * index
        volatility = 0.012 / math.sqrt(1.0 + 0.15 * index)
        frames.append(
            synthetic_bars(
                bars=bars,
                symbol=symbol,
                timeframe=timeframe,
                start=start or "2024-01-01T00:00:00Z",
                seed=seed + index,
                drift=drift,
                volatility=volatility,
            )
        )
    combined = pd.concat(frames, ignore_index=True)
    return build_panel(combined)


__all__ = [
    "BacktestResult",
    "CostModel",
    "RiskConfig",
    "run_backtest",
    "synthetic_panel",
]