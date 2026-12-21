"""Tests for manifest-level degradation checks (read-only)."""

import json

import pytest

from apex.monitoring import Snapshot
from apex.monitoring.manifest import (
    check_manifest,
    check_manifest_files,
    select_candidate,
    snapshot_from_candidate,
)


def _candidate(**overrides):
    candidate = {
        "candidate_id": "c1",
        "hypothesis_id": "h1",
        "title": "test",
        "lifecycle": "PAPER_TRADING",
        "rank": 1,
        "summary": {"sharpe": 1.0, "total_return": 0.2, "max_drawdown": -0.15},
        "dsr": {"dsr": 0.90},
        "pbo": {"pbo": 0.30},
    }
    candidate.update(overrides)
    return candidate


def _manifest(*candidates):
    return {"candidates": list(candidates)}


def _baseline(**overrides):
    values = {
        "sharpe": 1.0,
        "dsr": 0.90,
        "max_drawdown": 0.15,
        "pbo": 0.30,
    }
    values.update(overrides)
    return Snapshot(
        sharpe=values["sharpe"],
        dsr=values["dsr"],
        max_drawdown=values["max_drawdown"],
        pbo=values["pbo"],
    )


def test_ok_when_candidate_matches_baseline():
    report = check_manifest(_manifest(_candidate()), _baseline())
    assert report.status == "ok"
    assert set(report.evaluated) == {"sharpe", "dsr", "pbo", "max_drawdown"}


def test_degraded_on_candidate_sharpe_drop():
    report = check_manifest(_manifest(_candidate(summary={"sharpe": 0.40, "max_drawdown": -0.15})), _baseline())
    assert report.degraded


def test_drawdown_magnitude_is_normalized():
    # Manifest stores negative drawdown; the detector uses positive magnitude.
    report = check_manifest(
        _manifest(_candidate(summary={"sharpe": 1.0, "max_drawdown": -0.40})),
        _baseline(),
    )
    assert report.degraded
    assert any("max_drawdown" in reason for reason in report.reasons)


def test_selects_lowest_rank_not_first():
    degraded_rank2 = _candidate(candidate_id="c2", rank=2, summary={"sharpe": 0.20, "max_drawdown": -0.15})
    good_rank1 = _candidate(candidate_id="c1", rank=1)
    selected = select_candidate(_manifest(good_rank1, degraded_rank2))
    assert selected is not None
    assert selected["candidate_id"] == "c1"
    report = check_manifest(_manifest(good_rank1, degraded_rank2), _baseline())
    assert report.status == "ok"


def test_all_rejected_is_insufficient_data():
    manifest = _manifest(
        _candidate(lifecycle="REJECTED", rejection_reason="failed"),
        _candidate(candidate_id="c2", lifecycle="REJECTED", rank=2),
    )
    report = check_manifest(manifest, _baseline())
    assert report.status == "insufficient_data"
    assert any("no eligible candidates" in reason for reason in report.reasons)


def test_missing_metrics_are_insufficient():
    manifest = _manifest(
        _candidate(summary={}, dsr={}, pbo={})
    )
    report = check_manifest(manifest, _baseline())
    assert report.status == "insufficient_data"


def test_snapshot_from_candidate_normalizes_drawdown():
    snapshot = snapshot_from_candidate(_candidate())
    assert snapshot.max_drawdown == 0.15
    assert snapshot.sharpe == 1.0
    assert snapshot.dsr == 0.90
    assert snapshot.pbo == 0.30


def test_check_manifest_files(tmp_path):
    manifest_path = tmp_path / "manifest.json"
    baseline_path = tmp_path / "baseline.json"
    manifest_path.write_text(json.dumps(_manifest(_candidate())))
    baseline_path.write_text(
        json.dumps({"sharpe": 1.0, "dsr": 0.90, "max_drawdown": 0.15, "pbo": 0.30})
    )
    assert check_manifest_files(manifest_path, baseline_path).status == "ok"

    manifest_path.write_text(json.dumps(_manifest(_candidate(summary={"sharpe": 0.20, "max_drawdown": -0.15}))))
    assert check_manifest_files(manifest_path, baseline_path).degraded


def test_check_manifest_files_rejects_non_snapshot_baseline(tmp_path):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest(_candidate())))
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(json.dumps({"not": "a snapshot"}))
    # All metrics missing -> inconclusive, never ok.
    assert check_manifest_files(manifest_path, baseline_path).status == "insufficient_data"
