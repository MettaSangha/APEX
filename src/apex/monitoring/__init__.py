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
from apex.monitoring.manifest import (
    check_manifest,
    check_manifest_files,
    select_candidate,
    snapshot_from_candidate,
)

__all__ = [
    "DegradationPolicy",
    "DegradationReport",
    "Snapshot",
    "check_degradation",
    "check_manifest",
    "check_manifest_files",
    "select_candidate",
    "snapshot_from_candidate",
]
