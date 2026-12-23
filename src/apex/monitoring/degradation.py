"""Read-only strategy degradation detection.

Compares a current performance snapshot against a pre-declared validation
baseline and reports whether observable deterioration exceeds policy limits.

This module never promotes a strategy, mutates a registry, or places orders.
Detection is deliberately conservative: if no comparable metric is available
the result is ``insufficient_data``, not ``ok``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TypeGuard

DEFAULT_MAX_SHARPE_DROP = 0.30
DEFAULT_MAX_DSR_DROP = 0.20
DEFAULT_MAX_PBO_INCREASE = 0.20
DEFAULT_MAX_DRAWDOWN = 0.25
DEFAULT_MIN_OBSERVATIONS = 250


@dataclass(frozen=True)
class Snapshot:
    """Performance observations for one strategy window.

    ``max_drawdown`` is a positive magnitude (0.25 means a 25% peak-to-trough
    drawdown). ``None`` marks an unavailable metric.
    """

    sharpe: float | None = None
    dsr: float | None = None
    max_drawdown: float | None = None
    pbo: float | None = None
    n_observations: int | None = None


@dataclass(frozen=True)
class DegradationPolicy:
    """Pre-declared tolerances. All values are non-negative."""

    max_sharpe_drop: float = DEFAULT_MAX_SHARPE_DROP
    max_dsr_drop: float = DEFAULT_MAX_DSR_DROP
    max_pbo_increase: float = DEFAULT_MAX_PBO_INCREASE
    max_drawdown: float = DEFAULT_MAX_DRAWDOWN
    min_observations: int = DEFAULT_MIN_OBSERVATIONS

    def __post_init__(self) -> None:
        for name in (
            "max_sharpe_drop",
            "max_dsr_drop",
            "max_pbo_increase",
            "max_drawdown",
        ):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be a finite non-negative number")
        if self.min_observations < 1:
            raise ValueError("min_observations must be >= 1")


@dataclass(frozen=True)
class DegradationReport:
    """Outcome of a degradation check."""

    status: str  # "ok" | "degraded" | "insufficient_data"
    reasons: tuple[str, ...] = ()
    evaluated: tuple[str, ...] = ()

    @property
    def degraded(self) -> bool:
        return self.status == "degraded"


def _finite(value: float | None) -> TypeGuard[float]:
    return value is not None and math.isfinite(value)


def check_degradation(
    current: Snapshot,
    baseline: Snapshot,
    policy: DegradationPolicy | None = None,
) -> DegradationReport:
    """Compare ``current`` against ``baseline``.

    A metric is evaluated only when both snapshots provide a finite value.
    Sharpness uses a relative drop from the baseline; DSR and PBO use
    absolute tolerances; drawdown uses the absolute policy limit.
    """
    policy = policy or DegradationPolicy()

    if current.n_observations is not None and current.n_observations < policy.min_observations:
        return DegradationReport(
            "insufficient_data",
            (
                f"n_observations={current.n_observations} < "
                f"min_observations={policy.min_observations}",
            ),
            (),
        )

    reasons: list[str] = []
    evaluated: list[str] = []

    if _finite(current.sharpe) and _finite(baseline.sharpe) and baseline.sharpe > 0:
        evaluated.append("sharpe")
        threshold = baseline.sharpe * (1.0 - policy.max_sharpe_drop)
        if current.sharpe < threshold:
            reasons.append(
                f"sharpe {current.sharpe:.4f} below threshold {threshold:.4f} "
                f"(baseline {baseline.sharpe:.4f})"
            )

    if _finite(current.dsr) and _finite(baseline.dsr):
        evaluated.append("dsr")
        threshold = baseline.dsr - policy.max_dsr_drop
        if current.dsr < threshold:
            reasons.append(
                f"dsr {current.dsr:.4f} below threshold {threshold:.4f} "
                f"(baseline {baseline.dsr:.4f})"
            )

    if _finite(current.pbo) and _finite(baseline.pbo):
        evaluated.append("pbo")
        threshold = baseline.pbo + policy.max_pbo_increase
        if current.pbo > threshold:
            reasons.append(
                f"pbo {current.pbo:.4f} above threshold {threshold:.4f} "
                f"(baseline {baseline.pbo:.4f})"
            )

    if _finite(current.max_drawdown):
        evaluated.append("max_drawdown")
        if current.max_drawdown > policy.max_drawdown:
            reasons.append(
                f"max_drawdown {current.max_drawdown:.4f} exceeds limit "
                f"{policy.max_drawdown:.4f}"
            )

    if not evaluated:
        return DegradationReport(
            "insufficient_data", ("no comparable metrics available",), ()
        )
    if reasons:
        return DegradationReport("degraded", tuple(reasons), tuple(evaluated))
    return DegradationReport("ok", (), tuple(evaluated))


__all__ = [
    "DegradationPolicy",
    "DegradationReport",
    "Snapshot",
    "check_degradation",
]
