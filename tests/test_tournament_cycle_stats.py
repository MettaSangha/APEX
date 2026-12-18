"""Regression tests for Wave 0.5: T4 cycle PBO, T7 tombstones/family,
T9 DSR wiring, T6 fold evidence tables.

Reproduced defects: PBO computed inside the per-hypothesis loop on the
hypotheses processed so far (first candidates unevaluable, statistic
differed per candidate); coverage-rejected hypotheses vanished from
candidates/ranking/registry and the multiple-testing family; one
unevaluable candidate vetoed the whole cycle; DSR ignored cross-trial
variance; manifest fold_results showed one global winner per fold with
no per-hypothesis evidence.
"""

from __future__ import annotations

import json

import pytest

from apex.registry import ExperimentRegistry
from apex.tournament.pipeline import _pbo_status, run_cycle


def _config(tmp_path, cycle_id, **overrides):
    config = {
        "cycle": 9401,
        "cycle_id": cycle_id,
        "experiment_name": f"APEX-{cycle_id}",
        "registry_path": str(tmp_path / "registry.sqlite3"),
        "output_dir": str(tmp_path / "reports"),
        "bars": 800,
        "symbols": ["AAA/USD", "BBB/USD"],
        "timeframe": "1h",
        "seed": 1,
        "folds": 4,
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


def test_pbo_identical_for_every_candidate(tmp_path):
    run_cycle(_config(tmp_path, "TEST-T4-IDENTICAL"))
    manifest = _manifest(tmp_path, "TEST-T4-IDENTICAL")
    pbos = [candidate["pbo"] for candidate in manifest["candidates"]]
    assert len(pbos) == 6
    assert all(pbo == pbos[0] for pbo in pbos)
    assert pbos[0] == manifest["cycle_pbo"]
    assert pbos[0]["n_strategies_attempted"] == 6
    assert pbos[0]["n_strategies_evaluated"] == manifest["hypothesis_lifecycle"][
        "complete_coverage"
    ]


def test_every_attempted_hypothesis_has_candidate_and_registry_run(tmp_path):
    result = run_cycle(_config(tmp_path, "TEST-T7-FAMILY"))
    manifest = _manifest(tmp_path, "TEST-T7-FAMILY")
    assert len(manifest["candidates"]) == 6
    assert len(result["candidates"]) == 6
    assert manifest["multiple_testing"]["n_tests"] == 6
    assert manifest["hypothesis_lifecycle"]["attempted"] == 6
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        runs = registry.list_runs()
    assert len(runs) == 6
    tombstones = [
        c for c in manifest["candidates"] if c.get("rejection_stage") == "coverage"
    ]
    for tombstone in tombstones:
        assert tombstone["lifecycle"] == "REJECTED"
        assert tombstone["rank"] is None
        assert tombstone["summary"] is None
        assert tombstone["dsr"]["evaluated"] is False
    rejected_runs = [r for r in runs if r.status == "REJECTED"]
    assert len(rejected_runs) == len(tombstones)


def test_dsr_records_cross_trial_variance(tmp_path):
    run_cycle(_config(tmp_path, "TEST-T9-WIRING"))
    manifest = _manifest(tmp_path, "TEST-T9-WIRING")
    info = manifest["dsr_trials"]
    assert info["n_trials"] == 19
    assert info["n_variants_in_variance"] >= 3
    assert info["trial_sr_sd"] is not None and info["trial_sr_sd"] > 0
    for candidate in manifest["candidates"]:
        if candidate.get("rejection_stage") == "coverage":
            continue
        assert candidate["dsr"]["evaluated"] is True
        assert candidate["dsr"]["sr0"] is not None
        assert candidate["dsr"]["trial_sr_sd"] == pytest.approx(info["trial_sr_sd"])
        assert candidate["dsr"]["n_variants_in_variance"] == info[
            "n_variants_in_variance"
        ]


def test_t6_fold_evidence_tables(tmp_path):
    run_cycle(_config(tmp_path, "TEST-T6-TABLES"))
    manifest = _manifest(tmp_path, "TEST-T6-TABLES")
    selected = manifest["candidate_fold_results"]
    variant_rows = manifest["variant_fold_results"]
    # Every attempted variant x fold present: 19 variants x 4 folds.
    assert len(variant_rows) == 19 * 4
    assert all(row["selected"] for row in selected)
    complete = manifest["hypothesis_lifecycle"]["complete_coverage"]
    assert len(selected) == complete * 4
    for row in selected:
        assert row["train_sharpe"] is not None
        assert row["test_sharpe"] is not None
        assert row["baseline_test_sharpe"] is not None
    # Legacy global fold_results shape unchanged.
    assert len(manifest["fold_results"]) == 4
    assert set(manifest["fold_results"][0]) >= {"fold_id", "selection"}
    root = tmp_path / "reports" / "TEST-T6-TABLES" / "evidence"
    for name in ("candidate_fold_results.jsonl", "variant_fold_results.jsonl"):
        lines = (root / name).read_text(encoding="utf-8").strip().splitlines()
        assert lines
        for line in lines:
            assert isinstance(json.loads(line), dict)


def test_pbo_status_validates_min_folds():
    with pytest.raises(ValueError):
        _pbo_status(4, 0)
    with pytest.raises(ValueError):
        _pbo_status(4, -1)
    with pytest.raises(ValueError):
        _pbo_status(4, 3.9)
    with pytest.raises(ValueError):
        _pbo_status(4, True)
    assert _pbo_status(4, 3)["eligible"] is True


def test_unevaluable_pbo_is_null_not_zero(tmp_path):
    result = run_cycle(_config(tmp_path, "TEST-T4-NULL", folds=2))
    manifest = _manifest(tmp_path, "TEST-T4-NULL")
    for candidate in manifest["candidates"]:
        assert candidate["pbo"]["evaluated"] is False
        assert candidate["pbo"]["pbo"] is None
    for candidate in result["candidates"]:
        assert candidate["pbo"] is None
