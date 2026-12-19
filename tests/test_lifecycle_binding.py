"""APEX-002: lifecycle binding adversarial tests.

Reproduced defects (pre-fix): synthetic tournament evidence plus the
``allow_paper_trading`` config boolean produced PAPER_TRADING lifecycle
with no source-type check and no registry promotion; gate thresholds were
ordinary caller-controlled config values that could be weakened at will;
unknown config keys and truthy non-boolean flags were silently accepted;
the registry would record and promote VALIDATED runs on synthetic data.
"""

from __future__ import annotations

import json
import math
from dataclasses import replace

import pytest

from apex.registry import ExperimentRegistry, InvalidPromotion, RegistryError
from apex.tournament import pipeline
from apex.tournament.pipeline import _default_config, run_cycle
from apex.tournament.research import load_panel

_HYPOTHESIS_IDS = [f"H-ALPHA-00{i}" for i in range(1, 7)]


def _config(tmp_path, cycle_id, **overrides):
    config = {
        "cycle": 9501,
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


def _force_gates_pass(monkeypatch):
    """Make every statistical/risk/adversarial gate pass.

    This isolates the lifecycle decision: if PAPER_TRADING appears, it is
    because the lifecycle logic granted it, not because evidence was weak.
    """
    monkeypatch.setattr(pipeline, "_risk_audit", lambda *a, **k: {"passed": True})
    monkeypatch.setattr(
        pipeline, "_adversarial_audit", lambda *a, **k: {"survived": True}
    )
    monkeypatch.setattr(
        pipeline, "_statistical_audit", lambda *a, **k: {"pass": True}
    )
    monkeypatch.setattr(
        pipeline.stats_lib,
        "deflated_sharpe_ratio",
        lambda *a, **k: {"evaluated": True, "dsr": 0.99},
    )
    monkeypatch.setattr(
        pipeline.stats_lib,
        "probability_of_backtest_overfitting",
        lambda *a, **k: {"evaluated": True, "pbo": 0.10},
    )
    monkeypatch.setattr(
        pipeline.stats_lib,
        "multiple_testing",
        lambda *a, **k: {
            "rejected_holm_bh": list(_HYPOTHESIS_IDS),
            "not_evaluated": [],
            "n_tests": 6,
        },
    )


def _manifest(tmp_path, cycle_id):
    return json.loads(
        (tmp_path / "reports" / cycle_id / "manifest.json").read_text(
            encoding="utf-8"
        )
    )


def test_synthetic_evidence_cannot_reach_paper_trading(tmp_path, monkeypatch):
    _force_gates_pass(monkeypatch)
    result = run_cycle(
        _config(
            tmp_path,
            "TEST-002-SYNTHETIC",
            allow_paper_trading=True,
            approve_for_review=True,
            approved_by="owner",
            approval_ref="AUTH-TEST",
        )
    )
    lifecycles = {c["lifecycle"] for c in result["candidates"]}
    assert "PAPER_TRADING" not in lifecycles
    # Synthetic evidence is not even review-approval eligible.
    assert "APPROVED_FOR_REVIEW" not in lifecycles
    manifest = _manifest(tmp_path, "TEST-002-SYNTHETIC")
    assert manifest["data"]["source_type"] == "synthetic"
    for candidate in manifest["candidates"]:
        assert candidate["source_type"] == "synthetic"
        assert candidate["paper_trading_eligible"] is False
        assert candidate["promotion_requirements"]


def test_tournament_caps_below_paper_trading_for_local_file(tmp_path, monkeypatch):
    _force_gates_pass(monkeypatch)
    real_load = load_panel

    def local_file_panel(config):
        panel = real_load({**config, "data_path": None})
        provenance = {
            **panel.provenance,
            "source_type": "local_file",
            "source": "fixture.csv",
            "synthetic": False,
        }
        return replace(panel, provenance=provenance)

    monkeypatch.setattr(pipeline, "load_panel", local_file_panel)
    result = run_cycle(
        _config(
            tmp_path,
            "TEST-002-LOCAL",
            allow_paper_trading=True,
            approve_for_review=True,
            approved_by="owner",
            approval_ref="AUTH-TEST",
        )
    )
    lifecycles = {c["lifecycle"] for c in result["candidates"]}
    assert "PAPER_TRADING" not in lifecycles
    assert "APPROVED_FOR_REVIEW" in lifecycles
    manifest = _manifest(tmp_path, "TEST-002-LOCAL")
    for candidate in manifest["candidates"]:
        assert candidate["paper_trading_eligible"] is False
        assert any(
            "registry" in requirement.lower()
            for requirement in candidate["promotion_requirements"]
        )


@pytest.mark.parametrize(
    "override",
    [
        {"min_validation_dsr": 0.50},
        {"max_pbo": 0.90},
        {"max_drawdown": -0.50},
        {"max_cvar_95": -0.20},
        {"min_worst_bar": -0.90},
        {"min_stress_sharpe": -1.0},
        {"min_fold_sharpe": -2.0},
        {"max_parameter_sensitivity": 5.0},
        {"min_folds": 2},
        {"cost_stress_multiplier": 1.0},
    ],
)
def test_thresholds_cannot_be_weakened_below_policy_floors(override):
    with pytest.raises(ValueError):
        _default_config(override)


def test_thresholds_may_be_tightened_and_defaults_unchanged():
    config = _default_config(
        {
            "min_validation_dsr": 0.99,
            "max_pbo": 0.25,
            "max_drawdown": -0.10,
            "max_cvar_95": -0.02,
            "min_worst_bar": -0.10,
            "min_stress_sharpe": 0.5,
            "min_fold_sharpe": 0.0,
            "max_parameter_sensitivity": 0.25,
            "min_folds": 4,
            "cost_stress_multiplier": 3.0,
        }
    )
    assert config["min_validation_dsr"] == 0.99
    defaults = _default_config({})
    assert defaults["min_validation_dsr"] == 0.95
    assert defaults["max_pbo"] == 0.50
    assert defaults["max_drawdown"] == -0.20
    assert defaults["max_cvar_95"] == -0.05
    assert defaults["min_worst_bar"] == -0.25
    assert defaults["min_stress_sharpe"] == 0.0
    assert defaults["min_fold_sharpe"] == -0.50
    assert defaults["max_parameter_sensitivity"] == 0.75
    assert defaults["min_folds"] == 3
    assert defaults["cost_stress_multiplier"] == 2.0


@pytest.mark.parametrize(
    "override",
    [
        {"unknown_key": True},
        {"allow_paper_trading": "yes"},
        {"allow_paper_trading": 1},
        {"approve_for_review": "true"},
        {"resume": "yes"},
        {"force": 1},
        {"min_validation_dsr": "0.99"},
        {"min_validation_dsr": True},
        {"max_pbo": math.nan},
        {"max_pbo": math.inf},
        {"max_pbo": 1.5},
        {"min_validation_dsr": 1.5},
        {"folds": "4"},
        {"folds": True},
        {"folds": 1},
        {"seed": 1.5},
        {"symbols": "BTC/USD"},
        {"symbols": []},
        {"symbols": ["BTC/USD", "BTC/USD"]},
        {"symbols": [123]},
        {"approved_by": 123},
        {"approval_ref": None},
        {"approve_for_review": True},  # no approver/ref: fail closed
        {"approve_for_review": True, "approved_by": "owner"},
        {"data_path": 123},
        {"experiment_name": ""},
        {"timeframe": ""},
        {"fold_bounds": "nope"},
        {"fold_bounds": [[0, "x"]]},
        {"embargo": -1},
        {"bars": 0},
    ],
)
def test_invalid_tournament_config_fails_closed(override):
    with pytest.raises(ValueError):
        _default_config(override)


def _synthetic_dataset():
    return {
        "source_type": "synthetic",
        "source": "synthetic:seed=1",
        "synthetic": True,
        "fingerprint": "synthetic-fingerprint",
        "symbols": ["AAA/USD"],
        "timeframe": "1h",
        "rows": 100,
    }


def _real_dataset():
    return {
        "source_type": "local_file",
        "source": "fixture.csv",
        "fingerprint": "real-fingerprint",
        "symbols": ["AAA/USD"],
        "timeframe": "1h",
        "rows": 100,
    }


def _validation(evidence_ref):
    return {
        "validation": {
            "status": "PASS",
            "validator": "independent-validator",
            "evidence_ref": evidence_ref,
            "validated_at": "2026-12-19T00:00:00Z",
        }
    }


def test_registry_rejects_validated_status_on_synthetic_data(tmp_path):
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("synthetic-validated")
        evidence = registry.record_run(
            experiment,
            config={"evidence": True},
            metrics={"sharpe": 1.0},
            dataset=_real_dataset(),
            status="COMPLETED",
            recorded_by="validation-harness",
        )
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_synthetic_dataset(),
                status="VALIDATED",
                recorded_by="alice",
            )


def test_registry_rejects_synthetic_validation_evidence(tmp_path):
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("synthetic-evidence")
        evidence = registry.record_run(
            experiment,
            config={"evidence": True},
            metrics={"sharpe": 1.0},
            dataset=_synthetic_dataset(),
            status="COMPLETED",
            recorded_by="validation-harness",
        )
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_real_dataset(),
                status="VALIDATED",
                recorded_by="alice",
            )


def test_legacy_synthetic_validated_run_cannot_be_promoted(tmp_path):
    """Historical rows are preserved but fail closed at promotion."""
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("legacy-synthetic")
        evidence = registry.record_run(
            experiment,
            config={"evidence": True},
            metrics={"sharpe": 1.0},
            dataset=_real_dataset(),
            status="COMPLETED",
            recorded_by="validation-harness",
        )
        run_id = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 1.0, **_validation(evidence)},
            dataset=_real_dataset(),
            status="VALIDATED",
            recorded_by="alice",
        )
        # Simulate a pre-APEX-002 row whose dataset was synthetic.
        registry._conn.execute(
            "UPDATE runs SET dataset_json = ? WHERE run_id = ?",
            (json.dumps(_synthetic_dataset()), run_id),
        )
        registry._conn.commit()
        with pytest.raises(InvalidPromotion):
            registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        # Preserved, not retroactively certified or rewritten.
        assert registry.get_run(run_id).status == "VALIDATED"
        assert registry.is_promoted(run_id) is False


def test_contradictory_synthetic_provenance_fails_closed():
    from apex.tournament.pipeline import _lifecycle_decision

    decision = _lifecycle_decision(
        validation_passed=True,
        source_type="local_file",
        synthetic=True,
        config={
            "allow_paper_trading": True,
            "approve_for_review": True,
            "approved_by": "owner",
            "approval_ref": "AUTH-TEST",
        },
    )
    assert decision["lifecycle"] == "CONDITIONALLY_ACCEPTED"
    assert decision["paper_trading_eligible"] is False


def test_resume_rejects_manifest_claiming_paper_trading(tmp_path):
    run_cycle(_config(tmp_path, "TEST-002-RESUME"))
    manifest_path = tmp_path / "reports" / "TEST-002-RESUME" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["candidates"][0]["lifecycle"] = "PAPER_TRADING"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    result = run_cycle(_config(tmp_path, "TEST-002-RESUME", resume=True))
    assert result.get("resumed") is not True
    assert all(
        c["lifecycle"] != "PAPER_TRADING" for c in result["candidates"]
    )


# --- APEX-002 adversarial-review correction (Finding 1) -------------------
# Explicit synthetic markers in non-canonical forms must fail closed at
# every registry gate: record, evidence, promote, and best_run.

_NONCANONICAL_SYNTHETIC_DATASETS = [
    {"source_type": "local_file", "source": "fixture.csv", "synthetic": "true"},
    {"source_type": "local_file", "source": "fixture.csv", "synthetic": 1},
    {"source_type": "local_file", "source": "fixture.csv", "synthetic": "yes"},
    {"source_type": "local_file", "source": "synthetic"},
    {
        "source_type": "local_file",
        "source": "fixture.csv",
        "provenance": {"source_type": "synthetic", "synthetic": True},
    },
    {
        "source_type": "local_file",
        "source": "fixture.csv",
        "dataset": {"source_type": "synthetic"},
    },
    {"source_type": "synthetic_data", "source": "fixture.csv"},
]


def _variant_dataset(variant, fingerprint):
    return {
        **variant,
        "fingerprint": fingerprint,
        "symbols": ["AAA/USD"],
        "timeframe": "1h",
        "rows": 100,
    }


def _registry_with_evidence(tmp_path, name):
    registry = ExperimentRegistry(tmp_path / "r.sqlite3")
    experiment = registry.ensure_experiment(name)
    evidence = registry.record_run(
        experiment,
        config={"evidence": True},
        metrics={"sharpe": 1.0},
        dataset=_real_dataset(),
        status="COMPLETED",
        recorded_by="validation-harness",
    )
    return registry, experiment, evidence


@pytest.mark.parametrize("variant", _NONCANONICAL_SYNTHETIC_DATASETS)
def test_noncanonical_synthetic_marker_rejected_at_record(tmp_path, variant):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "nc-record")
    with registry:
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_variant_dataset(variant, "nc-record-fp"),
                status="VALIDATED",
                recorded_by="alice",
            )


@pytest.mark.parametrize("variant", _NONCANONICAL_SYNTHETIC_DATASETS)
def test_noncanonical_synthetic_marker_rejected_as_evidence(tmp_path, variant):
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("nc-evidence")
        evidence = registry.record_run(
            experiment,
            config={"evidence": True},
            metrics={"sharpe": 1.0},
            dataset=_variant_dataset(variant, "nc-evidence-fp"),
            status="COMPLETED",
            recorded_by="validation-harness",
        )
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_real_dataset(),
                status="VALIDATED",
                recorded_by="alice",
            )


@pytest.mark.parametrize("variant", _NONCANONICAL_SYNTHETIC_DATASETS)
def test_noncanonical_synthetic_marker_rejected_at_promote_and_best_run(
    tmp_path, variant
):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "nc-promote")
    with registry:
        run_id = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 2.0, **_validation(evidence)},
            dataset=_real_dataset(),
            status="VALIDATED",
            recorded_by="alice",
        )
        # Simulate a legacy/tampered row carrying the non-canonical marker.
        registry._conn.execute(
            "UPDATE runs SET dataset_json = ? WHERE run_id = ?",
            (json.dumps(_variant_dataset(variant, "nc-promote-fp")), run_id),
        )
        registry._conn.commit()
        with pytest.raises(InvalidPromotion):
            registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        assert registry.is_promoted(run_id) is False
        assert registry.best_run(experiment) is None


@pytest.mark.parametrize("synthetic", ["true", 1, "yes"])
def test_lifecycle_truthy_synthetic_marker_fails_closed(synthetic):
    from apex.tournament.pipeline import _lifecycle_decision

    decision = _lifecycle_decision(
        validation_passed=True,
        source_type="local_file",
        synthetic=synthetic,
        config={
            "allow_paper_trading": True,
            "approve_for_review": True,
            "approved_by": "owner",
            "approval_ref": "AUTH-TEST",
        },
    )
    assert decision["lifecycle"] == "CONDITIONALLY_ACCEPTED"
    assert decision["paper_trading_eligible"] is False


@pytest.mark.parametrize("synthetic", [False, "false", 0, "no", None])
def test_legitimate_local_file_still_promotes_and_is_best(tmp_path, synthetic):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "legit")
    with registry:
        dataset = _real_dataset()
        if synthetic is not None:
            dataset["synthetic"] = synthetic
        run_id = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 1.5, **_validation(evidence)},
            dataset=dataset,
            status="VALIDATED",
            recorded_by="alice",
        )
        assert registry.best_run(experiment).run_id == run_id
        registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        assert registry.is_promoted(run_id) is True


# --- APEX-002 adversarial-review correction (Finding 2) -------------------
# Resume must refuse PAPER_TRADING claims in any normalized form, nested
# lifecycle fields, and paper_trading_eligible=true manifest claims.

_RESUME_TAMPER_CANDIDATES = [
    {"lifecycle": "paper_trading"},
    {"lifecycle": " PAPER_TRADING "},
    {"lifecycle": "APPROVED_FOR_REVIEW", "paper_trading_eligible": True},
    {"lifecycle": "APPROVED_FOR_REVIEW", "promotion": {"lifecycle": "PAPER_TRADING"}},
]


@pytest.mark.parametrize("candidate", _RESUME_TAMPER_CANDIDATES)
def test_resume_rejects_normalized_paper_trading_claims(tmp_path, candidate):
    from apex.tournament.pipeline import _verify_resume_bundle

    config = _default_config(_config(tmp_path, "TEST-002-RESUME-NC"))
    existing = {
        "status": "COMPLETED",
        "cycle_id": "TEST-002-RESUME-NC",
        "config": config,
        "candidates": [candidate],
    }
    reason = _verify_resume_bundle(
        tmp_path, existing, "TEST-002-RESUME-NC", config
    )
    assert reason is not None
    assert "PAPER_TRADING" in reason


# --- Owner refinement: conflicting / malformed / unknown provenance ------
# Unknown or ambiguous provenance fails closed at record, evidence,
# promote, and best_run. Ordinary COMPLETED recording is preserved.

_INELIGIBLE_PROVENANCE_DATASETS = [
    # Conflicting declarations.
    {"source_type": "local_file", "synthetic": False, "source": "synthetic:seed=1"},
    {"source_type": "local_file", "provenance": {"source_type": "exchange"}},
    {"source_type": "local_file", "synthetic": False, "provenance": {"synthetic": True}},
    {"source_type": "local_file", "dataset": {"synthetic": "yes"}},
    # Malformed declarations.
    {"source_type": 123, "source": "fixture.csv"},
    {"source_type": "local_file", "provenance": 123},
    {"source_type": "local_file", "provenance": ["synthetic"]},
    {"source_type": "local_file", "sources": ["fixture.csv", "synthetic"]},
    {"source_type": "local_file", "synthetic": {"declared": True}},
    {"provenance": "fixture.csv"},
    {"source": 123},
    # Unknown provenance.
    {"source_type": "mystery", "source": "fixture.csv"},
    {"source_type": "", "source": "fixture.csv"},
    {"source": "mixed"},
    {},
]


@pytest.mark.parametrize("variant", _INELIGIBLE_PROVENANCE_DATASETS)
def test_ineligible_provenance_rejected_at_record(tmp_path, variant):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "inel-record")
    with registry:
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_variant_dataset(variant, "inel-record-fp"),
                status="VALIDATED",
                recorded_by="alice",
            )


@pytest.mark.parametrize("variant", _INELIGIBLE_PROVENANCE_DATASETS)
def test_ineligible_provenance_rejected_as_evidence(tmp_path, variant):
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("inel-evidence")
        evidence = registry.record_run(
            experiment,
            config={"evidence": True},
            metrics={"sharpe": 1.0},
            dataset=_variant_dataset(variant, "inel-evidence-fp"),
            status="COMPLETED",
            recorded_by="validation-harness",
        )
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_real_dataset(),
                status="VALIDATED",
                recorded_by="alice",
            )


@pytest.mark.parametrize("variant", _INELIGIBLE_PROVENANCE_DATASETS)
def test_ineligible_provenance_rejected_at_promote_and_best_run(tmp_path, variant):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "inel-promote")
    with registry:
        run_id = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 2.0, **_validation(evidence)},
            dataset=_real_dataset(),
            status="VALIDATED",
            recorded_by="alice",
        )
        registry._conn.execute(
            "UPDATE runs SET dataset_json = ? WHERE run_id = ?",
            (json.dumps(_variant_dataset(variant, "inel-promote-fp")), run_id),
        )
        registry._conn.commit()
        with pytest.raises(InvalidPromotion):
            registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        assert registry.is_promoted(run_id) is False
        assert registry.best_run(experiment) is None


@pytest.mark.parametrize(
    "dataset",
    [
        # Structured panel provenance with a specific declared source.
        {"source": "binanceus.public", "symbols": ["AAA/USD"], "rows": 100},
        {"source_type": "exchange", "source": "binanceus.public"},
        {"source_type": "local_file", "source": "fixture.csv", "synthetic": False},
    ],
)
def test_declared_real_provenance_still_promotes(tmp_path, dataset):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "declared")
    with registry:
        run_id = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 1.5, **_validation(evidence)},
            dataset=_variant_dataset(dataset, "declared-fp"),
            status="VALIDATED",
            recorded_by="alice",
        )
        assert registry.best_run(experiment).run_id == run_id
        registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        assert registry.is_promoted(run_id) is True


# --- APEX-002 re-review correction (Findings 1R/2R) ----------------------
# Principled normalization: NFKC + accent folding + zero-width removal +
# camelCase key splitting, applied to keys AND values; every string value
# outside the free-text allowlist (notes/description) is scanned for a
# synthetic indication; a synthetic-key value that is not an explicit
# false form (including empty containers) fails closed.

_REREVIEW_SYNTHETIC_DATASETS = [
    # camelCase synthetic keys.
    {"source_type": "local_file", "source": "fixture.csv", "isSynthetic": True},
    {"source_type": "local_file", "source": "fixture.csv", "syntheticFlag": True},
    {"source_type": "local_file", "source": "fixture.csv", "isSyntheticData": "yes"},
    # Explicit provenance semantics under non-canonical keys.
    {"source_type": "local_file", "source": "fixture.csv", "data_origin": "synthetic"},
    {"source_type": "local_file", "source": "fixture.csv", "provenance_type": "synthetic"},
    {"source_type": "local_file", "source": "fixture.csv", "origin_type": "synthetic"},
    {"source_type": "local_file", "source": "fixture.csv", "kind": "synthetic"},
    {"source_type": "local_file", "source": "fixture.csv", "generator": "synthetic"},
    {"source_type": "local_file", "source": "fixture.csv", "data_kind": "synthetic_data"},
    {"source_type": "local_file", "source": "fixture.csv", "dataOrigin": "synthetic"},
    {"source_type": "local_file", "source": "fixture.csv", "provenanceType": "syntheticData"},
    # Synthetic indication under an arbitrary key.
    {"source_type": "local_file", "source": "fixture.csv", "venue": "synthetic"},
    {"source_type": "local_file", "source": "fixture.csv", "feed_name": "synthetic-feed"},
    {"source_type": "local_file", "source": "fixture.csv", "path": "/data/synthetic.csv"},
    # Concatenated token, including structured source+fingerprint form.
    {"source_type": "local_file", "source": "syntheticdata"},
    {"source": "syntheticdata"},
    # Empty-container / empty-string synthetic markers are malformed.
    {"source_type": "local_file", "source": "fixture.csv", "synthetic": []},
    {"source_type": "local_file", "source": "fixture.csv", "synthetic": {}},
    {"source_type": "local_file", "source": "fixture.csv", "synthetic": ""},
    {"source_type": "local_file", "source": "fixture.csv", "isSynthetic": []},
    # Unicode forms: accents, fullwidth, zero-width inside the token.
    {"source_type": "local_file", "source": "fixture.csv", "synthétic": True},
    {"source_type": "local_file", "source": "fixture.csv", "ｓynthetic": True},
    {"source_type": "local_file", "source": "synthétic"},
    {"source_type": "local_file", "source": "synthetic\u200bdata"},
    {"source_type": "local_file", "source": "fixture.csv", "data_origin": "synthétic"},
    # Free-text exemption is for strings only; structured notes scan.
    {"source_type": "local_file", "source": "fixture.csv", "notes": {"synthetic": True}},
    # Substring decision: any "synthetic" substring outside free text
    # fails closed, even inside an unrelated word or filename.
    {"source_type": "local_file", "source": "photosynthetic.csv"},
    {"source_type": "local_file", "source": "fixture.csv", "venue": "nonsynthetic"},
]


@pytest.mark.parametrize("variant", _REREVIEW_SYNTHETIC_DATASETS)
def test_rereview_synthetic_marker_rejected_at_record(tmp_path, variant):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr-record")
    with registry:
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_variant_dataset(variant, "rr-record-fp"),
                status="VALIDATED",
                recorded_by="alice",
            )


@pytest.mark.parametrize("variant", _REREVIEW_SYNTHETIC_DATASETS)
def test_rereview_synthetic_marker_rejected_as_evidence(tmp_path, variant):
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("rr-evidence")
        evidence = registry.record_run(
            experiment,
            config={"evidence": True},
            metrics={"sharpe": 1.0},
            dataset=_variant_dataset(variant, "rr-evidence-fp"),
            status="COMPLETED",
            recorded_by="validation-harness",
        )
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_real_dataset(),
                status="VALIDATED",
                recorded_by="alice",
            )


@pytest.mark.parametrize("variant", _REREVIEW_SYNTHETIC_DATASETS)
def test_rereview_synthetic_marker_rejected_at_promote_and_best_run(
    tmp_path, variant
):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr-promote")
    with registry:
        run_id = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 2.0, **_validation(evidence)},
            dataset=_real_dataset(),
            status="VALIDATED",
            recorded_by="alice",
        )
        registry._conn.execute(
            "UPDATE runs SET dataset_json = ? WHERE run_id = ?",
            (json.dumps(_variant_dataset(variant, "rr-promote-fp")), run_id),
        )
        registry._conn.commit()
        with pytest.raises(InvalidPromotion):
            registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        assert registry.is_promoted(run_id) is False
        assert registry.best_run(experiment) is None


@pytest.mark.parametrize("variant", _REREVIEW_SYNTHETIC_DATASETS)
def test_rereview_synthetic_marker_caps_lifecycle(variant):
    from apex.registry import _is_synthetic_dataset
    from apex.tournament.pipeline import _lifecycle_decision

    assert _is_synthetic_dataset(_variant_dataset(variant, "rr-lifecycle-fp"))
    decision = _lifecycle_decision(
        validation_passed=True,
        source_type="local_file",
        synthetic=_is_synthetic_dataset(_variant_dataset(variant, "rr-lc-fp")),
        config={
            "allow_paper_trading": True,
            "approve_for_review": True,
            "approved_by": "owner",
            "approval_ref": "AUTH-TEST",
        },
    )
    assert decision["lifecycle"] == "CONDITIONALLY_ACCEPTED"
    assert decision["paper_trading_eligible"] is False


@pytest.mark.parametrize(
    "dataset",
    [
        # Free-text allowlist: notes/description strings may mention it.
        {
            "source_type": "local_file",
            "source": "fixture.csv",
            "notes": "compared against a synthetic baseline",
            "description": "not synthetic data; real fixture",
        },
        # Explicit false forms under camelCase keys remain legitimate.
        {"source_type": "local_file", "source": "fixture.csv", "isSynthetic": False},
        {"source_type": "local_file", "source": "fixture.csv", "syntheticFlag": "false"},
        # Declared real provenance under the newly scanned keys.
        {"source_type": "local_file", "source": "fixture.csv", "data_origin": "exchange"},
        {"source_type": "exchange", "source": "binanceus.public", "kind": "market_data"},
        {"source": "binanceus.public", "generator": "exchange-feed"},
    ],
)
def test_rereview_legitimate_provenance_still_promotes(tmp_path, dataset):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr-legit")
    with registry:
        run_id = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 1.5, **_validation(evidence)},
            dataset=_variant_dataset(dataset, "rr-legit-fp"),
            status="VALIDATED",
            recorded_by="alice",
        )
        assert registry.best_run(experiment).run_id == run_id
        registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        assert registry.is_promoted(run_id) is True


_REREVIEW_RESUME_TAMPER_CANDIDATES = [
    {"lifecycle": "paper-trading"},
    {"lifecycle": "paper trading"},
    {"lifecycle": "PAPER_TRADING\u200b"},
    {"lifecycle": "ＰＡＰＥＲ＿ＴＲＡＤＩＮＧ"},
    {"lifecycle": "paperTrading"},
    {"life_cycle": "PAPER_TRADING"},
    {"lifeCycle": "paper-trading"},
    {"paperTradingEligible": True},
    {"paper-trading-eligible": "yes"},
    {"status": "PAPER_TRADING"},
    {"status": "paper trading"},
    {"paperTrading": True},
    {"promotion": {"status": "paper-trading"}},
]


@pytest.mark.parametrize("candidate", _REREVIEW_RESUME_TAMPER_CANDIDATES)
def test_rereview_resume_rejects_normalized_paper_claims(tmp_path, candidate):
    from apex.tournament.pipeline import _verify_resume_bundle

    config = _default_config(_config(tmp_path, "TEST-002-RESUME-RR"))
    existing = {
        "status": "COMPLETED",
        "cycle_id": "TEST-002-RESUME-RR",
        "config": config,
        "candidates": [candidate],
    }
    reason = _verify_resume_bundle(tmp_path, existing, "TEST-002-RESUME-RR", config)
    assert reason is not None
    assert "PAPER_TRADING" in reason


def test_rereview_resume_legitimate_candidate_not_a_paper_claim(tmp_path):
    from apex.tournament.pipeline import _verify_resume_bundle

    config = _default_config(_config(tmp_path, "TEST-002-RESUME-LEGIT"))
    existing = {
        "status": "COMPLETED",
        "cycle_id": "TEST-002-RESUME-LEGIT",
        "config": config,
        "candidates": [
            {
                "lifecycle": "APPROVED_FOR_REVIEW",
                "status": "COMPLETED",
                "paperTradingEligible": False,
                "paper_trading_eligible": False,
                "lifecycle_cap_reason": "PAPER_TRADING requires registry promotion",
            }
        ],
    }
    reason = _verify_resume_bundle(
        tmp_path, existing, "TEST-002-RESUME-LEGIT", config
    )
    # Missing evidence files may refuse resume, but not as a paper claim.
    assert reason is None or "claims PAPER_TRADING" not in reason


# --- APEX-002 re-review #3 correction (Findings 1S/2S/3S) ----------------
# 1S: a recognized source_type must not short-circuit ambiguous,
# conflicting, or duplicate-normalized-key source declarations.
# 2S: homoglyph (confusable) synthetic markers fail closed.
# 3S: resume claim keys/values normalize under the same contract.

_REREVIEW3_INELIGIBLE_DATASETS = [
    # Ambiguous source/origin alongside recognized source_type.
    {"source_type": "local_file", "source": "mixed"},
    {"source_type": "local_file", "source": "unknown"},
    {"source_type": "local_file", "source": ""},
    {"source_type": "local_file", "source": "none"},
    {"source_type": "local_file", "source": "fixture.csv", "origin": "mixed"},
    {"source_type": "local_file", "provenance": {"source": "unknown"}},
    {"source_type": "local_file", "provenance": {"origin": "mixed"}},
    {"source_type": "exchange", "source": "mixed"},
    # Distinct source/origin declarations conflict.
    {"source_type": "local_file", "source": "fixture.csv", "origin": "exchange-feed"},
    {
        "source_type": "local_file",
        "source": "fixture.csv",
        "provenance": {"source": "other.csv"},
    },
    {"source_type": "local_file", "sources": ["a.csv", "b.csv"]},
    {"source_type": "local_file", "sources": ["mixed"]},
    {
        "source_type": "local_file",
        "source": "fixture.csv",
        "sources": ["other.csv"],
    },
    # Duplicate normalized keys, both insertion orders.
    {"source_type": "local_file", "source": "mixed", "Source": "exchange"},
    {"source_type": "local_file", "Source": "exchange", "source": "mixed"},
    {"source_type": "local_file", "source": "fixture.csv", "SOURCE": "other.csv"},
    {"source_type": "local_file", "SOURCE": "other.csv", "source": "fixture.csv"},
    {"source_type": "local_file", "fingerprint": "a", "Fingerprint": "b"},
    # Homoglyph synthetic markers (Cyrillic/Greek confusables).
    {"source_type": "local_file", "source": "fixture.csv", "\u0455ynthetic": True},
    {"source_type": "local_file", "source": "fixture.csv", "synth\u0435tic": True},
    {
        "source_type": "local_file",
        "source": "fixture.csv",
        "\u0455ynth\u0435ti\u0441": True,
    },
    {"source_type": "local_file", "source": "fixture.csv", "data_origin": "\u0455ynthetic"},
    {"source_type": "local_file", "source": "\u0455ynthetic"},
    {
        "source_type": "local_file",
        "source": "fixture.csv",
        "synthetic": False,
        "\u0455ynthetic": True,
    },
    {"source_type": "local_file", "source": "fixture.csv", "is\u0455ynthetic": True},
    {"source_type": "local_file", "source": "fixture.csv", "\u0455yntheticFlag": "yes"},
    {"source_type": "local_file", "source": "fixture.csv", "kind": "syntheti\u0441"},
]


@pytest.mark.parametrize("variant", _REREVIEW3_INELIGIBLE_DATASETS)
def test_rereview3_ineligible_rejected_at_record(tmp_path, variant):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr3-record")
    with registry:
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_variant_dataset(variant, "rr3-record-fp"),
                status="VALIDATED",
                recorded_by="alice",
            )


@pytest.mark.parametrize("variant", _REREVIEW3_INELIGIBLE_DATASETS)
def test_rereview3_ineligible_rejected_as_evidence(tmp_path, variant):
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("rr3-evidence")
        evidence = registry.record_run(
            experiment,
            config={"evidence": True},
            metrics={"sharpe": 1.0},
            dataset=_variant_dataset(variant, "rr3-evidence-fp"),
            status="COMPLETED",
            recorded_by="validation-harness",
        )
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_real_dataset(),
                status="VALIDATED",
                recorded_by="alice",
            )


@pytest.mark.parametrize("variant", _REREVIEW3_INELIGIBLE_DATASETS)
def test_rereview3_ineligible_rejected_at_promote_and_best_run(tmp_path, variant):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr3-promote")
    with registry:
        run_id = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 2.0, **_validation(evidence)},
            dataset=_real_dataset(),
            status="VALIDATED",
            recorded_by="alice",
        )
        registry._conn.execute(
            "UPDATE runs SET dataset_json = ? WHERE run_id = ?",
            (json.dumps(_variant_dataset(variant, "rr3-promote-fp")), run_id),
        )
        registry._conn.commit()
        with pytest.raises(InvalidPromotion):
            registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        assert registry.is_promoted(run_id) is False
        assert registry.best_run(experiment) is None


@pytest.mark.parametrize("variant", _REREVIEW3_INELIGIBLE_DATASETS)
def test_rereview3_ineligible_caps_lifecycle_order_independent(variant):
    from apex.registry import _provenance_decision
    from apex.tournament.pipeline import _lifecycle_decision

    dataset = _variant_dataset(variant, "rr3-lifecycle-fp")
    # Decision is identical before and after a JSON round-trip with
    # sorted keys (serialization must not flip the verdict).
    round_tripped = json.loads(json.dumps(dataset, sort_keys=True))
    assert _provenance_decision(dataset).eligible is False
    assert _provenance_decision(round_tripped).eligible is False
    decision = _lifecycle_decision(
        validation_passed=True,
        source_type="local_file",
        synthetic=not _provenance_decision(dataset).eligible,
        config={
            "allow_paper_trading": True,
            "approve_for_review": True,
            "approved_by": "owner",
            "approval_ref": "AUTH-TEST",
        },
    )
    assert decision["lifecycle"] == "CONDITIONALLY_ACCEPTED"
    assert decision["paper_trading_eligible"] is False


def test_rereview3_mixed_source_panel_provenance_caps_lifecycle():
    from apex.registry import _provenance_decision

    # build_panel provenance for multi-source bars, relabeled local_file.
    provenance = {
        "source_type": "local_file",
        "source": "mixed",
        "fingerprint": "panel-fp",
        "symbols": ["AAA/USD"],
        "rows": 100,
    }
    assert _provenance_decision(provenance).eligible is False


def test_rereview3_mixed_source_file_panel_is_ineligible(tmp_path):
    from apex.registry import _provenance_decision

    csv_path = tmp_path / "bars.csv"
    rows = ["timestamp,symbol,timeframe,open,high,low,close,volume,source"]
    for i in range(4):
        source = "exchange" if i % 2 == 0 else "synthetic"
        rows.append(
            f"{1704067200000 + i * 3600000},AAA/USD,1h,100,101,99,100.5,10,{source}"
        )
    csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    panel = load_panel({"data_path": str(csv_path)})
    assert _provenance_decision(panel.provenance).eligible is False


@pytest.mark.parametrize(
    "dataset",
    [
        # Duplicate normalized keys that agree are not a conflict.
        {"source_type": "local_file", "source": "fixture.csv", "Source": "fixture.csv"},
        {"source_type": "local_file", "source": "fixture.csv", "origin": "fixture.csv"},
        {"source_type": "local_file", "sources": ["fixture.csv"]},
        {
            "source_type": "local_file",
            "source": "fixture.csv",
            "sources": ["fixture.csv"],
        },
        # Free-text homoglyph mention remains exempt (string allowlist).
        {
            "source_type": "local_file",
            "source": "fixture.csv",
            "notes": "compared to a \u0455ynthetic baseline",
        },
    ],
)
def test_rereview3_legitimate_provenance_still_promotes(tmp_path, dataset):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr3-legit")
    with registry:
        run_id = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 1.5, **_validation(evidence)},
            dataset=_variant_dataset(dataset, "rr3-legit-fp"),
            status="VALIDATED",
            recorded_by="alice",
        )
        assert registry.best_run(experiment).run_id == run_id
        registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        assert registry.is_promoted(run_id) is True


_REREVIEW3_RESUME_TAMPER_CANDIDATES = [
    {"eligibleForPaperTrading": True},
    {"eligible_for_paper_trading": "yes"},
    {"canPaperTrade": True},
    {"readyForPaperTrading": True},
    {"promotion": {"to": "paper_trading"}},
    {"promotion": {"target": "PAPER_TRADING"}},
    {"promotion": "paper_trading"},
    {"lifecycle": ["paper_trading"]},
    {"lifecycle": {"paper_trading"}},
    {"status": ["APPROVED_FOR_REVIEW", "paper-trading"]},
    {"status": "p\u0430per_trading"},
    {"lifecycle": "\u0440aper_trading"},
    {"paper_trading_eligible": {True}},
]


@pytest.mark.parametrize("candidate", _REREVIEW3_RESUME_TAMPER_CANDIDATES)
def test_rereview3_resume_rejects_paper_claim_variants(tmp_path, candidate):
    from apex.tournament.pipeline import _verify_resume_bundle

    config = _default_config(_config(tmp_path, "TEST-002-RESUME-RR3"))
    existing = {
        "status": "COMPLETED",
        "cycle_id": "TEST-002-RESUME-RR3",
        "config": config,
        "candidates": [candidate],
    }
    reason = _verify_resume_bundle(tmp_path, existing, "TEST-002-RESUME-RR3", config)
    assert reason is not None
    assert "PAPER_TRADING" in reason


def test_rereview3_resume_legitimate_candidate_not_a_paper_claim(tmp_path):
    from apex.tournament.pipeline import _verify_resume_bundle

    config = _default_config(_config(tmp_path, "TEST-002-RESUME-RR3-LEGIT"))
    existing = {
        "status": "COMPLETED",
        "cycle_id": "TEST-002-RESUME-RR3-LEGIT",
        "config": config,
        "candidates": [
            {
                "lifecycle": "APPROVED_FOR_REVIEW",
                "status": "COMPLETED",
                "eligibleForPaperTrading": False,
                "canPaperTrade": False,
                "promotion_requirements": [
                    "paper-trading status may only be assigned after "
                    "registry promotion; the tournament itself never "
                    "assigns PAPER_TRADING"
                ],
                "lifecycle_cap_reason": "PAPER_TRADING requires registry promotion",
            }
        ],
    }
    reason = _verify_resume_bundle(
        tmp_path, existing, "TEST-002-RESUME-RR3-LEGIT", config
    )
    assert reason is None or "claims PAPER_TRADING" not in reason


def test_rereview3_sourceless_file_panel_remains_eligible(tmp_path):
    from apex.registry import _provenance_decision

    csv_path = tmp_path / "bars.csv"
    rows = ["timestamp,symbol,timeframe,open,high,low,close,volume"]
    for i in range(4):
        rows.append(f"{1704067200000 + i * 3600000},AAA/USD,1h,100,101,99,100.5,10")
    csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    panel = load_panel({"data_path": str(csv_path)})
    assert _provenance_decision(panel.provenance).eligible is True
