"""Transaction-cost and liquidity model for APEX backtests.

All costs are explicit, deterministic, and charged on the executable notional.
The model is intentionally conservative: the signal is computed at the close of
one bar and the order is filled at the next bar's open, after half-spread,
slippage, and a square-root participation impact term.

No cost model can know future liquidity.  The participation cap is therefore a
hard constraint: if the desired order cannot be filled within the cap, it is
partially filled and the strategy target is not silently over-sold into a
larger size.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .errors import BacktestError


@dataclass(frozen=True)
class CostModel:
    """Explicit cost parameters, in basis points where noted."""

    fee_bps: float = 2.0
    spread_bps: float = 2.0
    slippage_bps: float = 5.0
    impact_coef_bps: float = 10.0
    max_participation: float = 0.01

    def __post_init__(self) -> None:
        for name in (
            "fee_bps",
            "spread_bps",
            "slippage_bps",
            "impact_coef_bps",
        ):
            value = float(getattr(self, name))
            if not math.isfinite(value) or value < 0:
                raise BacktestError(f"cost.{name} must be finite and >= 0")
        if not math.isfinite(self.max_participation) or not (
            0.0 < self.max_participation <= 1.0
        ):
            raise BacktestError("cost.max_participation must be in (0, 1]")

    @property
    def fee_rate(self) -> float:
        return self.fee_bps / 10_000.0

    def impact_bps(self, trade_notional: float, bar_notional: float) -> float:
        """Square-root impact in bps for a trade against one bar's notional volume.

        ``trade_notional`` and ``bar_notional`` are both positive notional
        amounts.  The participation is capped at ``max_participation``; the
        impact is zero when the coefficient is zero.
        """
        if bar_notional <= 0:
            raise BacktestError("bar_notional must be positive to compute impact")
        participation = min(abs(trade_notional) / bar_notional, self.max_participation)
        if self.impact_coef_bps == 0:
            return 0.0
        return self.impact_coef_bps * math.sqrt(participation / self.max_participation)

    def price(
        self,
        open_price: float,
        side: int,
        *,
        impact_bps: float = 0.0,
    ) -> float:
        """Execution price for side=+1 (buy) or side=-1 (sell)."""
        if side not in (-1, 1):
            raise BacktestError("side must be -1 or +1")
        half_spread = self.spread_bps / 2.0
        total_bps = half_spread + self.slippage_bps + impact_bps
        return open_price * (1.0 + side * total_bps / 10_000.0)

    def execute(
        self,
        desired_quantity: float,
        open_price: float,
        bar_volume: float,
        side: int,
    ) -> "FillPlan":
        """Solve for the size and cost of one net order in one bar.

        The order is capped at ``max_participation`` of the bar's notional
        volume.  A bar with no volume cannot fill anything.  There is no cash
        argument: the engine sizes orders from target weights and equity, and
        cash is implicit in the weight vector.
        """
        if side not in (-1, 1):
            raise BacktestError("side must be -1 or +1")
        if desired_quantity <= 0 or open_price <= 0:
            return FillPlan(0.0, open_price, 0.0, 0.0, 0.0, False, "no_desired")
        if bar_volume <= 0:
            return FillPlan(0.0, open_price, 0.0, 0.0, 0.0, False, "zero_volume")

        bar_notional = bar_volume * open_price
        max_notional = self.max_participation * bar_notional
        quantity = min(abs(desired_quantity), max_notional / open_price)
        if quantity <= 0:
            return FillPlan(0.0, open_price, 0.0, 0.0, 0.0, False, "liquidity_cap")

        impact_bps = self.impact_bps(quantity * open_price, bar_notional)
        executed_price = self.price(open_price, side, impact_bps=impact_bps)
        fee = quantity * executed_price * self.fee_rate
        half_spread = self.spread_bps / 2.0
        total_bps = half_spread + self.slippage_bps + impact_bps
        cost = quantity * open_price * total_bps / 10_000.0 + fee
        cost_bps = cost / (quantity * open_price) * 10_000.0
        return FillPlan(quantity, executed_price, fee, cost, cost_bps, True, "ok")


@dataclass(frozen=True)
class FillPlan:
    """Outcome of an executable-order calculation for one bar.

    ``quantity`` is the size that can actually be filled.  When it is zero the
    order is not executable and the caller must leave the target pending.
    ``cost`` is charged on the executed notional and includes fee, half-spread,
    slippage, and impact.
    """

    quantity: float
    price: float
    fee: float
    cost: float
    cost_bps: float
    executable: bool
    reason: str


__all__ = ["CostModel", "FillPlan"]