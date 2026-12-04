"""Regression tests for the larger-experiment reproducibility comparison."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from apex.tournament.reproducibility import diff_paths, normalise_for_comparison

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "reports" / "apex_larger_evidence"
RUNS = {"run1": "APEX-LARGER-RUN1", "run2": "APEX-LARGER-RUN2"}


def _manifest(run: str) -> dict[str, Any]:
    path = EVIDENCE / run / RUNS[run] / "manifest.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_larger_runs_are_substantively_identical() -> None:
    run1 = _manifest("run1")
    run2 = _manifest("run2")
    assert run1["status"] == run2["status"] == "COMPLETED"
    assert run1["data_audit"]["passed"] is True  # type: ignore[index]
    assert run2["data_audit"]["passed"] is True  # type: ignore[index]
    assert run1["coverage_rejections"] == run2["coverage_rejections"] == {}
    assert len(run1["fold_results"]) == len(run2["fold_results"]) == 6
    assert [candidate["candidate_id"] for candidate in run1["candidates"]] == [
        candidate["candidate_id"] for candidate in run2["candidates"]
    ]
    assert all(
        candidate["lifecycle"] == "REJECTED"
        for candidate in run1["candidates"] + run2["candidates"]
    )

    normalised1 = normalise_for_comparison(run1)
    normalised2 = normalise_for_comparison(run2)
    assert normalised1 == normalised2
    assert diff_paths(normalised1, normalised2) == []


def test_larger_manifest_differences_are_volatile_metadata_only() -> None:
    run1 = _manifest("run1")
    run2 = _manifest("run2")
    raw_differences = diff_paths(run1, run2)
    assert len(raw_differences) == 18
    markers = (
        "run_id",
        "registry_run_id",
        "cycle_id",
        "started_at",
        "completed_at",
        "output_dir",
        "registry_path",
    )
    assert all(
        any(marker in path for marker in markers) for path in raw_differences
    )


def test_normaliser_preserves_substantive_values() -> None:
    value = {
        "cycle_id": "RUN1",
        "started_at": "2026-01-01T00:00:00Z",
        "run_id": "RUN1-1",
        "result": {
            "sharpe": 1.5,
            "registry_run_id": "abc",
            "trades": 4,
        },
        "config": {
            "cycle_id": "RUN1",
            "output_dir": "/tmp/run1",
            "registry_path": "/tmp/run1/registry.sqlite3",
        },
    }
    assert normalise_for_comparison(value) == {
        "result": {"sharpe": 1.5, "trades": 4},
        "config": {},
    }