"""Regression tests for verified resume behavior (WS-2).

A resume may return an existing result only when the manifest verifies as
complete and its evidence is intact. Unverifiable completed manifests must
raise ResumeIntegrityError and leave the manifest untouched.
"""

from __future__ import annotations

import json

import pytest

import apex.tournament.pipeline as pipeline_module
from apex.tournament.pipeline import (
    ResumeIntegrityError,
    _compute_evidence_digest,
    _default_config,
    _manifest_payload_digest,
    _research_id,
    run_cycle,
)


def _config(tmp_path, cycle_id: str) -> dict:
    return {
        "cycle_id": cycle_id,
        "cycle": 9202,
        "experiment_name": f"APEX-RESUME-TEST-{cycle_id}",
        "registry_path": str(tmp_path / "registry.sqlite3"),
        "output_dir": str(tmp_path / "reports"),
        "bars": 400,
        "symbols": ["AAA/USD"],
        "timeframe": "1h",
        "seed": 1,
        "folds": 2,
        "min_test_bars": 100,
        "embargo": 24,
        "bootstrap_n": 10,
        "bootstrap_block": 10,
        "min_folds": 3,
    }


def _root(tmp_path, config: dict):
    return tmp_path / "reports" / config["cycle_id"]


def _write_completed_manifest(output_root, status: str = "COMPLETED") -> dict:
    output_root.mkdir(parents=True, exist_ok=True)
    (output_root / "candidates.json").write_text('{"candidates": []}\n', encoding="utf-8")
    evidence = output_root / "evidence"
    evidence.mkdir(exist_ok=True)
    (evidence / "fold_results.jsonl").write_text('{"fold": 1}\n', encoding="utf-8")

    manifest = {
        "cycle_id": output_root.name,
        "status": status,
        "config": {},
        "cycle": 1,
        "started_at": "2026-12-23T00:00:00Z",
        "completed_at": "2026-12-23T00:00:01Z",
        "candidates": [],
        "ranking": [],
        "rejected_candidates": [],
        "research_universe": {},
        "registry_run_ids": {},
        "registry_missing_run_ids": [],
        "multiple_testing": {},
        "validation": {},
        "monitoring": None,
        "panel_fingerprint": None,
        "data_audit_passed": True,
        "pbo_eligible": False,
        "pbo_status": {},
    }
    fixture_config = {
        "cycle_id": output_root.name,
        "cycle": 9202,
        "experiment_name": f"APEX-RESUME-TEST-{output_root.name}",
        "registry_path": str(output_root.parents[1] / "registry.sqlite3"),
        "output_dir": str(output_root.parents[0]),
        "bars": 400,
        "symbols": ["AAA/USD"],
        "timeframe": "1h",
        "seed": 1,
        "folds": 2,
        "min_test_bars": 100,
        "embargo": 24,
        "bootstrap_n": 10,
        "bootstrap_block": 10,
        "min_folds": 3,
    }
    effective = _default_config(fixture_config)
    manifest["research_id"] = _research_id(
        effective,
        output_root.name,
        effective["experiment_name"],
        effective["registry_path"],
        pipeline_module.CostModel(),
        pipeline_module.RiskConfig(),
        effective.get("data_path"),
    )
    digest, files = _compute_evidence_digest(output_root)
    manifest["evidence_digest"] = digest
    manifest["evidence_files"] = files
    manifest["completion"] = {
        "protocol": "evidence-then-manifest-v1",
        "evidence_digest": digest,
        "evidence_file_count": len(files),
    }
    manifest["manifest_payload_digest"] = _manifest_payload_digest(manifest)
    (output_root / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )
    return manifest


def test_resume_verifies_completed_without_recompute(tmp_path):
    config = _config(tmp_path, "RESUME-HAPPY")
    root = _root(tmp_path, config)
    _write_completed_manifest(root)
    manifest_before = (root / "manifest.json").read_bytes()

    result = run_cycle({**config, "resume": True})

    assert result["resumed"] is True
    assert result["verified"] is True
    assert result["status"] == "COMPLETED"
    assert result["manifest_completion"]["complete"] is True
    assert result["manifest_completion"]["evidence_intact"] is True
    assert (root / "manifest.json").read_bytes() == manifest_before


def test_resume_refuses_tampered_evidence(tmp_path):
    config = _config(tmp_path, "RESUME-TAMPER-EVIDENCE")
    root = _root(tmp_path, config)
    manifest = _write_completed_manifest(root)
    manifest_before = (root / "manifest.json").read_bytes()
    (root / "evidence" / "fold_results.jsonl").write_text('{"fold": 2}\n', encoding="utf-8")

    with pytest.raises(ResumeIntegrityError):
        run_cycle({**config, "resume": True})

    assert (root / "manifest.json").read_bytes() == manifest_before


def test_resume_refuses_tampered_manifest_payload(tmp_path):
    config = _config(tmp_path, "RESUME-TAMPER-MANIFEST")
    root = _root(tmp_path, config)
    manifest = _write_completed_manifest(root)
    manifest["candidates"] = [{"candidate_id": "injected"}]
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    with pytest.raises(ResumeIntegrityError):
        run_cycle({**config, "resume": True})


def test_resume_refuses_when_evidence_file_removed(tmp_path):
    config = _config(tmp_path, "RESUME-REMOVED-EVIDENCE")
    root = _root(tmp_path, config)
    _write_completed_manifest(root)
    (root / "candidates.json").unlink()

    with pytest.raises(ResumeIntegrityError):
        run_cycle({**config, "resume": True})


def test_resume_refuses_legacy_lowercase_completed_manifest(tmp_path):
    config = _config(tmp_path, "RESUME-LEGACY")
    root = _root(tmp_path, config)
    root.mkdir(parents=True)
    (root / "candidates.json").write_text("{}", encoding="utf-8")
    (root / "manifest.json").write_text(
        json.dumps({"cycle_id": "RESUME-LEGACY", "status": "completed", "config": {}}),
        encoding="utf-8",
    )

    with pytest.raises(ResumeIntegrityError):
        run_cycle({**config, "resume": True})


def test_resume_allows_warning_status_when_evidence_intact(tmp_path):
    config = _config(tmp_path, "RESUME-WARNING")
    root = _root(tmp_path, config)
    _write_completed_manifest(root, status="COMPLETED_WITH_REGISTRY_WARNING")

    result = run_cycle({**config, "resume": True})

    assert result["resumed"] is True
    assert result["verified"] is True
    assert result["status"] == "COMPLETED_WITH_REGISTRY_WARNING"
    assert result["manifest_completion"]["complete"] is False
    assert result["manifest_completion"]["evidence_intact"] is True


def test_force_bypasses_verification_and_recomputes(tmp_path, monkeypatch):
    config = _config(tmp_path, "RESUME-FORCE")
    root = _root(tmp_path, config)
    _write_completed_manifest(root)
    (root / "evidence" / "fold_results.jsonl").write_text('{"fold": 2}\n', encoding="utf-8")

    class _Boom(RuntimeError):
        pass

    class _BoomRegistry:
        def __init__(self, *args, **kwargs):
            raise _Boom("registry construction")

    monkeypatch.setattr(pipeline_module, "ExperimentRegistry", _BoomRegistry)

    with pytest.raises(_Boom):
        run_cycle({**config, "resume": True, "force": True})
