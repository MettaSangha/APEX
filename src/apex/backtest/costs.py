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

    def fill_quantity(
        self,
        desired_quantity: float,
        open_price: float,
        bar_volume: float,
        cash_available: float,
        *,
        side: int,
    ) -> tuple[float, float, float, float]:
        """Solve for the executable quantity and its cost components.

        Returns ``(quantity, executed_price, impact_bps, max_quantity)``.
        The returned quantity is never greater than ``desired_quantity`` and
        never consumes more cash than ``cash_available`` for a buy.  A sell is
        liquidity-capped only.  If the bar has no volume, the result is
        ``(0, open_price, 0, 0)`` so the caller can record a skipped order.
        """
        if desired_quantity <= 0 or open_price <= 0 or bar_volume <= 0:
            return 0.0, open_price, 0.0, 0.0

        bar_notional = max(float(bar_volume), 0.0) * open_price
        max_notional = self.max_participation * bar_notional
        quantity = min(abs(desired_quantity), max_notional / open_price)
        if quantity <= 0:
            return 0.0, open_price, 0.0, 0.0

        executed_price = open_price
        impact_bps = 0.0
        for _ in range(12):
            impact_bps = self.impact_bps(quantity * open_price, bar_notional)
            executed_price = self.price(open_price, side, impact_bps=impact_bps)
            liquidity_quantity = max_notional / executed_price
            if side > 0:
                affordability = max(0.0, cash_available) / (
                    executed_price * (1.0 + self.fee_rate)
                )
                liquidity_quantity = min(liquidity_quantity, affordability)
            new_quantity = min(abs(desired_quantity), liquidity_quantity)
            if new_quantity <= 0:
                return 0.0, open_price, 0.0, 0.0
            if math.isclose(new_quantity, quantity, rel_tol=1e-12, abs_tol=1e-15):
                quantity = new_quantity
                break
            quantity = new_quantity

        impact_bps = self.impact_bps(quantity * open_price, bar_notional)
        executed_price = self.price(open_price, side, impact_bps=impact_bps)
        return quantity, executed_price, impact_bps, max_notional / open_price


__all__ = ["CostModel"]