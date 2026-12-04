"""Regression tests for explicit PBO eligibility and fail-closed cycles."""

from __future__ import annotations

import json

import pytest

from apex.tournament.pipeline import _pbo_status, run_cycle


@pytest.mark.parametrize(
    "folds,min_folds,eligible,reason",
    [
        (2, 3, False, "fewer than 4 folds; fewer than min_folds (3)"),
        (3, 3, False, "fewer than 4 folds"),
        (3, 4, False, "fewer than 4 folds; fewer than min_folds (4)"),
        (4, 3, True, None),
        (4, 4, True, None),
    ],
)
def test_pbo_status_boundaries(folds, min_folds, eligible, reason):
    status = _pbo_status(folds, min_folds)
    assert status["eligible"] is eligible
    assert status["status"] == ("EVALUABLE" if eligible else "NOT_EVALUABLE")
    if reason is None:
        assert status["reason"] is None
        assert status["warnings"] == []
    else:
        assert status["reason"] == reason
        assert status["warnings"]


def test_run_cycle_marks_pbo_not_evaluable_for_two_folds_and_min_folds(tmp_path):
    config = {
        "cycle": 9101,
        "cycle_id": "TEST-PBO-2FOLD",
        "experiment_name": "APEX-TEST-PBO-2FOLD",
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

    result = run_cycle(config)
    manifest = json.loads(
        (tmp_path / "reports" / "TEST-PBO-2FOLD" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )

    assert result["status"] == "COMPLETED"
    assert result["pbo_eligible"] is False
    assert result["pbo_status"]["status"] == "NOT_EVALUABLE"
    assert result["pbo_status"]["folds"] == 2
    assert result["pbo_status"]["min_folds"] == 3
    assert "fewer than 4 folds" in result["pbo_status"]["reason"]
    assert "min_folds (3)" in result["pbo_status"]["reason"]
    assert manifest["pbo_status"]["status"] == "NOT_EVALUABLE"
    assert manifest["validation"]["folds_requested"] == 2
    assert manifest["validation"]["folds_actual"] == 2

    assert result["candidates"], "expected candidate evidence for the 2-fold cycle"
    assert all(candidate["lifecycle"] == "REJECTED" for candidate in result["candidates"])
    assert any(
        "PBO not evaluable" in (candidate["rejection_reason"] or "")
        for candidate in result["candidates"]
    )
    for candidate in manifest["candidates"]:
        assert candidate["pbo"]["evaluated"] is False
        assert candidate["pbo"]["pbo_eligible"] is False
        assert candidate["statistical"]["pbo_evaluated"] is False
        assert candidate["statistical"]["pass"] is False
        assert "PBO not evaluable" in candidate["rejection_reason"]