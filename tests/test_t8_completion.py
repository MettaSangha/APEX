"""Regression tests for the evidence-then-manifest completion protocol."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

import apex.tournament.pipeline as pipeline_module
from apex.registry import ExperimentRegistry
from apex.tournament.pipeline import manifest_completion_status, run_cycle


def _config(tmp_path, cycle_id: str) -> dict:
    return {
        "cycle": 9201,
        "cycle_id": cycle_id,
        "experiment_name": f"APEX-TEST-{cycle_id}",
        "registry_path": str(tmp_path / "registry.sqlite3"),
        "output_dir": str(tmp_path / "reports"),
        "bars": 400,
        "symbols": ["AAA/USD", "BBB/USD"],
        "timeframe": "1h",
        "seed": 1,
        "folds": 2,
        "min_test_bars": 100,
        "embargo": 24,
        "bootstrap_n": 10,
        "bootstrap_block": 10,
        "min_folds": 3,
    }


def _output_root(tmp_path, cycle_id: str):
    return tmp_path / "reports" / cycle_id


def _manifest(output_root):
    return json.loads((output_root / "manifest.json").read_text(encoding="utf-8"))


def test_t8_completed_manifest_has_evidence_digest_and_registry_runs(tmp_path):
    cycle_id = "TEST-T8-COMPLETE"
    config = _config(tmp_path, cycle_id)

    result = run_cycle(config)
    output_root = _output_root(tmp_path, cycle_id)
    manifest = _manifest(output_root)

    assert result["status"] == "COMPLETED"
    assert manifest["status"] == "COMPLETED"
    assert manifest["evidence_digest"] == result["evidence_digest"]
    assert manifest["completion"]["protocol"] == "evidence-then-manifest-v1"
    assert "candidates.json" in manifest["evidence_files"]
    assert "evidence/fold_results.jsonl" in manifest["evidence_files"]
    assert "evidence/coverage_rejections.json" in manifest["evidence_files"]
    assert "evidence/candidate_metrics.jsonl" in manifest["evidence_files"]
    assert "evidence/events.jsonl" in manifest["evidence_files"]
    assert manifest["registry_missing_run_ids"] == []

    completion = manifest_completion_status(output_root)
    assert completion["complete"] is True
    assert completion["evidence_digest"] == manifest["evidence_digest"]

    registry = ExperimentRegistry(config["registry_path"])
    try:
        for candidate in manifest["candidates"]:
            run_id = candidate.get("registry_run_id")
            if run_id:
                registry.get_run(str(run_id))
    finally:
        registry.close()


def test_t8_failed_evidence_does_not_write_completed_manifest(tmp_path, monkeypatch):
    cycle_id = "TEST-T8-EVIDENCE-FAIL"
    config = _config(tmp_path, cycle_id)
    original = pipeline_module._atomic_write_jsonl

    def fail_on_candidate_metrics(path, rows):
        if path.name == "candidate_metrics.jsonl":
            raise OSError("simulated evidence write failure")
        original(path, rows)

    monkeypatch.setattr(pipeline_module, "_atomic_write_jsonl", fail_on_candidate_metrics)

    with pytest.raises(OSError, match="simulated evidence write failure"):
        run_cycle(config)

    output_root = _output_root(tmp_path, cycle_id)
    manifest = _manifest(output_root)
    assert manifest["status"] == "FAILED"
    assert "simulated evidence write failure" in manifest["failure_reason"]
    assert manifest["failure_at"]
    # Preserve the historical failed-manifest timestamp contract; status FAILED
    # is authoritative, and manifest_completion_status never treats FAILED as done.
    assert manifest["completed_at"] == manifest["failure_at"]
    assert manifest["evidence_status"] == "partial"
    assert "evidence_digest" not in manifest
    assert manifest_completion_status(output_root)["complete"] is False


def test_t8_missing_registry_prevents_completed_manifest(tmp_path, monkeypatch):
    cycle_id = "TEST-T8-REGISTRY-FAIL"
    config = _config(tmp_path, cycle_id)

    def missing_registry(registry, candidates):
        return ["CANDIDATE-MISSING"]

    monkeypatch.setattr(pipeline_module, "_missing_registry_runs", missing_registry)

    with pytest.raises(RuntimeError, match="missing/invalid registry runs"):
        run_cycle(config)

    output_root = _output_root(tmp_path, cycle_id)
    manifest = _manifest(output_root)
    assert manifest["status"] == "FAILED"
    # F5: the evidence is intact, so the FAILED manifest records it as
    # complete_unmanifested rather than pretending it was never written.
    assert manifest["evidence_status"] == "complete_unmanifested"
    assert manifest["evidence_digest"]
    assert manifest["evidence_files"]
    assert manifest_completion_status(output_root)["complete"] is False


def test_t8_completion_check_detects_missing_or_tampered_evidence(tmp_path):
    cycle_id = "TEST-T8-TAMPER"
    config = _config(tmp_path, cycle_id)
    run_cycle(config)
    output_root = _output_root(tmp_path, cycle_id)
    assert manifest_completion_status(output_root)["complete"] is True

    fold_results = output_root / "evidence" / "fold_results.jsonl"
    fold_results.unlink()
    missing = manifest_completion_status(output_root)
    assert missing["complete"] is False
    assert "digest/file set mismatch" in missing["reason"]

    fold_results.write_text('{"probe": true}\n', encoding="utf-8")
    tampered = manifest_completion_status(output_root)
    assert tampered["complete"] is False
    assert "digest/file set mismatch" in tampered["reason"]


def test_t8_completed_manifest_without_digest_is_incomplete(tmp_path):
    cycle_id = "TEST-T8-STALE-MANIFEST"
    config = _config(tmp_path, cycle_id)
    run_cycle(config)
    output_root = _output_root(tmp_path, cycle_id)
    manifest = _manifest(output_root)
    assert manifest["status"] == "COMPLETED"

    manifest.pop("evidence_digest")
    (output_root / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )
    status = manifest_completion_status(output_root)
    assert status["complete"] is False
    assert "lacks evidence digest" in status["reason"]


def test_t8_all_rejected_registry_outage_warns_not_completed(tmp_path, monkeypatch):
    """F1: an all-REJECTED cycle with every registry write failing must not be COMPLETED."""
    from apex.registry import RegistryError

    cycle_id = "TEST-T8-ALL-REJECTED-OUTCAGE"
    config = _config(tmp_path, cycle_id)

    def fail_record_run(self, *args, **kwargs):
        raise RegistryError("simulated registry outage")

    monkeypatch.setattr(ExperimentRegistry, "record_run", fail_record_run)

    result = run_cycle(config)
    output_root = _output_root(tmp_path, cycle_id)
    manifest = _manifest(output_root)

    assert all(candidate["lifecycle"] == "REJECTED" for candidate in manifest["candidates"])
    assert all(candidate.get("registry_run_id") is None for candidate in manifest["candidates"])
    assert manifest["status"] == "COMPLETED_WITH_REGISTRY_WARNING"
    assert manifest["status"] != "COMPLETED"
    assert set(manifest["registry_warning_ids"]) == {
        candidate["candidate_id"] for candidate in manifest["candidates"]
    }
    assert manifest["registry_exempt_run_ids"] == manifest["registry_warning_ids"]
    assert manifest["registry_missing_run_ids"] == []
    assert result["status"] == "COMPLETED_WITH_REGISTRY_WARNING"
    assert result["manifest_completion"]["status"] == "COMPLETED_WITH_REGISTRY_WARNING"
    # F1: the warning status must not expose a clean complete=True, even though
    # evidence is intact and there are zero successful registry runs.
    assert result["manifest_completion"]["complete"] is False
    assert result["manifest_completion"]["evidence_intact"] is True
    assert set(result["manifest_completion"]["registry_warning_ids"]) == {
        candidate["candidate_id"] for candidate in manifest["candidates"]
    }
    assert result["manifest_completion"]["registry_missing_run_ids"] == []


def test_t8_manifest_payload_edit_is_detected(tmp_path):
    cycle_id = "TEST-T8-PAYLOAD-TAMPER"
    config = _config(tmp_path, cycle_id)
    run_cycle(config)
    output_root = _output_root(tmp_path, cycle_id)

    manifest = _manifest(output_root)
    manifest["candidates"][0]["rank"] = 999
    (output_root / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )
    status = manifest_completion_status(output_root)
    assert status["complete"] is False
    assert "manifest payload digest mismatch" in status["reason"]


def test_t8_non_object_manifest_is_invalid_not_an_exception(tmp_path):
    cycle_id = "TEST-T8-NONOBJECT"
    config = _config(tmp_path, cycle_id)
    run_cycle(config)
    output_root = _output_root(tmp_path, cycle_id)
    (output_root / "manifest.json").write_text("[]", encoding="utf-8")

    status = manifest_completion_status(output_root)
    assert status["complete"] is False
    assert status["status"] == "INVALID_MANIFEST"
    assert "not a JSON object" in status["reason"]


def test_t8_missing_payload_digest_is_incomplete(tmp_path):
    cycle_id = "TEST-T8-MISSING-PAYLOAD"
    config = _config(tmp_path, cycle_id)
    run_cycle(config)
    output_root = _output_root(tmp_path, cycle_id)

    manifest = _manifest(output_root)
    manifest.pop("manifest_payload_digest")
    (output_root / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )
    status = manifest_completion_status(output_root)
    assert status["complete"] is False
    assert "lacks payload digest" in status["reason"]


def test_t8_invalid_json_manifest_is_invalid(tmp_path):
    cycle_id = "TEST-T8-INVALID-JSON"
    config = _config(tmp_path, cycle_id)
    run_cycle(config)
    output_root = _output_root(tmp_path, cycle_id)
    (output_root / "manifest.json").write_text("{not json", encoding="utf-8")

    status = manifest_completion_status(output_root)
    assert status["complete"] is False
    assert status["status"] == "INVALID_MANIFEST"


def test_t8_missing_manifest_is_missing(tmp_path):
    cycle_id = "TEST-T8-MISSING-MANIFEST"
    config = _config(tmp_path, cycle_id)
    run_cycle(config)
    output_root = _output_root(tmp_path, cycle_id)
    (output_root / "manifest.json").rename(output_root / "manifest.json.bak")

    status = manifest_completion_status(output_root)
    assert status["complete"] is False
    assert status["status"] == "MISSING"
    assert "missing" in status["reason"]


def test_t8_completion_block_tamper_is_detected(tmp_path):
    cycle_id = "TEST-T8-COMPLETION-BLOCK"
    config = _config(tmp_path, cycle_id)
    run_cycle(config)
    output_root = _output_root(tmp_path, cycle_id)

    manifest = _manifest(output_root)
    manifest["completion"]["evidence_file_count"] += 1
    (output_root / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )
    status = manifest_completion_status(output_root)
    assert status["complete"] is False
    assert "manifest payload digest mismatch" in status["reason"]


def test_t8_extra_evidence_file_breaks_completion(tmp_path):
    cycle_id = "TEST-T8-EXTRA-EVIDENCE"
    config = _config(tmp_path, cycle_id)
    run_cycle(config)
    output_root = _output_root(tmp_path, cycle_id)
    (output_root / "evidence" / "extra.json").write_text("{}", encoding="utf-8")

    status = manifest_completion_status(output_root)
    assert status["complete"] is False
    assert "digest/file set mismatch" in status["reason"]


def test_t8_manifest_is_written_after_evidence(tmp_path, monkeypatch):
    """Ordering guard: the COMPLETED manifest must be last, after all evidence."""
    cycle_id = "TEST-T8-MANIFEST-LAST"
    config = _config(tmp_path, cycle_id)
    output_root = _output_root(tmp_path, cycle_id)
    writes = []
    original_json = pipeline_module._atomic_write_json
    original_jsonl = pipeline_module._atomic_write_jsonl

    def spy_json(path, payload):
        writes.append(("json", Path(path), copy.deepcopy(payload)))
        original_json(path, payload)

    def spy_jsonl(path, rows):
        writes.append(("jsonl", Path(path), copy.deepcopy(rows)))
        original_jsonl(path, rows)

    monkeypatch.setattr(pipeline_module, "_atomic_write_json", spy_json)
    monkeypatch.setattr(pipeline_module, "_atomic_write_jsonl", spy_jsonl)
    run_cycle(config)

    manifest_indices = [
        index
        for index, (kind, path, payload) in enumerate(writes)
        if kind == "json"
        and path.name == "manifest.json"
        and payload.get("status") == "COMPLETED"
    ]
    assert manifest_indices, "no COMPLETED manifest write observed"
    # An early COMPLETED write followed by a final correct write would still
    # leave evidence unmanifested; require exactly one COMPLETED manifest write.
    assert len(manifest_indices) == 1, manifest_indices
    manifest_index = manifest_indices[0]
    evidence_indices = [
        index
        for index, (kind, path, _payload) in enumerate(writes)
        if path.name == "candidates.json" or path.parent.name == "evidence"
    ]
    assert evidence_indices, "no evidence writes observed"
    assert manifest_index > max(evidence_indices), (manifest_index, max(evidence_indices))


def test_t8_registry_get_run_failure_prevents_completed_manifest(tmp_path, monkeypatch):
    """F7(a): a real registry lookup failure must drive FAILED, not COMPLETED."""
    from apex.registry import RegistryError

    cycle_id = "TEST-T8-REGISTRY-GET-FAIL"
    config = _config(tmp_path, cycle_id)
    output_root = _output_root(tmp_path, cycle_id)

    original_record_run = ExperimentRegistry.record_run
    original_get_run = ExperimentRegistry.get_run
    captured_run_ids = []
    lookup_failure_enabled = {"on": False}

    def record_run(self, *args, **kwargs):
        result = original_record_run(self, *args, **kwargs)
        captured_run_ids.append(result)
        lookup_failure_enabled["on"] = True
        return result

    def get_run(self, run_id):
        if lookup_failure_enabled["on"] and run_id == captured_run_ids[0]:
            raise RegistryError("simulated missing registry run")
        return original_get_run(self, run_id)

    monkeypatch.setattr(ExperimentRegistry, "record_run", record_run)
    monkeypatch.setattr(ExperimentRegistry, "get_run", get_run)

    with pytest.raises(RuntimeError, match="missing/invalid registry runs"):
        run_cycle(config)

    manifest = _manifest(output_root)
    assert manifest["status"] == "FAILED"
    assert manifest["evidence_status"] == "complete_unmanifested"
    assert manifest["evidence_digest"]
    assert manifest_completion_status(output_root)["complete"] is False