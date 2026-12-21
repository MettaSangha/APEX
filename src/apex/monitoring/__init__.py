"""Read-only health and monitoring checks.

Exposes strategy degradation detection. Detection never promotes, mutates a
registry, or places orders.
"""

from apex.monitoring.degradation import (
    DegradationPolicy,
    DegradationReport,
    Snapshot,
    check_degradation,
)

__all__ = [
    "DegradationPolicy",
    "DegradationReport",
    "Snapshot",
    "check_degradation",
]
