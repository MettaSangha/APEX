"""Regression tests for the frozen-contract binding in the proof evaluator.

The evaluator must compare a completed manifest against the *frozen* pre-registration,
not against the manifest's own data section.  A missing or mismatched fingerprint
must fail closed, and a manifest evaluated without explicit data metadata must
fall back to the frozen values rather than a vacuous pass.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from apex.proof.acceptance import evaluate_acceptance
from apex.proof.preregistration import load_preregistration

ROOT = Path(__file__).resolve().parents[1]
PREGRAM_PATH = ROOT / "proof" / "prereg" / "APEX-EP-0001.json"

FINGERPRINT = "sha256:2f184a5d3df77e082bc94dad2cf74a70e93ecb3228c02f0355adfd1bc6266aea"


def _prereg() -> dict:
    return load_preregistration(PREGRAM_PATH)


def _manifest(**overrides) -> dict:
    manifest = {
        "status": "COMPLETED",
        "data_audit": {"passed": True, "fingerprint": FINGERPRINT},
        "folds": [
            {"test_start": 2000, "test_end": 5335},
            {"test_start": 5335, "test_end": 8670},
            {"test_start": 8670, "test_end": 12005},
            {"test_start": 12005, "test_end": 13383},
        ],
        "candidates": [],
        "coverage_rejections": {},
        "research_universe": {
            "hypothesis_count": 0,
            "candidate_count": 0,
            "eligible_candidate_count": 0,
            "validation_rejected_candidate_count": 0,
            "coverage_rejected_hypothesis_count": 0,
        },
    }
    manifest.update(overrides)
    return manifest


def _study_checks(acceptance: dict) -> dict[str, dict]:
    return {check["id"]: check for check in acceptance["checks"] if check["scope"] == "study"}


def test_matching_fingerprint_and_bounds_pass() -> None:
    prereg = _prereg()
    acceptance = evaluate_acceptance(_manifest(), prereg)
    checks = _study_checks(acceptance)
    assert checks["data_fingerprint"]["status"] == "PASS"
    assert checks["fold_bounds"]["status"] == "PASS"


def test_mismatched_fingerprint_fails_closed() -> None:
    prereg = _prereg()
    manifest = _manifest(
        data_audit={"passed": True, "fingerprint": "sha256:" + "0" * 64}
    )
    acceptance = evaluate_acceptance(manifest, prereg)
    assert acceptance["verdict"] == "INVALID"
    assert _study_checks(acceptance)["data_fingerprint"]["status"] == "FAIL"


def test_empty_manifest_fingerprint_fails_closed() -> None:
    prereg = _prereg()
    manifest = _manifest(data_audit={"passed": True, "fingerprint": ""})
    acceptance = evaluate_acceptance(manifest, prereg)
    assert acceptance["verdict"] == "INVALID"
    assert _study_checks(acceptance)["data_fingerprint"]["status"] == "FAIL"


def test_missing_frozen_fingerprint_fails_closed() -> None:
    prereg = _prereg()
    manifest = _manifest()
    acceptance = evaluate_acceptance(
        manifest, prereg, data_metadata={"fold_bounds": prereg["protocol"]["fold_bounds"]}
    )
    assert acceptance["verdict"] == "INVALID"
    assert _study_checks(acceptance)["data_fingerprint"]["status"] == "FAIL"


def test_fold_bounds_must_equal_frozen_grid() -> None:
    prereg = _prereg()
    manifest = _manifest(
        folds=[
            {"test_start": 2000, "test_end": 5335},
            {"test_start": 5400, "test_end": 8670},
            {"test_start": 8670, "test_end": 12005},
            {"test_start": 12005, "test_end": 13383},
        ]
    )
    acceptance = evaluate_acceptance(manifest, prereg)
    assert acceptance["verdict"] == "INVALID"
    assert _study_checks(acceptance)["fold_bounds"]["status"] == "FAIL"


def test_evaluate_without_metadata_uses_frozen_values() -> None:
    prereg = _prereg()
    acceptance = evaluate_acceptance(_manifest(), prereg)
    checks = _study_checks(acceptance)
    assert checks["data_fingerprint"]["status"] == "PASS"
    assert checks["fold_bounds"]["status"] == "PASS"


def test_acceptance_does_not_mutate_inputs() -> None:
    prereg = _prereg()
    manifest = _manifest()
    manifest_snapshot = json.dumps(manifest, sort_keys=True, default=str)
    evaluate_acceptance(manifest, prereg)
    assert json.dumps(manifest, sort_keys=True, default=str) == manifest_snapshot


def _passing_candidate(pbo_value: float) -> dict:
    """A candidate that satisfies every gate except the one under test."""
    return {
        "candidate_id": "C-001",
        "hypothesis_id": "H-ALPHA-001",
        "lifecycle": "CONDITIONALLY_ACCEPTED",
        "rank": 1,
        "summary": {"total_return": 0.10, "sharpe": 1.0, "max_drawdown": -0.10},
        "bootstrap": {"evaluated": True, "ci_low": 0.01},
        "dsr": {"evaluated": True, "dsr": 0.99},
        "pbo": {"pbo": pbo_value, "evaluated": True, "pbo_eligible": True},
        "statistical": {
            "pass": True,
            "multiple_testing_rejected": False,
            "multiple_testing_evaluated": True,
        },
        "stress": {"sharpe": 0.5},
        "risk": {"passed": True},
        "adversarial": {"survived": True},
        "fold_sharpes": [0.5, 0.5, 0.5, 0.5],
    }


def _candidate_checks_by_id(acceptance: dict) -> dict[str, dict]:
    return {
        check["id"]: check
        for check in acceptance["checks"]
        if check["scope"] == "candidate"
    }


@pytest.mark.parametrize(
    "pbo_value,expected",
    [(0.0, "PASS"), (0.5, "PASS"), (0.5001, "FAIL"), (0.6667, "FAIL")],
)
def test_pbo_gate_uses_a_maximum_not_minimum(pbo_value, expected):
    """PBO is a maximum threshold: 0.0 must pass, 0.6667 must fail.

    Regression: the gate used a ``>=`` helper for a ``<=`` criterion, so a
    perfect PBO of 0.0 failed while 0.6667 (above the 0.5 limit) passed.
    """
    prereg = _prereg()
    manifest = _manifest(
        candidates=[_passing_candidate(pbo_value)],
        research_universe={
            "hypothesis_count": 1,
            "candidate_count": 1,
            "eligible_candidate_count": 1,
            "validation_rejected_candidate_count": 0,
            "coverage_rejected_hypothesis_count": 0,
        },
    )
    acceptance = evaluate_acceptance(manifest, prereg)
    assert _candidate_checks_by_id(acceptance)["pbo"]["status"] == expected
