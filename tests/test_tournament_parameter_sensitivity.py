"""Regression tests for T5 parameter-sensitivity coverage and gating."""

from __future__ import annotations

import statistics
from types import SimpleNamespace
from typing import Any

import pytest

from apex.tournament.pipeline import _adversarial_audit, _parameter_sensitivity


def _variant(variant_id: str):
    return SimpleNamespace(id=variant_id)


def test_parameter_sensitivity_requires_selected_coverage_only():
    variants = [_variant("V1"), _variant("V2"), _variant("V3")]
    all_fold_ids = {0, 1, 2}
    records: list[dict[str, Any]] = [
        {"variant_id": "V1", "fold_id": 0, "test_sharpe": 1.0},
        {"variant_id": "V1", "fold_id": 1, "test_sharpe": 2.0},
        {"variant_id": "V1", "fold_id": 2, "test_sharpe": 3.0},
        {"variant_id": "V2", "fold_id": 0, "test_sharpe": 2.0},
        {"variant_id": "V2", "fold_id": 1, "test_sharpe": 1.0},
        {"variant_id": "V2", "fold_id": 2, "test_sharpe": 4.0},
        # Non-selected and missing two folds: must not veto.
        {"variant_id": "V3", "fold_id": 0, "test_sharpe": 99.0},
    ]
    selected_records: list[dict[str, Any]] = [
        {"variant_id": "V1", "fold_id": 0, "test_sharpe": 1.0},
        {"variant_id": "V2", "fold_id": 1, "test_sharpe": 1.0},
        {"variant_id": "V1", "fold_id": 2, "test_sharpe": 3.0},
    ]

    error, sensitivity = _parameter_sensitivity(
        records, selected_records, all_fold_ids, variants
    )

    assert error is None
    assert sensitivity is not None
    assert sensitivity["selected_variant_ids"] == ["V1", "V2"]
    assert sensitivity["selected_variant_count"] == 2
    assert sensitivity["selected_folds"] == 3
    assert sensitivity["grid_variant_count"] == 2
    assert sensitivity["non_selected_incomplete_variants"] == {"V3": [1, 2]}
    assert sensitivity["selection_frequency"] == {"V1": 2, "V2": 1, "V3": 0}
    assert sensitivity["selected_test_sharpe_std"] == pytest.approx(
        statistics.stdev([1.0, 1.0, 3.0])
    )
    assert sensitivity["test_sharpe_std"] == pytest.approx(
        statistics.stdev([1.0, 2.0, 3.0, 2.0, 1.0, 4.0])
    )
    assert sensitivity["test_sharpe_std"] != pytest.approx(
        sensitivity["selected_test_sharpe_std"]
    )


def test_parameter_sensitivity_allows_selected_variant_missing_unused_folds():
    variants = [_variant("V1"), _variant("V2"), _variant("V3")]
    all_fold_ids = {0, 1, 2}
    records: list[dict[str, Any]] = [
        {"variant_id": "V1", "fold_id": 0, "test_sharpe": 1.0},
        {"variant_id": "V1", "fold_id": 1, "test_sharpe": 2.0},
        {"variant_id": "V1", "fold_id": 2, "test_sharpe": 3.0},
        # Selected on fold 0 only; missing folds 1 and 2 must not veto because
        # the union of selected per-fold evidence covers every fold.
        {"variant_id": "V2", "fold_id": 0, "test_sharpe": 4.0},
        {"variant_id": "V3", "fold_id": 0, "test_sharpe": 6.0},
        {"variant_id": "V3", "fold_id": 1, "test_sharpe": 7.0},
        {"variant_id": "V3", "fold_id": 2, "test_sharpe": 8.0},
    ]
    # V2 supplies fold 0; V1 supplies folds 1 and 2. V2 is incomplete, but
    # the selected union is complete and every selected record is valid.
    selected_records: list[dict[str, Any]] = [
        {"variant_id": "V2", "fold_id": 0, "test_sharpe": 4.0},
        {"variant_id": "V1", "fold_id": 1, "test_sharpe": 2.0},
        {"variant_id": "V1", "fold_id": 2, "test_sharpe": 3.0},
    ]

    error, sensitivity = _parameter_sensitivity(
        records, selected_records, all_fold_ids, variants
    )

    assert error is None
    assert sensitivity is not None
    assert sensitivity["selected_variant_ids"] == ["V1", "V2"]
    assert sensitivity["selected_variant_count"] == 2
    assert sensitivity["selected_folds"] == 3
    assert sensitivity["grid_variant_count"] == 2
    assert sensitivity["grid_available"] is True
    assert sensitivity["selected_incomplete_variants"] == {"V2": [1, 2]}
    assert sensitivity["non_selected_incomplete_variants"] == {}
    assert sensitivity["selection_frequency"] == {"V1": 2, "V2": 1, "V3": 0}
    assert sensitivity["selected_test_sharpe_std"] == pytest.approx(
        statistics.stdev([4.0, 2.0, 3.0])
    )
    assert sensitivity["test_sharpe_std"] == pytest.approx(
        statistics.stdev([1.0, 2.0, 3.0, 6.0, 7.0, 8.0])
    )


def test_parameter_sensitivity_rejects_union_coverage_gap():
    variants = [_variant("V1"), _variant("V2")]
    all_fold_ids = {0, 1, 2}
    records: list[dict[str, Any]] = [
        {"variant_id": "V1", "fold_id": 0, "test_sharpe": 1.0},
        {"variant_id": "V1", "fold_id": 1, "test_sharpe": 2.0},
        {"variant_id": "V1", "fold_id": 2, "test_sharpe": 3.0},
        {"variant_id": "V2", "fold_id": 0, "test_sharpe": 4.0},
        {"variant_id": "V2", "fold_id": 1, "test_sharpe": 5.0},
    ]
    # Fold 2 has no selected record and fold 0 is duplicated; the selected
    # union must cover every fold exactly once.
    selected_records: list[dict[str, Any]] = [
        {"variant_id": "V1", "fold_id": 0, "test_sharpe": 1.0},
        {"variant_id": "V1", "fold_id": 1, "test_sharpe": 2.0},
        {"variant_id": "V2", "fold_id": 0, "test_sharpe": 4.0},
    ]

    error, sensitivity = _parameter_sensitivity(
        records, selected_records, all_fold_ids, variants
    )

    assert error is not None
    assert error.startswith("selected parameter evidence does not cover every fold")
    assert sensitivity is None


def test_adversarial_gate_uses_selected_parameter_dispersion():
    summary = {"sharpe": 1.0, "total_return": 0.1}
    stress = {"valid": True, "sharpe": 1.0}
    fold_sharpes = {"0": 1.0, "1": 1.1}
    limits = {"min_fold_sharpe": -0.5, "max_parameter_sensitivity": 0.75}

    stable_selected = {
        "test_sharpe_std": 10.0,
        "selected_test_sharpe_std": 0.1,
    }
    result = _adversarial_audit(
        summary, stress, fold_sharpes, stable_selected, limits
    )
    assert result["survived"] is True
    assert result["parameter_sensitivity"] == pytest.approx(0.1)

    unstable_selected = {
        "test_sharpe_std": 0.1,
        "selected_test_sharpe_std": 1.0,
    }
    result = _adversarial_audit(
        summary, stress, fold_sharpes, unstable_selected, limits
    )
    assert result["survived"] is False
    assert result["parameter_sensitivity"] == pytest.approx(1.0)


def test_adversarial_gate_falls_back_to_grid_dispersion():
    summary = {"sharpe": 1.0, "total_return": 0.1}
    stress = {"valid": True, "sharpe": 1.0}
    fold_sharpes = {"0": 1.0, "1": 1.1}
    limits = {"min_fold_sharpe": -0.5, "max_parameter_sensitivity": 0.75}

    result = _adversarial_audit(
        summary,
        stress,
        fold_sharpes,
        {"test_sharpe_std": 1.0},
        limits,
    )
    assert result["survived"] is False
    assert result["parameter_sensitivity"] == pytest.approx(1.0)