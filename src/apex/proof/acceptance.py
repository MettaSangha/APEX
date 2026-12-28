"""Decision evaluation for a frozen APEX economic-proof pre-registration.

The evaluator reads a completed tournament manifest and the frozen contract.
It never modifies the manifest and never lowers a threshold.  A candidate is
admissible only when every criterion in the pre-registration passes; a
criterion that cannot be evaluated is a failure for admissibility, reported
separately as NOT_EVALUABLE.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

PASS = "PASS"
FAIL = "FAIL"
NOT_EVALUABLE = "NOT_EVALUABLE"


@dataclass(frozen=True)
class Check:
    scope: str  # study | candidate
    id: str
    description: str
    status: str
    detail: str
    candidate_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _cmp_pass(value: float | None, threshold: float, *, strict: bool) -> bool:
    if value is None:
        return False
    return value > threshold if strict else value >= threshold


def _cmp_le(value: float | None, threshold: float, *, strict: bool) -> bool:
    """Compare against a maximum threshold (value must not exceed it)."""
    if value is None:
        return False
    return value < threshold if strict else value <= threshold


def _candidate_checks(
    candidate: dict[str, Any],
    prereg: dict[str, Any],
) -> list[Check]:
    protocol = prereg["protocol"]
    acceptance = prereg["acceptance"]
    criteria = {str(item["id"]): item for item in acceptance["candidate_criteria"]}
    candidate_id = str(candidate.get("candidate_id") or candidate.get("hypothesis_id") or "UNKNOWN")
    folds = int(protocol["folds"])
    checks: list[Check] = []

    def add(criterion_id: str, status: str, detail: str) -> None:
        checks.append(
            Check(
                scope="candidate",
                id=criterion_id,
                description=str(criteria.get(criterion_id, {}).get("description", criterion_id)),
                status=status,
                detail=detail,
                candidate_id=candidate_id,
            )
        )

    summary = candidate.get("summary") or {}
    bootstrap = candidate.get("bootstrap") or {}
    dsr = candidate.get("dsr") or {}
    pbo = candidate.get("pbo") or {}
    stress = candidate.get("stress") or {}
    risk = candidate.get("risk") or {}
    adversarial = candidate.get("adversarial") or {}
    statistical = candidate.get("statistical") or {}
    fold_sharpes = [float(value) for value in (candidate.get("fold_sharpes") or []) if _number(value) is not None]
    fold_evidence = candidate.get("fold_evidence") or []

    # Coverage: the candidate must have selected evidence in every fold.
    if len(fold_sharpes) == folds and len(fold_evidence) == folds:
        add("coverage", PASS, f"{len(fold_sharpes)}/{folds} folds with selected evidence")
    else:
        add(
            "coverage",
            FAIL,
            f"coverage incomplete: fold_sharpes={len(fold_sharpes)}, fold_evidence={len(fold_evidence)}, expected {folds}",
        )

    total_return = _number(summary.get("total_return"))
    sharpe = _number(summary.get("sharpe"))
    if _cmp_pass(total_return, 0.0, strict=True) and _cmp_pass(sharpe, 0.0, strict=True):
        add(
            "net_expectancy",
            PASS,
            f"net OOS total_return={total_return:.6%}, sharpe={sharpe:.4f}",
        )
    else:
        add(
            "net_expectancy",
            FAIL,
            f"net OOS total_return={total_return!r}, sharpe={sharpe!r}; both must be > 0",
        )

    ci_low = _number(bootstrap.get("ci_low"))
    if bootstrap.get("evaluated") is True and _cmp_pass(ci_low, 0.0, strict=True):
        add(
            "confidence",
            PASS,
            f"bootstrap 95% CI low={ci_low:.4f} (evaluated={bootstrap.get('evaluated')})",
        )
    else:
        add(
            "confidence",
            FAIL,
            f"bootstrap CI low={ci_low!r}, evaluated={bootstrap.get('evaluated')!r}; must be > 0",
        )

    dsr_value = _number(dsr.get("dsr"))
    if dsr.get("evaluated") is True and _cmp_pass(
        dsr_value, float(protocol["min_validation_dsr"]), strict=False
    ):
        add(
            "dsr",
            PASS,
            f"DSR={dsr_value:.4f} >= {protocol['min_validation_dsr']} (evaluated=True)",
        )
    else:
        add(
            "dsr",
            FAIL,
            f"DSR={dsr_value!r}, evaluated={dsr.get('evaluated')!r}; "
            f"must be >= {protocol['min_validation_dsr']}",
        )

    pbo_value = _number(pbo.get("pbo"))
    pbo_eligible = pbo.get("pbo_eligible") is True
    pbo_evaluated = pbo.get("evaluated") is True
    if (
        pbo_evaluated
        and pbo_eligible
        and _cmp_le(pbo_value, float(protocol["max_pbo"]), strict=False)
    ):
        add(
            "pbo",
            PASS,
            f"PBO={pbo_value:.4f} <= {protocol['max_pbo']}, eligible=True, evaluated=True",
        )
    else:
        add(
            "pbo",
            FAIL,
            f"PBO={pbo_value!r}, evaluated={pbo_evaluated!r}, eligible={pbo_eligible!r}; "
            f"must be evaluated/eligible and <= {protocol['max_pbo']}",
        )

    mt_rejected = statistical.get("multiple_testing_rejected")
    mt_pass = statistical.get("pass") is True
    if mt_pass and mt_rejected is not True:
        add(
            "multiple_testing",
            PASS,
            "statistical.pass=True and not multiple-testing rejected",
        )
    else:
        add(
            "multiple_testing",
            FAIL,
            f"statistical.pass={mt_pass!r}, multiple_testing_rejected={mt_rejected!r}",
        )

    stress_sharpe = _number(stress.get("sharpe"))
    max_dd = _number(summary.get("max_drawdown"))
    risk_pass = risk.get("passed") is True
    if (
        risk_pass
        and _cmp_pass(stress_sharpe, float(protocol.get("min_stress_sharpe", 0.0)), strict=False)
        and _cmp_pass(max_dd, float(protocol.get("max_drawdown", -1.0)), strict=False)
    ):
        add(
            "risk",
            PASS,
            f"risk.passed=True, stress Sharpe={stress_sharpe!r}, max DD={max_dd!r}",
        )
    else:
        add(
            "risk",
            FAIL,
            f"risk.passed={risk_pass!r}, stress Sharpe={stress_sharpe!r}, "
            f"max DD={max_dd!r}",
        )

    if adversarial.get("survived") is True:
        add("adversarial", PASS, "adversarial.survived=True")
    else:
        add("adversarial", FAIL, f"adversarial.survived={adversarial.get('survived')!r}")

    positive_folds = sum(1 for value in fold_sharpes if value > 0.0)
    min_fold = min(fold_sharpes) if fold_sharpes else None
    min_fold_gate = float(protocol.get("min_fold_sharpe", -1.0))
    if (
        len(fold_sharpes) == folds
        and positive_folds >= int(protocol["min_positive_folds"])
        and _cmp_pass(min_fold, min_fold_gate, strict=False)
    ):
        add(
            "fold_consistency",
            PASS,
            f"{positive_folds}/{folds} positive folds, min fold Sharpe={min_fold:.4f} "
            f"(gate {min_fold_gate})",
        )
    else:
        add(
            "fold_consistency",
            FAIL,
            f"{positive_folds}/{folds} positive folds (need {protocol['min_positive_folds']}), "
            f"min fold Sharpe={min_fold!r} (gate {min_fold_gate})",
        )

    lifecycle = str(candidate.get("lifecycle") or "")
    if lifecycle != "REJECTED" and candidate.get("rank") is not None:
        add("lifecycle", PASS, f"lifecycle={lifecycle}, rank={candidate.get('rank')}")
    else:
        add("lifecycle", FAIL, f"lifecycle={lifecycle!r}, rank={candidate.get('rank')!r}")

    return checks


def _study_checks(
    manifest: dict[str, Any],
    prereg: dict[str, Any],
    data_metadata: dict[str, Any],
) -> list[Check]:
    protocol = prereg["protocol"]
    checks: list[Check] = []

    def add(check_id: str, description: str, status: str, detail: str) -> None:
        checks.append(Check("study", check_id, description, status, detail))

    status = str(manifest.get("status") or "")
    add(
        "manifest_status",
        "Manifest status is a completed research cycle",
        PASS if status in {"COMPLETED", "COMPLETED_WITH_REGISTRY_WARNING"} else FAIL,
        f"status={status!r}",
    )

    audit = manifest.get("data_audit") or {}
    add(
        "data_audit",
        "Data audit passed with the pinned panel",
        PASS if audit.get("passed") is True else FAIL,
        f"passed={audit.get('passed')!r}, fingerprint={audit.get('fingerprint')!r}",
    )
    fingerprint = str((audit.get("fingerprint") or ""))
    frozen_fingerprint = str(data_metadata.get("fingerprint") or "")
    if not frozen_fingerprint:
        add(
            "data_fingerprint",
            "Manifest data fingerprint equals the frozen panel",
            FAIL,
            "frozen data metadata has no fingerprint; cannot bind the manifest "
            "to the pre-registered panel",
        )
    elif fingerprint != frozen_fingerprint:
        add(
            "data_fingerprint",
            "Manifest data fingerprint equals the frozen panel",
            FAIL,
            f"manifest={fingerprint!r}, frozen={frozen_fingerprint!r}",
        )
    else:
        add(
            "data_fingerprint",
            "Manifest data fingerprint equals the frozen panel",
            PASS,
            f"fingerprint={fingerprint!r}",
        )

    manifest_folds = manifest.get("folds") or []
    expected_bounds = [list(pair) for pair in data_metadata.get("fold_bounds", [])]
    actual_bounds = [
        [int(fold["test_start"]), int(fold["test_end"])]
        for fold in manifest_folds
        if isinstance(fold, dict) and "test_start" in fold and "test_end" in fold
    ]
    bounds_ok = (
        len(manifest_folds) == int(protocol["folds"])
        and actual_bounds == expected_bounds
    )
    add(
        "fold_bounds",
        "Fold grid equals the frozen grid",
        PASS if bounds_ok else FAIL,
        f"actual={actual_bounds!r}, frozen={expected_bounds!r}",
    )

    candidates = manifest.get("candidates") or []
    coverage = manifest.get("coverage_rejections") or {}
    universe = manifest.get("research_universe") or {}
    candidate_count = len(candidates) + len(coverage)
    expected_count = int(universe.get("hypothesis_count", 0)) if universe else candidate_count
    reconciles = (
        int(universe.get("hypothesis_count", -1)) == candidate_count
        and int(universe.get("candidate_count", -1)) == candidate_count
        and int(universe.get("eligible_candidate_count", -1))
        + int(universe.get("validation_rejected_candidate_count", -1))
        + int(universe.get("coverage_rejected_hypothesis_count", -1))
        == candidate_count
    )
    add(
        "research_universe",
        "Research-universe counts reconcile exactly",
        PASS if reconciles else FAIL,
        f"candidates={len(candidates)}, coverage={len(coverage)}, "
        f"universe={universe!r}, expected={expected_count}",
    )
    return checks


def evaluate_acceptance(
    manifest: dict[str, Any],
    prereg: dict[str, Any],
    data_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate a manifest against the frozen pre-registration."""
    if data_metadata is None:
        data_metadata = {
            "fingerprint": str(prereg.get("data", {}).get("fingerprint") or ""),
            "fold_bounds": [list(pair) for pair in prereg["protocol"]["fold_bounds"]],
        }
    checks = _study_checks(manifest, prereg, data_metadata)
    candidates = manifest.get("candidates") or []
    candidate_checks: dict[str, list[Check]] = {}
    for candidate in candidates:
        candidate_id = str(candidate.get("candidate_id") or candidate.get("hypothesis_id"))
        candidate_checks[candidate_id] = _candidate_checks(candidate, prereg)
        checks.extend(candidate_checks[candidate_id])

    study_failures = [check for check in checks if check.scope == "study" and check.status == FAIL]
    admissible: list[str] = []
    rejected: list[dict[str, Any]] = []
    for candidate in candidates:
        candidate_id = str(candidate.get("candidate_id") or candidate.get("hypothesis_id"))
        candidate_failures = [
            check for check in candidate_checks.get(candidate_id, []) if check.status == FAIL
        ]
        if candidate_failures:
            rejected.append(
                {
                    "candidate_id": candidate_id,
                    "hypothesis_id": candidate.get("hypothesis_id"),
                    "lifecycle": candidate.get("lifecycle"),
                    "failed_criteria": [check.id for check in candidate_failures],
                    "rejection_reason": candidate.get("rejection_reason"),
                }
            )
        else:
            admissible.append(candidate_id)

    if study_failures:
        verdict = "INVALID"
    elif len(admissible) == 1:
        verdict = "POSITIVE"
    elif len(admissible) > 1:
        verdict = "POSITIVE_MULTI"
    else:
        verdict = "NEGATIVE"

    near_misses = [
        item
        for item in rejected
        if len(item["failed_criteria"]) == 1
    ]
    return {
        "study_id": prereg["study_id"],
        "manifest_status": manifest.get("status"),
        "verdict": verdict,
        "admissible_candidate_ids": admissible,
        "rejected_candidates": rejected,
        "coverage_rejections": manifest.get("coverage_rejections") or {},
        "near_misses": near_misses,
        "checks": [check.as_dict() for check in checks],
        "summary": {
            "study_checks": sum(1 for check in checks if check.scope == "study"),
            "candidate_checks": sum(len(values) for values in candidate_checks.values()),
            "passed": sum(1 for check in checks if check.status == PASS),
            "failed": sum(1 for check in checks if check.status == FAIL),
            "not_evaluable": sum(
                1 for check in checks if check.status == NOT_EVALUABLE
            ),
        },
    }


def render_report(acceptance: dict[str, Any]) -> str:
    """Render a concise markdown decision report."""
    lines = [
        f"# Economic proof decision — {acceptance['study_id']}",
        "",
        f"**Verdict:** {acceptance['verdict']}  ",
        f"**Manifest status:** {acceptance['manifest_status']}  ",
        f"**Admissible candidates:** {', '.join(acceptance['admissible_candidate_ids']) or 'none'}",
        "",
        "## Study checks",
        "",
    ]
    for check in acceptance["checks"]:
        if check["scope"] != "study":
            continue
        lines.append(f"- **{check['status']}** `{check['id']}` — {check['detail']}")
    lines.extend(["", "## Candidates", ""])
    for candidate_id in acceptance["admissible_candidate_ids"]:
        lines.append(f"- **PASS** `{candidate_id}` — admissible")
    for item in acceptance["rejected_candidates"]:
        lines.append(
            f"- **FAIL** `{item['candidate_id']}` — {', '.join(item['failed_criteria'])}"
        )
    if acceptance["near_misses"]:
        lines.extend(["", "## Near misses", ""])
        for item in acceptance["near_misses"]:
            lines.append(
                f"- `{item['candidate_id']}` failed only {', '.join(item['failed_criteria'])}"
            )
    lines.extend(["", "## Counts", ""])
    lines.append(f"```json\n{__import__('json').dumps(acceptance['summary'], indent=2, sort_keys=True)}\n```")
    return "\n".join(lines) + "\n"