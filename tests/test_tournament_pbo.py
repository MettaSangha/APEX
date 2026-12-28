"""Regression tests for explicit PBO eligibility and fail-closed cycles."""

from __future__ import annotations

import json
import sqlite3

import numpy as np
import pytest

import apex.tournament.pipeline as pipeline_module

from apex.registry import ExperimentRegistry
from apex.tournament.pipeline import _pbo_status, run_cycle, fold_variant_metrics as original_fold_variant_metrics
from apex.tournament.research import build_hypotheses as build_hypotheses_impl
from apex.tournament.stats import deflated_sharpe_ratio as tournament_dsr
from apex.tournament.stats import (
    probability_of_backtest_overfitting,
)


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


def _assert_t7_reconciliation(manifest: dict, coverage_rejected_ids: set[str]) -> None:
    """Assert the T7 research-universe/MT counts reconcile and exclude rejects."""
    universe = manifest["research_universe"]
    mt = manifest["multiple_testing"]
    candidates = manifest["candidates"]
    rejected = manifest["rejected_candidates"]
    assert universe["hypothesis_count"] == len(build_hypotheses_impl())
    assert universe["candidate_count"] == len(candidates) + len(rejected)
    assert universe["candidate_count"] == universe["hypothesis_count"]
    assert (
        universe["eligible_candidate_count"]
        + universe["validation_rejected_candidate_count"]
        + universe["coverage_rejected_hypothesis_count"]
        == universe["candidate_count"]
    )
    assert universe["rejected_candidate_count"] == (
        universe["validation_rejected_candidate_count"]
        + universe["coverage_rejected_hypothesis_count"]
    )
    assert universe["coverage_rejected_hypothesis_count"] == len(rejected)
    assert universe["coverage_rejection_count"] == len(manifest["coverage_rejections"])
    for key in (
        "hypothesis_count",
        "candidate_count",
        "eligible_candidate_count",
        "validation_rejected_candidate_count",
        "coverage_rejected_hypothesis_count",
        "coverage_rejection_count",
    ):
        assert mt[key] == universe[key]
    assert mt["rejected_hypothesis_count"] == universe["rejected_candidate_count"]
    assert mt["n_tests"] == len(candidates)
    candidate_ids = {candidate["hypothesis_id"] for candidate in candidates}
    rejected_ids = {record["hypothesis_id"] for record in rejected}
    assert candidate_ids.isdisjoint(coverage_rejected_ids)
    assert rejected_ids == set(coverage_rejected_ids)
    for hypothesis_id in coverage_rejected_ids:
        assert hypothesis_id not in mt["p_values"]
        assert hypothesis_id not in mt["rejected_holm_bh"]


def test_run_cycle_retains_coverage_rejected_hypothesis(tmp_path, monkeypatch):
    """T7: a coverage-rejected hypothesis stays in the registry and manifest."""
    target = build_hypotheses_impl()[0]

    def forced_invalid(panel, variant, fold, **kwargs):
        if variant.hypothesis_id == target.id and int(fold["fold_id"]) == 1:
            return {
                "fold_id": int(fold["fold_id"]),
                "valid": False,
                "error": "forced coverage rejection",
            }
        return original_fold_variant_metrics(panel, variant, fold, **kwargs)

    monkeypatch.setattr("apex.tournament.pipeline.fold_variant_metrics", forced_invalid)
    config = {
        "cycle": 9201,
        "cycle_id": "TEST-T7-REJECTED",
        "experiment_name": "APEX-TEST-T7-REJECTED",
        "registry_path": str(tmp_path / "registry.sqlite3"),
        "output_dir": str(tmp_path / "reports"),
        "bars": 1000,
        "symbols": ["AAA/USD", "BBB/USD"],
        "timeframe": "1h",
        "seed": 2,
        "folds": 4,
        "min_test_bars": 100,
        "embargo": 24,
        "bootstrap_n": 10,
        "bootstrap_block": 10,
        "min_folds": 3,
    }

    result = run_cycle(config)
    manifest = json.loads(
        (tmp_path / "reports" / "TEST-T7-REJECTED" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    rejected = [
        record
        for record in result["rejected_candidates"]
        if record["hypothesis_id"] == target.id
    ]
    assert len(rejected) == 1
    rejected = rejected[0]
    assert rejected["lifecycle"] == "REJECTED"
    assert rejected["missing_fold_ids"] == [1]
    assert rejected["coverage"]["missing_fold_ids"] == [1]
    assert rejected["coverage"]["all_fold_ids"] == [1, 2, 3, 4]
    assert rejected["coverage"]["selected_fold_ids"] == [2, 3, 4]
    assert rejected["coverage"]["selected_record_count"] == 3
    assert rejected["coverage"]["first_error"] == "forced coverage rejection"
    fold1 = next(
        fold for fold in rejected["coverage"]["per_fold"] if fold["fold_id"] == 1
    )
    assert fold1["selected_variant_id"] is None
    assert fold1["error"] == "forced coverage rejection"
    assert fold1["attempted_variant_ids"]
    assert fold1["valid_variant_ids"] == []
    assert "missing folds 1" in rejected["rejection_reason"]
    assert rejected["registry_run_id"]
    assert rejected["registry_error"] is None
    assert target.id in manifest["coverage_rejections"]
    manifest_rejected = next(
        record
        for record in manifest["rejected_candidates"]
        if record["hypothesis_id"] == target.id
    )
    assert manifest_rejected["coverage"] == rejected["coverage"]
    _assert_t7_reconciliation(manifest, {target.id})
    assert target.id not in {candidate["hypothesis_id"] for candidate in manifest["candidates"]}

    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        run = registry.get_run(rejected["registry_run_id"])
        assert run.status == "REJECTED"
        assert run.metrics["hypothesis_id"] == target.id
        assert run.metrics["coverage"]["missing_fold_ids"] == [1]
        assert run.metrics["coverage"]["first_error"] == "forced coverage rejection"
        assert run.metrics["coverage"]["per_fold"][0]["error"] == "forced coverage rejection"
        assert run.metrics["lifecycle"] == "REJECTED"

    evidence = json.loads(
        (
            tmp_path
            / "reports"
            / "TEST-T7-REJECTED"
            / "evidence"
            / "rejected_candidates.json"
        ).read_text(encoding="utf-8")
    )
    evidence_record = next(
        record for record in evidence if record["hypothesis_id"] == target.id
    )
    assert evidence_record["registry_run_id"]
    assert evidence_record["coverage"]["first_error"] == "forced coverage rejection"


def test_run_cycle_retains_coverage_rejection_when_registry_db_fails(
    tmp_path, monkeypatch
):
    """T7: a registry DB failure retains the rejected record and warning."""
    target = build_hypotheses_impl()[0]

    def forced_invalid(panel, variant, fold, **kwargs):
        if variant.hypothesis_id == target.id and int(fold["fold_id"]) == 1:
            return {
                "fold_id": int(fold["fold_id"]),
                "valid": False,
                "error": "forced coverage rejection",
            }
        return original_fold_variant_metrics(panel, variant, fold, **kwargs)

    monkeypatch.setattr("apex.tournament.pipeline.fold_variant_metrics", forced_invalid)
    original_record_run = ExperimentRegistry.record_run

    def failing_record_run(self, experiment_id, **kwargs):
        if kwargs.get("config", {}).get("selection") == "coverage rejection":
            raise sqlite3.OperationalError("forced db failure")
        return original_record_run(self, experiment_id, **kwargs)

    monkeypatch.setattr(ExperimentRegistry, "record_run", failing_record_run)
    config = {
        "cycle": 9202,
        "cycle_id": "TEST-T7-REGISTRY-FAILURE",
        "experiment_name": "APEX-TEST-T7-REGISTRY-FAILURE",
        "registry_path": str(tmp_path / "registry.sqlite3"),
        "output_dir": str(tmp_path / "reports"),
        "bars": 1000,
        "symbols": ["AAA/USD", "BBB/USD"],
        "timeframe": "1h",
        "seed": 2,
        "folds": 4,
        "min_test_bars": 100,
        "embargo": 24,
        "bootstrap_n": 10,
        "bootstrap_block": 10,
        "min_folds": 3,
    }

    result = run_cycle(config)
    manifest = json.loads(
        (
            tmp_path
            / "reports"
            / "TEST-T7-REGISTRY-FAILURE"
            / "manifest.json"
        ).read_text(encoding="utf-8")
    )
    assert result["status"] == "COMPLETED_WITH_REGISTRY_WARNING"
    assert manifest["status"] == "COMPLETED_WITH_REGISTRY_WARNING"
    rejected = next(
        record
        for record in result["rejected_candidates"]
        if record["hypothesis_id"] == target.id
    )
    assert rejected["registry_run_id"] is None
    assert "OperationalError" in rejected["registry_error"]
    assert rejected["coverage"]["first_error"] == "forced coverage rejection"
    assert any(
        warning["scope"] == "rejected_candidate"
        and warning["hypothesis_id"] == target.id
        for warning in manifest["registry_warnings"]
    )
    _assert_t7_reconciliation(manifest, {target.id})
    evidence = json.loads(
        (
            tmp_path
            / "reports"
            / "TEST-T7-REGISTRY-FAILURE"
            / "evidence"
            / "rejected_candidates.json"
        ).read_text(encoding="utf-8")
    )
    evidence_record = next(
        record for record in evidence if record["hypothesis_id"] == target.id
    )
    assert evidence_record["registry_run_id"] is None
    assert "OperationalError" in evidence_record["registry_error"]
    assert evidence_record["coverage"]["first_error"] == "forced coverage rejection"


def test_run_cycle_multiple_coverage_rejections_reconcile_and_exclude_from_mt(
    tmp_path, monkeypatch
):
    """T7: multiple coverage rejections reconcile and stay out of MT."""
    targets = {"H-ALPHA-001", "H-ALPHA-002"}
    control = "H-ALPHA-005"

    def forced_metrics(panel, variant, fold, **kwargs):
        metrics = original_fold_variant_metrics(panel, variant, fold, **kwargs)
        if variant.hypothesis_id in targets and int(fold["fold_id"]) == 1:
            return {
                "fold_id": int(fold["fold_id"]),
                "valid": False,
                "error": "forced coverage rejection",
            }
        if variant.hypothesis_id == control and metrics.get("valid"):
            fold_id = int(fold["fold_id"])
            fold_sharpe = {1: 8.0, 2: 7.0, 3: 8.0, 4: 6.0, 5: 7.0, 6: 6.0}.get(
                fold_id, 6.0
            )
            metrics["train_sharpe"] = fold_sharpe
            metrics["test_sharpe"] = fold_sharpe
            metrics["test_total_return"] = 0.5 * fold_sharpe
            metrics["test_max_drawdown"] = -1.0
            metrics["test_trades"] = 100
            original_returns = list(metrics.get("test_returns", []))
            if original_returns:
                metrics["test_returns"] = [0.002] * len(original_returns)
                metrics["test_total_return"] = 0.002 * len(original_returns)
        elif variant.hypothesis_id == "H-ALPHA-006" and metrics.get("valid"):
            fold_id = int(fold["fold_id"])
            fold_sharpe = {1: 1.0, 2: 2.0, 3: 1.0, 4: 2.0, 5: 1.0, 6: 2.0}.get(
                fold_id, 1.5
            )
            metrics["train_sharpe"] = fold_sharpe
            metrics["test_sharpe"] = fold_sharpe
            metrics["test_total_return"] = 0.1 * fold_sharpe
            metrics["test_max_drawdown"] = -1.0
            metrics["test_trades"] = 100
        return metrics

    monkeypatch.setattr(
        "apex.tournament.pipeline.fold_variant_metrics", forced_metrics
    )
    original_adversarial = pipeline_module._adversarial_audit

    def forced_adversarial(summary, stress, fold_sharpes, sensitivity, limits):
        # The synthetic baseline does not produce a candidate that survives the
        # adversarial audit.  Require a candidate whose fold Sharpes are all
        # >= 6 (the injected control), rather than a single >= 6 fold, so the
        # mixed eligible/coverage-rejected lifecycle path is exercised without
        # accidentally flagging another candidate.
        observed_values = list(fold_sharpes.values())
        if observed_values and min(observed_values) >= 6.0 and max(observed_values) >= 8.0:
            return {
                "challenge": "injected control",
                "survived": True,
                "passed": True,
            }
        return original_adversarial(
            summary, stress, fold_sharpes, sensitivity, limits
        )

    monkeypatch.setattr(
        "apex.tournament.pipeline._adversarial_audit", forced_adversarial
    )
    config = {
        "cycle": 9206,
        "cycle_id": "TEST-T7-MULTI",
        "experiment_name": "APEX-TEST-T7-MULTI",
        "registry_path": str(tmp_path / "registry.sqlite3"),
        "output_dir": str(tmp_path / "reports"),
        "bars": 1200,
        "symbols": ["AAA/USD", "BBB/USD"],
        "timeframe": "1h",
        "seed": 3,
        "folds": 6,
        "min_test_bars": 100,
        "embargo": 24,
        "bootstrap_n": 100,
        "bootstrap_block": 10,
        "min_folds": 4,
    }

    result = run_cycle(config)
    manifest = json.loads(
        (tmp_path / "reports" / "TEST-T7-MULTI" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    rejected_ids = {
        record["hypothesis_id"] for record in manifest["rejected_candidates"]
    }
    assert rejected_ids == targets
    assert manifest["research_universe"]["coverage_rejected_hypothesis_count"] == 2
    _assert_t7_reconciliation(manifest, targets)
    assert manifest["research_universe"]["eligible_candidate_count"] >= 1
    control_candidate = next(
        candidate
        for candidate in manifest["candidates"]
        if candidate["hypothesis_id"] == control
    )
    assert control_candidate["lifecycle"] == "CONDITIONALLY_ACCEPTED"
    assert control in manifest["multiple_testing"]["rejected_holm_bh"]
    assert control_candidate["statistical"]["multiple_testing_rejected"] is False
    assert any(
        candidate["lifecycle"] != "REJECTED"
        for candidate in manifest["candidates"]
    )
    h006 = next(
        (
            candidate
            for candidate in manifest["candidates"] + manifest["rejected_candidates"]
            if candidate["hypothesis_id"] == "H-ALPHA-006"
        ),
        None,
    )
    assert h006 is not None
    assert h006["lifecycle"] == "REJECTED"
    for rejected in result["rejected_candidates"]:
        assert rejected["coverage"]["first_error"] == "forced coverage rejection"
        assert rejected["coverage"]["per_fold"][0]["selected_variant_id"] is None
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        for hypothesis_id in targets:
            record = next(
                candidate
                for candidate in manifest["rejected_candidates"]
                if candidate["hypothesis_id"] == hypothesis_id
            )
            run = registry.get_run(record["registry_run_id"])
            assert run.status == "REJECTED"
            assert run.metrics["hypothesis_id"] == hypothesis_id
            assert run.metrics["coverage"]["first_error"] == "forced coverage rejection"


def test_tournament_dsr_is_variance_aware_and_matches_validation() -> None:
    """T9: DSR uses the Sharpe variance and matches the validation path.

    The tournament statistic must use the same Lo (2002) / Bailey-Lopez de
    Prado (2014) expected-maximum construction as ``apex.validation``:
    estimator variance, the Euler-Mascheroni correction, and ``T-1`` scaling.
    A larger observed Sharpe variance must lower DSR for a fixed Sharpe.
    """
    import pandas as pd

    from apex.validation import deflated_sharpe_ratio as validation_dsr
    from apex.validation import deflated_sharpe_ratio_zscore

    rng = np.random.default_rng(11)
    returns = rng.normal(0.0008, 0.01, 400)
    observed = float(returns.mean() / returns.std(ddof=1))
    series = pd.Series(returns)
    skew = float(series.skew())
    kurtosis = float(series.kurt()) + 3.0  # raw, matching the tournament API

    base = tournament_dsr(
        observed,
        n_observations=len(returns),
        n_trials=16,
        skew=skew,
        kurtosis=kurtosis,
    )
    assert base["evaluated"] is True
    assert base["sr_variance_assumed"] is True
    assert base["sr_variance"] > 0

    # Parity with the validation implementation given the same moments/trials.
    assert base["z"] == pytest.approx(
        deflated_sharpe_ratio_zscore(returns, n_trials=16), abs=1e-9
    )
    assert base["dsr"] == pytest.approx(validation_dsr(returns, n_trials=16), abs=1e-12)

    # Variance sensitivity: quadrupling the estimator variance lowers DSR.
    high_var = tournament_dsr(
        observed,
        n_observations=len(returns),
        n_trials=16,
        skew=skew,
        kurtosis=kurtosis,
        sr_variance=4.0 * base["sr_variance"],
    )
    assert high_var["dsr"] < base["dsr"]
    assert high_var["sr_variance"] == pytest.approx(4.0 * base["sr_variance"])
    assert high_var["sr_variance_assumed"] is False

    # Trial-count sensitivity: more trials cannot increase DSR.
    many = tournament_dsr(
        observed,
        n_observations=len(returns),
        n_trials=60,
        skew=skew,
        kurtosis=kurtosis,
    )
    assert many["dsr"] <= base["dsr"]

    # Invalid variance values fall back to the moment-based estimator and are
    # labeled as assumed instead of silently changing the statistic.
    for bad in (float("nan"), 0.0, -1.0):
        fallback = tournament_dsr(
            observed,
            n_observations=len(returns),
            n_trials=16,
            skew=skew,
            kurtosis=kurtosis,
            sr_variance=bad,
        )
        assert fallback["evaluated"] is True
        assert fallback["sr_variance_assumed"] is True
        assert fallback["sr_variance"] == pytest.approx(base["sr_variance"])


def test_tournament_dsr_not_evaluable_on_short_series() -> None:
    short = tournament_dsr(0.1, n_observations=20, n_trials=4, skew=0.0, kurtosis=3.0)
    assert short["evaluated"] is False
    assert short["dsr"] == 0.0


def test_validation_rejection_reasons_uses_candidate_level_mt_flag():
    """F1: MT reason follows the candidate, not the family-level evaluated flag."""
    from apex.tournament.pipeline import _validation_rejection_reasons

    common = {
        "pre_mt_pass": True,
        "pbo_evaluable": True,
        "pbo_reason": "",
        "mt_rejected": True,
        "mt_not_evaluated": True,
        "risk_passed": True,
        "adversarial_survived": True,
        "dsr_evaluated": True,
    }
    assert _validation_rejection_reasons(**common) == [
        "multiple testing not evaluable"
    ]

    common["mt_not_evaluated"] = False
    assert _validation_rejection_reasons(**common) == [
        "multiple testing: not significant after Holm/BH"
    ]

    common["pre_mt_pass"] = False
    assert _validation_rejection_reasons(**common) == [
        "statistical significance/DSR/PBO",
        "multiple testing: not significant after Holm/BH",
    ]

def _assert_per_hypothesis_fold_evidence(manifest: dict) -> None:
    """Assert per-hypothesis rows cover every fold and differ from global selection."""
    assert manifest["status"] == "COMPLETED"
    evidence = manifest["per_hypothesis_fold_evidence"]
    assert evidence
    fold_ids = [int(fold["fold_id"]) for fold in manifest["folds"]]
    global_selection = {
        int(row["fold_id"]): row["selection"] for row in manifest["fold_results"]
    }
    assert len(manifest["candidates"]) >= 2
    distinct_candidates = 0
    for candidate in manifest["candidates"]:
        hypothesis_id = candidate["hypothesis_id"]
        assert hypothesis_id in evidence
        rows = evidence[hypothesis_id]
        assert [int(row["fold_id"]) for row in rows] == fold_ids
        assert all(row["selected"] for row in rows)
        assert {row["variant_id"] for row in rows} <= set(candidate["selected_variants"])
        assert len(rows) == len(candidate["fold_sharpes"])
        assert [row["test_sharpe"] for row in rows] == pytest.approx(candidate["fold_sharpes"])
        assert all(len(row["test_returns"]) > 0 for row in rows)
        assert candidate["fold_evidence"] == rows
        if [row["variant_id"] for row in rows] != [
            global_selection[int(row["fold_id"])] for row in rows
        ]:
            distinct_candidates += 1
    assert distinct_candidates >= 1
    assert len(manifest["fold_results"]) == len(fold_ids)
    assert manifest["fold_evidence_scope"].startswith(
        "per-hypothesis selected fold evidence"
    )
    assert "coverage-rejected" in manifest["fold_evidence_scope"]


def test_run_cycle_manifest_has_per_hypothesis_fold_evidence(tmp_path) -> None:
    """T6: manifest exposes per-hypothesis selected fold evidence, not only the global winner."""
    config = {
        "cycle": 9203,
        "cycle_id": "TEST-T6-FOLD-EVIDENCE",
        "experiment_name": "APEX-TEST-T6-FOLD-EVIDENCE",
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

    run_cycle(config)
    manifest = json.loads(
        (tmp_path / "reports" / "TEST-T6-FOLD-EVIDENCE" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    _assert_per_hypothesis_fold_evidence(manifest)


def test_run_cycle_manifest_has_per_hypothesis_fold_evidence_accepted_path(tmp_path) -> None:
    """T6: the same evidence contract on a PBO-eligible 6-fold cycle."""
    config = {
        "cycle": 9205,
        "cycle_id": "TEST-T6-FOLD-EVIDENCE-6FOLD",
        "experiment_name": "APEX-TEST-T6-FOLD-EVIDENCE-6FOLD",
        "registry_path": str(tmp_path / "registry.sqlite3"),
        "output_dir": str(tmp_path / "reports"),
        "bars": 1200,
        "symbols": ["AAA/USD", "BBB/USD"],
        "timeframe": "1h",
        "seed": 3,
        "folds": 6,
        "min_test_bars": 100,
        "embargo": 24,
        "bootstrap_n": 10,
        "bootstrap_block": 10,
        "min_folds": 4,
    }

    run_cycle(config)
    manifest = json.loads(
        (tmp_path / "reports" / "TEST-T6-FOLD-EVIDENCE-6FOLD" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["pbo_status"]["eligible"] is True
    assert any(candidate["pbo"].get("evaluated") for candidate in manifest["candidates"])
    _assert_per_hypothesis_fold_evidence(manifest)


def test_run_cycle_pbo_is_evaluated_for_every_candidate_not_just_some(tmp_path):
    """Every candidate must be PBO-evaluated against the full strategy set.

    Regression: PBO was computed inside the per-hypothesis loop, so candidates
    processed early saw only the strategies collected so far and were rejected
    as "not evaluable: fewer than 3 strategies" even in a six-strategy study.
    """
    config = {
        "cycle": 9207,
        "cycle_id": "TEST-PBO-FULL-SET",
        "experiment_name": "APEX-TEST-PBO-FULL-SET",
        "registry_path": str(tmp_path / "registry.sqlite3"),
        "output_dir": str(tmp_path / "reports"),
        "bars": 1200,
        "symbols": ["AAA/USD", "BBB/USD"],
        "timeframe": "1h",
        "seed": 5,
        "folds": 6,
        "min_test_bars": 100,
        "embargo": 24,
        "bootstrap_n": 100,
        "bootstrap_block": 10,
        "min_folds": 4,
    }

    run_cycle(config)
    manifest = json.loads(
        (tmp_path / "reports" / "TEST-PBO-FULL-SET" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    candidates = manifest["candidates"]
    assert len(candidates) >= 3, "need a study with at least three strategies"

    for candidate in candidates:
        pbo = candidate["pbo"]
        assert pbo.get("evaluated") is True, (
            f"{candidate['candidate_id']} was marked PBO unevaluable: "
            f"{pbo.get('reason')!r} (combinations={pbo.get('combinations')})"
        )
        assert (pbo.get("combinations") or 0) > 0

    # Every candidate must be scored against the same full strategy set, not a
    # prefix of the hypotheses processed before it.
    by_hypothesis = {candidate["hypothesis_id"]: candidate for candidate in candidates}
    reference = probability_of_backtest_overfitting(
        {hid: candidate["fold_sharpes"] for hid, candidate in by_hypothesis.items()},
        n_groups=4,
    )
    for candidate in candidates:
        assert candidate["pbo"]["pbo"] == pytest.approx(reference["pbo"])


@pytest.mark.parametrize(
    "synthetic,expected",
    [(True, "Synthetic 1-hour panel"), (False, "Local 1-hour market panel")],
)
def test_run_cycle_data_limitation_tracks_provenance(tmp_path, synthetic, expected):
    """The data limitation must match the pre-registration's provenance flag.

    Regression: the pipeline hard-coded "Synthetic" even when the frozen
    pre-registration records a real market panel, misstating the evidence.
    """
    config = {
        "cycle": 9208,
        "cycle_id": "TEST-PROVENANCE",
        "experiment_name": "APEX-TEST-PROVENANCE",
        "registry_path": str(tmp_path / "registry.sqlite3"),
        "output_dir": str(tmp_path / "reports"),
        "bars": 400,
        "symbols": ["AAA/USD", "BBB/USD"],
        "timeframe": "1h",
        "seed": 7,
        "folds": 2,
        "min_test_bars": 100,
        "embargo": 24,
        "bootstrap_n": 10,
        "bootstrap_block": 10,
        "min_folds": 3,
        "synthetic": synthetic,
    }

    run_cycle(config)
    manifest = json.loads(
        (tmp_path / "reports" / "TEST-PROVENANCE" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    texts = [
        limitation
        for candidate in manifest["candidates"]
        for limitation in candidate.get("limitations", [])
    ]
    assert any(expected in limitation for limitation in texts)
    other = "Local 1-hour market panel" if synthetic else "Synthetic 1-hour panel"
    assert not any(other in limitation for limitation in texts)
