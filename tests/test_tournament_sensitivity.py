"""Regression tests for T5: within-fold parameter-sensitivity semantics.

Reproduced defects: (1) any variant missing any fold coverage-rejected the
whole hypothesis even when the selected variant covered every fold;
(2) sensitivity pooled all variant-by-fold test Sharpes, conflating
between-fold variance with between-parameter variance — variants identical
within each fold with fold Sharpes [2, 0, -2, 0] measured pooled std 1.477,
double the 0.75 gate, with zero parameter dispersion; (3) invalid
variant-fold error strings were discarded.
"""

from __future__ import annotations

import json
import math

import pytest

from apex.tournament import pipeline
from apex.tournament.pipeline import _adversarial_audit, _parameter_sensitivity, run_cycle


def _records(variant_fold_sharpes: dict[str, dict[int, float]]):
    return [
        {"variant_id": variant_id, "fold_id": fold_id, "test_sharpe": value}
        for variant_id, folds in variant_fold_sharpes.items()
        for fold_id, value in folds.items()
    ]


def test_identical_within_fold_variants_measure_zero_dispersion():
    # Zero parameter dispersion; large between-fold variance. The legacy
    # pooled statistic vetoed this at ~1.477 against a 0.75 gate.
    fold_sharpes = [2.0, 0.0, -2.0, 0.0]
    records = _records(
        {
            variant: {fold: fold_sharpes[fold] for fold in range(4)}
            for variant in ("V-1", "V-2", "V-3")
        }
    )
    sensitivity = _parameter_sensitivity(records, ["V-1", "V-2", "V-3"], {0, 1, 2, 3}, [], [])
    assert sensitivity["evaluated"] is True
    assert sensitivity["within_fold_std_mean"] == pytest.approx(0.0)
    assert sensitivity["within_fold_std_max"] == pytest.approx(0.0)
    # Legacy pooled value still reported for comparability.
    assert sensitivity["legacy_pooled_test_sharpe_std"] == pytest.approx(1.477, abs=0.01)


def test_within_fold_dispersion_measured_per_fold():
    records = _records(
        {
            "V-1": {0: 1.0, 1: 1.0},
            "V-2": {0: 2.0, 1: 1.0},
            "V-3": {0: 3.0, 1: 1.0},
        }
    )
    sensitivity = _parameter_sensitivity(records, ["V-1", "V-2", "V-3"], {0, 1}, [], [])
    assert sensitivity["evaluated"] is True
    # Fold 0 std (ddof=1) of [1,2,3] is 1.0; fold 1 is 0.0.
    assert sensitivity["within_fold_std_by_fold"] == {"0": pytest.approx(1.0), "1": pytest.approx(0.0)}
    assert sensitivity["within_fold_std_mean"] == pytest.approx(0.5)
    assert sensitivity["within_fold_std_max"] == pytest.approx(1.0)


def test_incomplete_non_selected_variant_does_not_veto():
    records = _records(
        {
            "V-1": {0: 1.0, 1: 1.1, 2: 0.9, 3: 1.0},
            "V-2": {0: 1.2, 1: 1.0, 2: 1.1, 3: 0.8},
            "V-3": {0: 0.8, 1: 0.9, 3: 1.2},  # missing fold 2
        }
    )
    invalid = [{"variant_id": "V-3", "fold_id": 2, "error": "warmup leaves an empty window"}]
    sensitivity = _parameter_sensitivity(
        records, ["V-1", "V-2", "V-3"], {0, 1, 2, 3}, invalid, []
    )
    assert sensitivity["evaluated"] is True
    assert sensitivity["incomplete_variants"] == {"V-3": [2]}
    assert sensitivity["invalid_variant_folds"] == invalid
    assert sensitivity["valid_variants_per_fold"]["2"] == 2


def test_thin_fold_makes_sensitivity_unevaluable():
    records = _records(
        {
            "V-1": {0: 1.0, 1: 1.0},
            "V-2": {0: 1.1},  # fold 1 has a single valid variant
        }
    )
    sensitivity = _parameter_sensitivity(records, ["V-1", "V-2"], {0, 1}, [], [])
    assert sensitivity["evaluated"] is False
    assert sensitivity["within_fold_std_mean"] is None
    assert "fewer than 2 valid variants" in sensitivity["reason"]
    assert "[1]" in sensitivity["reason"]


def test_adversarial_gate_fails_closed_when_sensitivity_unevaluable():
    sensitivity = _parameter_sensitivity(
        _records({"V-1": {0: 1.0}, "V-2": {0: 1.0}}), ["V-1", "V-2"], {0, 1}, [], []
    )
    audit = _adversarial_audit(
        {},
        {"valid": True, "sharpe": 1.0},
        {"0": 1.0, "1": 1.0},
        sensitivity,
        {"min_fold_sharpe": -0.5, "max_parameter_sensitivity": 0.75},
    )
    assert audit["survived"] is False
    assert audit["parameter_sensitivity_evaluated"] is False
    assert audit["parameter_sensitivity"] is None
    assert "unevaluable" in audit["parameter_sensitivity_reason"]


def test_adversarial_gate_uses_within_fold_metric_at_unchanged_threshold():
    # Identical within fold: passes sensitivity despite pooled std > gate.
    fold_sharpes = [2.0, 0.0, -2.0, 0.0]
    records = _records(
        {
            variant: {fold: fold_sharpes[fold] for fold in range(4)}
            for variant in ("V-1", "V-2", "V-3")
        }
    )
    sensitivity = _parameter_sensitivity(records, ["V-1", "V-2", "V-3"], {0, 1, 2, 3}, [], [])
    audit = _adversarial_audit(
        {},
        {"valid": True, "sharpe": 1.0},
        {str(i): value for i, value in enumerate(fold_sharpes)},
        sensitivity,
        {"min_fold_sharpe": -2.5, "max_parameter_sensitivity": 0.75},
    )
    assert audit["parameter_sensitivity"] == pytest.approx(0.0)
    assert audit["parameter_sensitivity_legacy_pooled"] > 0.75
    assert audit["survived"] is True


def _cycle_config(tmp_path, cycle_id):
    return {
        "cycle": 9201,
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


def test_cycle_incomplete_variant_preserves_candidate(tmp_path, monkeypatch):
    """One non-selected variant invalid in one fold must not vanish the
    hypothesis (the original T5 probe), and its error must be recorded."""
    original = pipeline._fold_result

    def flaky(panel, variant, fold, **kwargs):
        if variant.id == "V-001-04" and int(fold["fold_id"]) == 2:
            return {"valid": False, "error": "injected invalid fold for T5 test"}
        return original(panel, variant, fold, **kwargs)

    monkeypatch.setattr(pipeline, "_fold_result", flaky)
    result = run_cycle(_cycle_config(tmp_path, "TEST-T5-INCOMPLETE"))
    manifest = json.loads(
        (tmp_path / "reports" / "TEST-T5-INCOMPLETE" / "manifest.json").read_text()
    )
    assert "H-ALPHA-001" not in manifest.get("coverage_rejections", {})
    candidate = next(
        c for c in manifest["candidates"] if c["hypothesis_id"] == "H-ALPHA-001"
    )
    sensitivity = candidate["parameter_sensitivity"]
    assert sensitivity["incomplete_variants"].get("V-001-04") == [2]
    assert any(
        entry["variant_id"] == "V-001-04"
        and entry["fold_id"] == 2
        and "injected invalid fold" in entry["error"]
        for entry in sensitivity["invalid_variant_folds"]
    )
    assert result["status"] == "COMPLETED"


def test_cycle_thin_fold_rejects_candidate_with_reason(tmp_path, monkeypatch):
    """Fewer than 2 valid variants in a fold: candidate preserved as
    REJECTED with the sensitivity reason, not vanished."""
    original = pipeline._fold_result

    def thin(panel, variant, fold, **kwargs):
        if variant.id in {"V-002-02", "V-002-03"} and int(fold["fold_id"]) == 1:
            return {"valid": False, "error": "injected thin fold for T5 test"}
        return original(panel, variant, fold, **kwargs)

    monkeypatch.setattr(pipeline, "_fold_result", thin)
    run_cycle(_cycle_config(tmp_path, "TEST-T5-THIN"))
    manifest = json.loads(
        (tmp_path / "reports" / "TEST-T5-THIN" / "manifest.json").read_text()
    )
    candidate = next(
        c for c in manifest["candidates"] if c["hypothesis_id"] == "H-ALPHA-002"
    )
    assert candidate["parameter_sensitivity"]["evaluated"] is False
    assert candidate["lifecycle"] == "REJECTED"
    assert "parameter sensitivity unevaluable" in (candidate["rejection_reason"] or "")
    assert math.isfinite(candidate["parameter_sensitivity"]["legacy_pooled_test_sharpe_std"])


def test_duplicate_records_do_not_make_thin_fold_evaluated():
    records = _records({"V-1": {0: 1.0, 1: 1.0}, "V-2": {0: 1.1}})
    records.append({"variant_id": "V-1", "fold_id": 1, "test_sharpe": 1.0})
    sensitivity = _parameter_sensitivity(records, ["V-1", "V-2"], {0, 1}, [], [])
    assert sensitivity["evaluated"] is False
    assert sensitivity["valid_variants_per_fold"]["1"] == 1
