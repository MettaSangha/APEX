"""Tests for the acceptance re-derivation helper.

The helper exists so a corrected gate can be applied to completed manifests
without re-running an expensive study.  It must fail closed on missing or
mismatched inputs rather than emit a partial or stale acceptance file.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "regenerate_acceptance.py"


def _run(out: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--out", str(out)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )


def _setup(tmp_path: Path, manifest: dict) -> tuple[Path, Path]:
    preset = "zero_cost"
    out = tmp_path / "out"
    cycle = out / preset / "SENS-zero_cost"
    cycle.mkdir(parents=True)
    (out / "variants").mkdir()
    (out / "variants" / f"{preset}.json").write_text(
        json.dumps(
            {
                "study_id": "APEX-EP-TEST",
                "data": {"fingerprint": "sha256:" + "a" * 64},
                "protocol": {"folds": 4, "fold_bounds": [[0, 10], [10, 20], [20, 30], [30, 40]]},
            }
        ),
        encoding="utf-8",
    )
    (cycle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return out, cycle


def _manifest(fingerprint: str) -> dict:
    return {
        "status": "COMPLETED",
        "data_audit": {"passed": True, "fingerprint": fingerprint},
        "folds": [
            {"test_start": 0, "test_end": 10},
            {"test_start": 10, "test_end": 20},
            {"test_start": 20, "test_end": 30},
            {"test_start": 30, "test_end": 40},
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


def test_missing_manifest_exits_two(tmp_path: Path) -> None:
    out = tmp_path / "out"
    (out / "variants").mkdir(parents=True)
    (out / "variants" / "zero_cost.json").write_text("{}", encoding="utf-8")
    result = _run(out)
    assert result.returncode == 2
    assert "no completed presets" in result.stderr or "FAIL" in result.stderr


def test_fingerprint_mismatch_fails_closed_and_writes_nothing(tmp_path: Path) -> None:
    out, cycle = _setup(tmp_path, _manifest("sha256:" + "b" * 64))
    result = _run(out)
    assert result.returncode == 2
    assert "fingerprint" in result.stderr
    assert not (cycle / "acceptance.json").exists()


def test_regenerates_with_current_gate_when_evidence_matches(tmp_path: Path) -> None:
    canonical = ROOT / "reports" / "economic_sensitivity"
    if not (canonical / "zero_cost" / "SENS-zero_cost" / "manifest.json").is_file():
        pytest.skip("canonical sensitivity evidence not present")
    variant = json.loads(
        (canonical / "variants" / "zero_cost.json").read_text(encoding="utf-8")
    )
    manifest = json.loads(
        (canonical / "zero_cost" / "SENS-zero_cost" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    out, cycle = _setup(tmp_path, manifest)
    (out / "variants" / "zero_cost.json").write_text(
        json.dumps(variant), encoding="utf-8"
    )
    result = _run(out)
    assert result.returncode == 0, result.stderr
    acceptance = json.loads((out / "zero_cost" / "acceptance.json").read_text(encoding="utf-8"))
    assert acceptance["summary"]["not_evaluable"] == 0
    pbo = [
        check
        for check in acceptance["checks"]
        if check["id"] == "pbo" and check.get("candidate_id") in {"C-001", "C-002"}
    ]
    assert pbo, "expected PBO checks for the first candidates"
    assert all(check["status"] == "PASS" for check in pbo)