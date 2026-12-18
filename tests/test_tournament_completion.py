"""Regression tests for T8: atomic completion and honest resume.

Reproduced defects: resume never resumed (manifest "COMPLETED" vs check
"completed") and silently re-ran, inflating registry attempts; COMPLETED
manifest was written before candidates/evidence, so a crash left a false
completion; registry construction sat outside the failure handler, leaving
manifests stuck at RUNNING; registry write failures were swallowed and the
cycle still reported COMPLETED with zero registry runs; FAILED history was
destroyed on rerun; a hand-crafted lowercase "completed" manifest was
replayed without evidence verification.
"""

from __future__ import annotations

import json

import pytest

from apex.registry import ExperimentRegistry, RegistryError
from apex.tournament import pipeline
from apex.tournament.pipeline import _default_config, run_cycle


def _config(tmp_path, cycle_id, **overrides):
    config = {
        "cycle": 9301,
        "cycle_id": cycle_id,
        "experiment_name": f"APEX-{cycle_id}",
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
    config.update(overrides)
    return config


def _manifest(tmp_path, cycle_id):
    return json.loads(
        (tmp_path / "reports" / cycle_id / "manifest.json").read_text(encoding="utf-8")
    )


def _registry_run_count(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        return len(registry.list_runs())


def test_completed_manifest_implies_evidence_present_and_parseable(tmp_path):
    result = run_cycle(_config(tmp_path, "TEST-T8-COMPLETE"))
    assert result["status"] == "COMPLETED"
    root = tmp_path / "reports" / "TEST-T8-COMPLETE"
    assert _manifest(tmp_path, "TEST-T8-COMPLETE")["status"] == "COMPLETED"
    json.loads((root / "candidates.json").read_text(encoding="utf-8"))
    for name in ("fold_results.jsonl", "candidate_metrics.jsonl", "events.jsonl"):
        lines = (root / "evidence" / name).read_text(encoding="utf-8").splitlines()
        assert lines, name
        for line in lines:
            json.loads(line)
    json.loads((root / "evidence" / "coverage_rejections.json").read_text())


def test_resume_returns_completed_without_new_registry_attempts(tmp_path):
    run_cycle(_config(tmp_path, "TEST-T8-RESUME"))
    before = _registry_run_count(tmp_path)
    assert before > 0
    result = run_cycle(_config(tmp_path, "TEST-T8-RESUME", resume=True))
    assert result.get("resumed") is True
    assert result["status"] == "COMPLETED"
    assert _registry_run_count(tmp_path) == before


def test_resume_with_missing_evidence_reruns(tmp_path):
    run_cycle(_config(tmp_path, "TEST-T8-RESUME-MISSING"))
    before = _registry_run_count(tmp_path)
    (tmp_path / "reports" / "TEST-T8-RESUME-MISSING" / "candidates.json").unlink()
    result = run_cycle(_config(tmp_path, "TEST-T8-RESUME-MISSING", resume=True))
    assert not result.get("resumed")
    assert result["status"] == "COMPLETED"
    assert _registry_run_count(tmp_path) > before
    manifest = _manifest(tmp_path, "TEST-T8-RESUME-MISSING")
    assert "evidence missing" in manifest["resume_rejected_reason"]
    assert manifest["previous_attempts"][-1]["status"] == "COMPLETED"


def test_handcrafted_lowercase_completed_manifest_not_replayed(tmp_path):
    root = tmp_path / "reports" / "TEST-T8-FORGED"
    root.mkdir(parents=True)
    (root / "manifest.json").write_text(
        json.dumps({"cycle_id": "TEST-T8-FORGED", "status": "completed"}),
        encoding="utf-8",
    )
    result = run_cycle(_config(tmp_path, "TEST-T8-FORGED", resume=True))
    assert not result.get("resumed")
    assert result["status"] == "COMPLETED"
    assert _manifest(tmp_path, "TEST-T8-FORGED")["status"] == "COMPLETED"


def test_registry_persistence_failure_fails_cycle(tmp_path, monkeypatch):
    def failing_record_run(self, *args, **kwargs):
        raise RegistryError("injected registry failure")

    monkeypatch.setattr(ExperimentRegistry, "record_run", failing_record_run)
    with pytest.raises(Exception, match="registry persistence failed"):
        run_cycle(_config(tmp_path, "TEST-T8-REGISTRY-FAIL"))
    manifest = _manifest(tmp_path, "TEST-T8-REGISTRY-FAIL")
    assert manifest["status"] == "FAILED"
    assert "registry persistence failed" in manifest["failure_reason"]
    # Evidence was written before the failure was declared.
    root = tmp_path / "reports" / "TEST-T8-REGISTRY-FAIL"
    assert (root / "candidates.json").is_file()
    assert (root / "evidence" / "candidate_metrics.jsonl").is_file()


def test_registry_constructor_failure_marks_failed_manifest(tmp_path):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("file, not a directory", encoding="utf-8")
    with pytest.raises(Exception):
        run_cycle(
            _config(
                tmp_path,
                "TEST-T8-CTOR-FAIL",
                registry_path=str(blocker / "registry.sqlite3"),
            )
        )
    manifest = _manifest(tmp_path, "TEST-T8-CTOR-FAIL")
    assert manifest["status"] == "FAILED"
    assert manifest["failure_reason"]


def test_failed_attempt_preserved_across_rerun(tmp_path):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("file, not a directory", encoding="utf-8")
    with pytest.raises(Exception):
        run_cycle(
            _config(
                tmp_path,
                "TEST-T8-HISTORY",
                registry_path=str(blocker / "registry.sqlite3"),
            )
        )
    result = run_cycle(_config(tmp_path, "TEST-T8-HISTORY"))
    assert result["status"] == "COMPLETED"
    manifest = _manifest(tmp_path, "TEST-T8-HISTORY")
    assert manifest["previous_attempts"], "failure history must survive rerun"
    last = manifest["previous_attempts"][-1]
    assert last["status"] == "FAILED"
    assert last["failure_reason"]


def test_crash_during_evidence_writes_never_leaves_completed(tmp_path, monkeypatch):
    original = pipeline._atomic_write_jsonl

    def crashing(path, rows):
        if path.name == "candidate_metrics.jsonl":
            raise KeyboardInterrupt("simulated hard crash")
        return original(path, rows)

    monkeypatch.setattr(pipeline, "_atomic_write_jsonl", crashing)
    with pytest.raises(KeyboardInterrupt):
        run_cycle(_config(tmp_path, "TEST-T8-CRASH"))
    manifest = _manifest(tmp_path, "TEST-T8-CRASH")
    assert manifest["status"] == "RUNNING"
    root = tmp_path / "reports" / "TEST-T8-CRASH"
    assert (root / "candidates.json").is_file()
    assert not (root / "evidence" / "candidate_metrics.jsonl").exists()


# --- T8 adversarial-review regressions ---------------------------------------


def _forged_bundle(tmp_path, cycle_id, *, candidates_payload, fold_lines, coverage, metrics_lines, events_lines):
    root = tmp_path / "reports" / cycle_id
    (root / "evidence").mkdir(parents=True)
    config = _config(tmp_path, cycle_id)
    manifest = {
        "cycle_id": cycle_id,
        "status": "COMPLETED",
        "config": _default_config(config),
        "candidates": [{"candidate_id": "FORGED"}],
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (root / "candidates.json").write_text(candidates_payload, encoding="utf-8")
    (root / "evidence" / "fold_results.jsonl").write_text(fold_lines, encoding="utf-8")
    (root / "evidence" / "coverage_rejections.json").write_text(coverage, encoding="utf-8")
    (root / "evidence" / "candidate_metrics.jsonl").write_text(metrics_lines, encoding="utf-8")
    (root / "evidence" / "events.jsonl").write_text(events_lines, encoding="utf-8")
    (root / "evidence" / "candidate_fold_results.jsonl").write_text(
        '{"hypothesis_id": "FORGED"}\n', encoding="utf-8"
    )
    (root / "evidence" / "variant_fold_results.jsonl").write_text(
        '{"hypothesis_id": "FORGED"}\n', encoding="utf-8"
    )
    return config


def test_resume_rejects_forged_evidence_bundle(tmp_path):
    config = _forged_bundle(
        tmp_path,
        "TEST-T8-FORGED-BUNDLE",
        candidates_payload=json.dumps({"cycle_id": "OTHER", "candidates": []}),
        fold_lines="GARBAGE NOT JSON\n",
        coverage="not json",
        metrics_lines="",
        events_lines="",
    )
    result = run_cycle({**config, "resume": True})
    assert not result.get("resumed")
    assert result["status"] == "COMPLETED"
    manifest = _manifest(tmp_path, "TEST-T8-FORGED-BUNDLE")
    assert manifest["resume_rejected_reason"]


def test_resume_rejects_wrong_shape_candidates(tmp_path):
    config = _forged_bundle(
        tmp_path,
        "TEST-T8-SCALAR",
        candidates_payload="12345",
        fold_lines='{"fold_id": 0}\n',
        coverage="{}",
        metrics_lines='{"candidate_id": "X"}\n',
        events_lines='{"event": "agent_activity"}\n',
    )
    result = run_cycle({**config, "resume": True})
    assert not result.get("resumed")
    assert "not a mapping" in _manifest(tmp_path, "TEST-T8-SCALAR")["resume_rejected_reason"]


def test_resume_rejects_config_mismatch(tmp_path):
    run_cycle(_config(tmp_path, "TEST-T8-CONFIG"))
    result = run_cycle(_config(tmp_path, "TEST-T8-CONFIG", resume=True, seed=999))
    assert not result.get("resumed")
    assert result["status"] == "COMPLETED"
    reason = _manifest(tmp_path, "TEST-T8-CONFIG")["resume_rejected_reason"]
    assert "config differs" in reason and "seed" in reason


def test_corrupt_manifest_fails_closed_to_fresh_attempt(tmp_path):
    root = tmp_path / "reports" / "TEST-T8-CORRUPT"
    root.mkdir(parents=True)
    (root / "manifest.json").write_bytes(b"\xff\xfe not utf-8")
    result = run_cycle(_config(tmp_path, "TEST-T8-CORRUPT", resume=True))
    assert result["status"] == "COMPLETED"
    assert not result.get("resumed")


def test_non_dict_manifest_recorded_unreadable(tmp_path):
    root = tmp_path / "reports" / "TEST-T8-NONDICT"
    root.mkdir(parents=True)
    (root / "manifest.json").write_text('["not", "a", "dict"]', encoding="utf-8")
    result = run_cycle(_config(tmp_path, "TEST-T8-NONDICT", resume=True))
    assert result["status"] == "COMPLETED"
    assert "not a mapping" in _manifest(tmp_path, "TEST-T8-NONDICT")["resume_rejected_reason"]


def test_failed_rerun_events_do_not_claim_completion(tmp_path, monkeypatch):
    run_cycle(_config(tmp_path, "TEST-T8-STALE-EVENTS"))
    events = tmp_path / "reports" / "TEST-T8-STALE-EVENTS" / "evidence" / "events.jsonl"
    assert "cycle_completed" in events.read_text(encoding="utf-8")

    def failing_record_run(self, *args, **kwargs):
        raise RegistryError("injected registry failure")

    monkeypatch.setattr(ExperimentRegistry, "record_run", failing_record_run)
    with pytest.raises(Exception, match="registry persistence failed"):
        run_cycle(_config(tmp_path, "TEST-T8-STALE-EVENTS", force=True))
    assert _manifest(tmp_path, "TEST-T8-STALE-EVENTS")["status"] == "FAILED"
    text = events.read_text(encoding="utf-8")
    assert "cycle_completed" not in text
    assert "cycle_failed" in text


def test_crash_at_commit_point_events_do_not_claim_completion(tmp_path, monkeypatch):
    original = pipeline._atomic_write_json

    def crashing(path, payload):
        if path.name == "manifest.json" and payload.get("status") == "COMPLETED":
            raise KeyboardInterrupt("simulated crash at commit point")
        return original(path, payload)

    monkeypatch.setattr(pipeline, "_atomic_write_json", crashing)
    with pytest.raises(KeyboardInterrupt):
        run_cycle(_config(tmp_path, "TEST-T8-COMMIT-CRASH"))
    assert _manifest(tmp_path, "TEST-T8-COMMIT-CRASH")["status"] == "RUNNING"
    events = (
        tmp_path / "reports" / "TEST-T8-COMMIT-CRASH" / "evidence" / "events.jsonl"
    ).read_text(encoding="utf-8")
    assert "cycle_completed" not in events


def test_post_commit_annotation_failure_does_not_uncommit(tmp_path, monkeypatch):
    original = pipeline._atomic_write_jsonl
    calls = {"events": 0}

    def flaky(path, rows):
        rows = list(rows)
        if path.name == "events.jsonl" and any(
            row.get("event") == "cycle_completed" for row in rows
        ):
            raise OSError("injected annotation failure")
        return original(path, rows)

    monkeypatch.setattr(pipeline, "_atomic_write_jsonl", flaky)
    result = run_cycle(_config(tmp_path, "TEST-T8-ANNOTATION"))
    assert result["status"] == "COMPLETED"
    assert _manifest(tmp_path, "TEST-T8-ANNOTATION")["status"] == "COMPLETED"
    events = (
        tmp_path / "reports" / "TEST-T8-ANNOTATION" / "evidence" / "events.jsonl"
    ).read_text(encoding="utf-8")
    assert "cycle_failed" not in events


def test_handler_survives_non_utf8_events(tmp_path, monkeypatch):
    root = tmp_path / "reports" / "TEST-T8-BAD-EVENTS"
    (root / "evidence").mkdir(parents=True)
    (root / "evidence" / "events.jsonl").write_bytes(
        b'\xff\xfe {"event": "cycle_completed"}\n'
    )

    def failing_record_run(self, *args, **kwargs):
        raise RegistryError("injected registry failure")

    monkeypatch.setattr(ExperimentRegistry, "record_run", failing_record_run)
    with pytest.raises(Exception, match="registry persistence failed"):
        run_cycle(_config(tmp_path, "TEST-T8-BAD-EVENTS"))
    assert _manifest(tmp_path, "TEST-T8-BAD-EVENTS")["status"] == "FAILED"
    events = (root / "evidence" / "events.jsonl").read_text(encoding="utf-8")
    assert "cycle_completed" not in events
    assert "cycle_failed" in events


def test_resume_rejects_manifest_evidence_contradiction(tmp_path):
    run_cycle(_config(tmp_path, "TEST-T8-CONTRADICTION"))
    root = tmp_path / "reports" / "TEST-T8-CONTRADICTION"
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    manifest["candidates"] = [{"candidate_id": "FORGED"}]
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    result = run_cycle(_config(tmp_path, "TEST-T8-CONTRADICTION", resume=True))
    assert not result.get("resumed")
    assert "contradict" in _manifest(tmp_path, "TEST-T8-CONTRADICTION")[
        "resume_rejected_reason"
    ]
