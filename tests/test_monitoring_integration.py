"""Tests for cycle-level monitoring wiring (read-only, status-preserving)."""

import json

from apex.monitoring.manifest import apply_monitoring, load_snapshot


def _candidate(**overrides):
    candidate = {
        "candidate_id": "c1",
        "hypothesis_id": "h1",
        "title": "test",
        "lifecycle": "PAPER_TRADING",
        "rank": 1,
        "summary": {"sharpe": 1.0, "max_drawdown": -0.15},
        "dsr": {"dsr": 0.90},
        "pbo": {"pbo": 0.30},
    }
    candidate.update(overrides)
    return candidate


def _manifest(*candidates):
    return {"candidates": list(candidates), "status": "COMPLETED"}


def _baseline(tmp_path, **overrides):
    values = {"sharpe": 1.0, "dsr": 0.90, "max_drawdown": 0.15, "pbo": 0.30}
    values.update(overrides)
    path = tmp_path / "baseline.json"
    path.write_text(json.dumps(values))
    return path


def test_no_baseline_adds_no_section():
    manifest = _manifest(_candidate())
    apply_monitoring(manifest, {})
    assert "monitoring" not in manifest
    assert manifest["status"] == "COMPLETED"


def test_ok_section_preserves_cycle_status(tmp_path):
    baseline = _baseline(tmp_path)
    manifest = _manifest(_candidate())
    apply_monitoring(manifest, {"degradation_baseline": str(baseline)})
    assert manifest["monitoring"]["status"] == "ok"
    assert manifest["status"] == "COMPLETED"


def test_degraded_section_does_not_change_cycle_status(tmp_path):
    baseline = _baseline(tmp_path)
    manifest = _manifest(_candidate(summary={"sharpe": 0.20, "max_drawdown": -0.15}))
    apply_monitoring(manifest, {"degradation_baseline": str(baseline)})
    assert manifest["monitoring"]["status"] == "degraded"
    # Monitoring must not promote, reject, or re-label the cycle.
    assert manifest["status"] == "COMPLETED"
    assert manifest["candidates"][0]["lifecycle"] == "PAPER_TRADING"


def test_missing_baseline_is_insufficient_but_cycle_completes(tmp_path):
    manifest = _manifest(_candidate())
    apply_monitoring(manifest, {"degradation_baseline": str(tmp_path / "missing.json")})
    assert manifest["monitoring"]["status"] == "insufficient_data"
    assert "baseline load failed" in manifest["monitoring"]["reasons"][0]
    assert manifest["status"] == "COMPLETED"


def test_invalid_baseline_json_is_insufficient(tmp_path):
    path = tmp_path / "baseline.json"
    path.write_text("{not json")
    manifest = _manifest(_candidate())
    apply_monitoring(manifest, {"degradation_baseline": str(path)})
    assert manifest["monitoring"]["status"] == "insufficient_data"
    assert manifest["status"] == "COMPLETED"


def test_no_eligible_candidates_yields_insufficient(tmp_path):
    baseline = _baseline(tmp_path)
    manifest = _manifest(_candidate(lifecycle="REJECTED", rejection_reason="failed"))
    apply_monitoring(manifest, {"degradation_baseline": str(baseline)})
    assert manifest["monitoring"]["status"] == "insufficient_data"
    assert any("no eligible candidates" in r for r in manifest["monitoring"]["reasons"])


def test_load_snapshot_round_trip(tmp_path):
    baseline = _baseline(tmp_path, sharpe=1.25)
    assert load_snapshot(baseline).sharpe == 1.25


def test_custom_policy_relaxes_threshold(tmp_path):
    from apex.monitoring import DegradationPolicy

    baseline = _baseline(tmp_path)
    manifest = _manifest(_candidate(summary={"sharpe": 0.50, "max_drawdown": -0.15}))
    apply_monitoring(
        manifest,
        {"degradation_baseline": str(baseline)},
        DegradationPolicy(max_sharpe_drop=0.90),
    )
    assert manifest["monitoring"]["status"] == "ok"
