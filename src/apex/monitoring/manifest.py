"""Manifest-level degradation checks (read-only).

Extracts the top-ranked eligible candidate from a cycle manifest and compares
it against a baseline snapshot. Never changes manifest status, promotion, or
order behaviour.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping

from apex.monitoring.degradation import (
    DegradationPolicy,
    DegradationReport,
    Snapshot,
    check_degradation,
)


def _float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def snapshot_from_candidate(candidate: Mapping[str, Any]) -> Snapshot:
    """Build a ``Snapshot`` from a cycle-candidate mapping."""
    summary = candidate.get("summary") or {}
    dsr = candidate.get("dsr") or {}
    pbo = candidate.get("pbo") or {}
    drawdown = _float(summary.get("max_drawdown"))
    return Snapshot(
        sharpe=_float(summary.get("sharpe")),
        dsr=_float(dsr.get("dsr")),
        # Manifests store drawdown as a negative magnitude; the detector uses
        # a positive magnitude.
        max_drawdown=abs(drawdown) if drawdown is not None else None,
        pbo=_float(pbo.get("pbo")),
        n_observations=None,
    )


def select_candidate(manifest: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Return the lowest-rank eligible candidate, or None."""
    candidates = manifest.get("candidates") or []
    eligible = [c for c in candidates if c.get("lifecycle") != "REJECTED"]
    if not eligible:
        return None
    return min(eligible, key=lambda c: (c.get("rank") is None, c.get("rank") or 0))


def check_manifest(
    manifest: Mapping[str, Any],
    baseline: Snapshot,
    policy: DegradationPolicy | None = None,
) -> DegradationReport:
    """Check the top-ranked eligible candidate against ``baseline``."""
    candidate = select_candidate(manifest)
    if candidate is None:
        return DegradationReport(
            "insufficient_data", ("no eligible candidates in manifest",), ()
        )
    if not any(
        value is not None and math.isfinite(value)
        for value in (baseline.sharpe, baseline.dsr, baseline.pbo)
    ):
        return DegradationReport(
            "insufficient_data", ("baseline has no comparable metrics",), ()
        )
    return check_degradation(snapshot_from_candidate(candidate), baseline, policy)


def _snapshot_from_mapping(data: Mapping[str, Any]) -> Snapshot:
    fields = set(Snapshot.__dataclass_fields__)
    return Snapshot(**{k: v for k, v in data.items() if k in fields})


def check_manifest_files(
    manifest_path: str | Path,
    baseline_path: str | Path,
    policy: DegradationPolicy | None = None,
) -> DegradationReport:
    """Load a manifest and a baseline snapshot JSON and check the candidate."""
    manifest = json.loads(Path(manifest_path).read_text())
    baseline = _snapshot_from_mapping(json.loads(Path(baseline_path).read_text()))
    return check_manifest(manifest, baseline, policy)


def load_snapshot(path: str | Path) -> Snapshot:
    """Load a baseline snapshot from JSON."""
    return _snapshot_from_mapping(json.loads(Path(path).read_text()))


def apply_monitoring(
    manifest: dict[str, Any],
    config: Mapping[str, Any] | None,
    policy: DegradationPolicy | None = None,
) -> None:
    """Attach a read-only monitoring section when a baseline is configured.

    Never changes manifest status, promotion, or candidate lifecycle. A
    missing or unreadable baseline yields ``insufficient_data`` and leaves the
    cycle itself COMPLETED.
    """
    baseline_path = (config or {}).get("degradation_baseline")
    if not baseline_path:
        return
    try:
        baseline = load_snapshot(baseline_path)
        report = check_manifest(manifest, baseline, policy)
    except (OSError, json.JSONDecodeError, TypeError, ValueError, KeyError, AttributeError) as exc:
        manifest["monitoring"] = {
            "status": "insufficient_data",
            "reasons": [f"baseline load failed: {exc}"],
            "evaluated": [],
        }
        return
    manifest["monitoring"] = {
        "status": report.status,
        "reasons": list(report.reasons),
        "evaluated": list(report.evaluated),
    }


__all__ = [
    "apply_monitoring",
    "check_manifest",
    "check_manifest_files",
    "load_snapshot",
    "select_candidate",
    "snapshot_from_candidate",
]
