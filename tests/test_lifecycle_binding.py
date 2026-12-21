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
        # A variant that declares its own fingerprint keeps it: identity
        # agreement tests (rr6) depend on the exact top-level value.
        "fingerprint": variant.get("fingerprint", fingerprint),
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


# --- APEX-002 re-review #4 correction (Findings 1T/2T/3T) -----------------
# Endgame principle: whitelist eligibility. Promotion-eligible provenance
# must match a recognized schema (explicit allowlist of structured keys
# and value shapes inventoried from in-repo producers); any structured
# key outside the allowlist, any mixed/unknown/synthetic token in a
# string value outside free text, and any non-ASCII key or non-ASCII
# value outside path-like/free-text fields is ineligible. Ordinary
# COMPLETED recording is preserved.

_REREVIEW4_DECLARATION_KEYS = [
    "data_origin", "provenance_type", "origin_type", "kind", "generator",
    "provider", "feed", "vendor", "channel", "dataset_source",
    "source_name", "origin_source", "origin_kind", "feed_type",
]

_REREVIEW4_INELIGIBLE_DATASETS = (
    [
        {"source_type": "local_file", "source": "fixture.csv", key: value}
        for key in _REREVIEW4_DECLARATION_KEYS
        for value in ("mixed", "unknown")
    ]
    + [
        # Concatenated declaration keys are outside the allowlist.
        {"source_type": "local_file", "source": "fixture.csv", "sourcetype": "csv"},
        {"source_type": "local_file", "source": "fixture.csv", "datasource": "mixed"},
        {"source_type": "local_file", "source": "fixture.csv", "sourceorigin": "unknown"},
        # Nested / list-nested other-name declarations.
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": {"data_origin": "mixed"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "sources": [{"data_origin": "mixed"}]},
        # Duplicate normalized other-name keys with differing values.
        {"source_type": "local_file", "source": "fixture.csv",
         "data_origin": "exchange", "DataOrigin": "local_file"},
        {"source_type": "local_file", "source": "fixture.csv",
         "provider": "binance", "Provider": "coinbase"},
        # Ambiguous token forms under the canonical key.
        {"source_type": "local_file", "source": "mixed_sources"},
        {"source_type": "local_file", "source": "unknown-origin"},
        {"source_type": "local_file", "source": "mixed/unknown"},
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": {"source": "mixed_sources"}},
        # Structured keys outside the allowlist, any depth.
        {"source_type": "local_file", "source": "fixture.csv",
         "collector": "binance"},
        {"source_type": "local_file", "source": "fixture.csv",
         "custom_field": 123},
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": {"vendor_id": "x"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": {"nested": {"source_type": "local_file"}}},
        # Wrong value shapes for allowlisted keys.
        {"source_type": "local_file", "source": "fixture.csv", "aligned_rows": "100"},
        {"source_type": "local_file", "source": "fixture.csv",
         "symbol": 123},
        {"source_type": "local_file", "source": "fixture.csv", "alignment": 123},
        {"source_type": "local_file", "source": "fixture.csv",
         "rows_by_symbol": {"AAA/USD": "100"}},
    ]
    + [
        # 2T: confusables beyond the prior subset, as key and as value.
        {"source_type": "local_file", "source": "fixture.csv", variant: True}
        for variant in (
            "synth\u0259tic", "synthet\u0131c", "syntheti\u03f2",
            "s\u04efthetic", "sy\u014bthetic", "syn\u0167hetic",
            "syn\u0127etic", "\u057dynthetic",
        )
    ]
    + [
        {"source_type": "local_file", "source": "fixture.csv",
         "data_origin": variant}
        for variant in (
            "synth\u0259tic", "synthet\u0131c", "syntheti\u03f2",
            "s\u04efthetic", "sy\u014bthetic", "syn\u0167hetic",
            "syn\u0127etic", "\u057dynthetic",
        )
    ]
    + [
        # Non-ASCII keys / values outside path-like and free-text fields.
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": {"\u00fcber": "x"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "venue": "binance\u00fc"},
        {"source_type": "local_file", "source": "fixture.csv",
         "alignment": "intersection\u00fc"},
        {"source_type": "local_file", "source": "fixture.csv",
         "symbol": "AAA\u00fc/USD"},
    ]
)


@pytest.mark.parametrize("variant", _REREVIEW4_INELIGIBLE_DATASETS)
def test_rereview4_ineligible_rejected_at_record(tmp_path, variant):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr4-record")
    with registry:
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_variant_dataset(variant, "rr4-record-fp"),
                status="VALIDATED", recorded_by="alice",
            )


@pytest.mark.parametrize("variant", _REREVIEW4_INELIGIBLE_DATASETS)
def test_rereview4_ineligible_rejected_as_evidence(tmp_path, variant):
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("rr4-evidence")
        evidence = registry.record_run(
            experiment, config={"evidence": True}, metrics={"sharpe": 1.0},
            dataset=_variant_dataset(variant, "rr4-evidence-fp"),
            status="COMPLETED", recorded_by="validation-harness",
        )
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_real_dataset(), status="VALIDATED",
                recorded_by="alice",
            )


@pytest.mark.parametrize("variant", _REREVIEW4_INELIGIBLE_DATASETS)
def test_rereview4_ineligible_rejected_at_promote_and_best_run(tmp_path, variant):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr4-promote")
    with registry:
        run_id = registry.record_run(
            experiment, config={"x": 1},
            metrics={"sharpe": 2.0, **_validation(evidence)},
            dataset=_real_dataset(), status="VALIDATED", recorded_by="alice",
        )
        registry._conn.execute(
            "UPDATE runs SET dataset_json = ? WHERE run_id = ?",
            (json.dumps(_variant_dataset(variant, "rr4-promote-fp")), run_id),
        )
        registry._conn.commit()
        with pytest.raises(InvalidPromotion):
            registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        assert registry.is_promoted(run_id) is False
        assert registry.best_run(experiment) is None


@pytest.mark.parametrize("variant", _REREVIEW4_INELIGIBLE_DATASETS)
def test_rereview4_ineligible_caps_lifecycle_order_independent(variant):
    from apex.registry import _provenance_decision
    from apex.tournament.pipeline import _lifecycle_decision

    dataset = _variant_dataset(variant, "rr4-lifecycle-fp")
    round_tripped = json.loads(json.dumps(dataset, sort_keys=True))
    assert _provenance_decision(dataset).eligible is False
    assert _provenance_decision(round_tripped).eligible is False
    decision = _lifecycle_decision(
        validation_passed=True, source_type="local_file",
        synthetic=not _provenance_decision(dataset).eligible,
        config={"allow_paper_trading": True, "approve_for_review": True,
                "approved_by": "owner", "approval_ref": "AUTH-TEST"},
    )
    assert decision["lifecycle"] == "CONDITIONALLY_ACCEPTED"
    assert decision["paper_trading_eligible"] is False


@pytest.mark.parametrize(
    "dataset",
    [
        # build_panel provenance shape (backtest/panel.py).
        {"source": "binanceus.public", "symbols": ["AAA/USD"], "rows": 100,
         "rows_by_symbol": {"AAA/USD": 100}, "aligned_rows": 100,
         "timeframe": "1h", "start_ms": 1704067200000,
         "end_ms": 1704070800000, "fingerprint": "sha256:abc",
         "alignment": "intersection", "dropped_rows": {"AAA/USD": 0}},
        # load_panel local_file merged shape (tournament/research.py).
        {"source_type": "local_file", "source": "data/bars.csv",
         "path": "data/bars.csv", "source_sha256": "abc123", "rows": 100,
         "symbols": ["AAA/USD"], "timeframe": "1h",
         "rows_by_symbol": {"AAA/USD": 100}, "aligned_rows": 100,
         "start_ms": 1704067200000, "end_ms": 1704070800000,
         "alignment": "intersection", "dropped_rows": {"AAA/USD": 0}},
        # CLI _dataset_from_report shape (cli.py).
        {"source": "exchange", "symbol": "AAA/USD", "timeframe": "1h",
         "start_ms": 1704067200000, "end_ms": 1704070800000, "rows": 100,
         "first_timestamp": "2024-01-01T00:00:00Z",
         "last_timestamp": "2024-01-01T01:00:00Z",
         "store_path": "data/apex.sqlite3"},
        # Prior legitimate declaration-extra shapes remain eligible.
        {"source_type": "local_file", "source": "fixture.csv",
         "data_origin": "exchange"},
        {"source_type": "exchange", "source": "binanceus.public",
         "kind": "market_data"},
        {"source": "binanceus.public", "generator": "exchange-feed"},
        # Unicode in path-like fields and free text remains legitimate.
        {"source_type": "local_file", "source": "data/b\u00e4rs.csv",
         "path": "data/b\u00e4rs.csv",
         "notes": "caf\u00e9 fixture, compared to synthetic baseline"},
    ],
)
def test_rereview4_legitimate_in_repo_shapes_still_promote(tmp_path, dataset):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr4-legit")
    with registry:
        run_id = registry.record_run(
            experiment, config={"x": 1},
            metrics={"sharpe": 1.5, **_validation(evidence)},
            dataset=_variant_dataset(dataset, "rr4-legit-fp"),
            status="VALIDATED", recorded_by="alice",
        )
        assert registry.best_run(experiment).run_id == run_id
        registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        assert registry.is_promoted(run_id) is True


_REREVIEW4_RESUME_TAMPER_CANDIDATES = [
    {"promotion_status": "paper_trading"},
    {"lifecycle_status": "paper_trading"},
    {"current_status": "paper_trading"},
    {"target_status": "paper_trading"},
    {"stage": "paper_trading"},
    {"promotion": {"next": "paper_trading"}},
    {"status": {"value": "paper_trading"}},
    {"p\u0259per_trading_eligible": True},
    {"next_stage": "paper_trading"},
    {"promotion_target": "paper_trading"},
    {"lifecycle": "paper_trading_pending"},
    {"stage": "PAPER-TRADING"},
]


@pytest.mark.parametrize("candidate", _REREVIEW4_RESUME_TAMPER_CANDIDATES)
def test_rereview4_resume_rejects_paper_claim_variants(tmp_path, candidate):
    from apex.tournament.pipeline import _verify_resume_bundle

    config = _default_config(_config(tmp_path, "TEST-002-RESUME-RR4"))
    existing = {
        "status": "COMPLETED",
        "cycle_id": "TEST-002-RESUME-RR4",
        "config": config,
        "candidates": [candidate],
    }
    reason = _verify_resume_bundle(tmp_path, existing, "TEST-002-RESUME-RR4", config)
    assert reason is not None
    assert "PAPER_TRADING" in reason


def test_rereview4_resume_legitimate_candidate_not_a_paper_claim(tmp_path):
    from apex.tournament.pipeline import _verify_resume_bundle

    config = _default_config(_config(tmp_path, "TEST-002-RESUME-RR4-LEGIT"))
    existing = {
        "status": "COMPLETED",
        "cycle_id": "TEST-002-RESUME-RR4-LEGIT",
        "config": config,
        "candidates": [
            {
                "lifecycle": "APPROVED_FOR_REVIEW",
                "status": "COMPLETED",
                "stage": "validation",
                "paper_trading_eligible": False,
                "lifecycle_cap_reason": "PAPER_TRADING requires registry promotion",
            }
        ],
    }
    reason = _verify_resume_bundle(
        tmp_path, existing, "TEST-002-RESUME-RR4-LEGIT", config
    )
    assert reason is None or "claims PAPER_TRADING" not in reason


# --- APEX-002 re-review #5 correction (Findings 1U/2U/3U) ----------------
# 1U: container (provenance/dataset) list items were unscanned bare
# scalars. 2U: declaration-extra values were not agreement-checked
# across nesting levels. 3U: synthetic synonyms in declaration fields
# (simulated/fake/artificial/...) qualified as real evidence.

_REREVIEW5_DECLARATION_KEYS = [
    "data_origin", "dataset_source", "source_name", "origin_source",
    "provider", "feed", "vendor", "channel", "generator", "venue",
]

_REREVIEW5_INELIGIBLE_DATASETS = (
    # 1U: bare scalar items in provenance/dataset containers, any form.
    [
        {"source_type": "local_file", "source": "fixture.csv", key: value}
        for key in ("provenance", "dataset")
        for value in (
            ["mixed"], ["unknown"], [123], [None], [True], [1.5],
            [["mixed"]], [{"provider": "binance"}, "mixed"],
            [{"source_type": "local_file"}, 123], ("mixed",),
            [{"provenance": ["mixed"]}], [{"dataset": [None]}],
        )
    ]
    # 1U generalized: bare scalars under free-text containers too.
    + [
        {"source_type": "local_file", "source": "fixture.csv", key: value}
        for key in ("notes", "description")
        for value in ([123], [None], [["mixed"]], [True])
    ]
    # 2U: declaration-extra conflicts across nesting, both orders.
    + [
        dataset
        for key in _REREVIEW5_DECLARATION_KEYS
        for dataset in (
            {"source_type": "local_file", "source": "fixture.csv",
             key: "binance", "provenance": {key: "coinbase"}},
            {"source_type": "local_file", "source": "fixture.csv",
             "provenance": {key: "coinbase"}, key: "binance"},
            {"source_type": "local_file", "source": "fixture.csv",
             key: "binance", "dataset": [{key: "coinbase"}]},
            {"source_type": "local_file", "source": "fixture.csv",
             key: "binance", "sources": [{key: "coinbase"}]},
        )
    ]
    # 2U generalized: other allowlisted scalar declarations conflict
    # across levels too (type keys, fingerprint, timeframe, rows).
    + [
        {"source_type": "local_file", "source": "fixture.csv",
         "kind": "market_data", "provenance": {"kind": "local_file"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": {"fingerprint": "different-fp"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": {"timeframe": "4h"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": {"rows": 200}},
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": {"path": "other.csv"}, "path": "fixture.csv"},
    ]
    # 3U: synthetic synonyms in declaration fields.
    + [
        {"source_type": "local_file", "source": "fixture.csv", key: value}
        for key in _REREVIEW5_DECLARATION_KEYS
        for value in (
            "simulated", "fake", "artificial", "mock", "fabricated",
            "dummy", "simulator", "simulation", "generated",
            "test-data", "testnet", "sandbox", "mock data",
            "simulateddata", "fake-feed",
        )
    ]
    + [
        {"source_type": "local_file", "source": "simulated.csv"},
        {"source_type": "local_file", "source": "fixture.csv",
         "origin": "fake"},
        {"source_type": "local_file", "sources": ["simulated"]},
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": {"generator": "simulated"}},
    ]
)


@pytest.mark.parametrize("variant", _REREVIEW5_INELIGIBLE_DATASETS)
def test_rereview5_ineligible_rejected_at_record(tmp_path, variant):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr5-record")
    with registry:
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_variant_dataset(variant, "rr5-record-fp"),
                status="VALIDATED", recorded_by="alice",
            )


@pytest.mark.parametrize("variant", _REREVIEW5_INELIGIBLE_DATASETS)
def test_rereview5_ineligible_rejected_as_evidence(tmp_path, variant):
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("rr5-evidence")
        evidence = registry.record_run(
            experiment, config={"evidence": True}, metrics={"sharpe": 1.0},
            dataset=_variant_dataset(variant, "rr5-evidence-fp"),
            status="COMPLETED", recorded_by="validation-harness",
        )
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_real_dataset(), status="VALIDATED",
                recorded_by="alice",
            )


@pytest.mark.parametrize("variant", _REREVIEW5_INELIGIBLE_DATASETS)
def test_rereview5_ineligible_rejected_at_promote_and_best_run(tmp_path, variant):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr5-promote")
    with registry:
        run_id = registry.record_run(
            experiment, config={"x": 1},
            metrics={"sharpe": 2.0, **_validation(evidence)},
            dataset=_real_dataset(), status="VALIDATED", recorded_by="alice",
        )
        registry._conn.execute(
            "UPDATE runs SET dataset_json = ? WHERE run_id = ?",
            (json.dumps(_variant_dataset(variant, "rr5-promote-fp")), run_id),
        )
        registry._conn.commit()
        with pytest.raises(InvalidPromotion):
            registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        assert registry.is_promoted(run_id) is False
        assert registry.best_run(experiment) is None


@pytest.mark.parametrize("variant", _REREVIEW5_INELIGIBLE_DATASETS)
def test_rereview5_ineligible_caps_lifecycle_order_independent(variant):
    from apex.registry import _provenance_decision
    from apex.tournament.pipeline import _lifecycle_decision

    dataset = _variant_dataset(variant, "rr5-lifecycle-fp")
    round_tripped = json.loads(json.dumps(dataset, sort_keys=True))
    assert _provenance_decision(dataset).eligible is False
    assert _provenance_decision(round_tripped).eligible is False
    decision = _lifecycle_decision(
        validation_passed=True, source_type="local_file",
        synthetic=not _provenance_decision(dataset).eligible,
        config={"allow_paper_trading": True, "approve_for_review": True,
                "approved_by": "owner", "approval_ref": "AUTH-TEST"},
    )
    assert decision["lifecycle"] == "CONDITIONALLY_ACCEPTED"
    assert decision["paper_trading_eligible"] is False


@pytest.mark.parametrize(
    "dataset",
    [
        # Container shapes that are not JSON-round-trippable are checked
        # at decision level: sets/frozensets/bytes anywhere outside a
        # marker are malformed, never silently unscanned.
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": {"mixed"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "dataset": frozenset({"unknown"})},
        {"source_type": "local_file", "source": "fixture.csv",
         "notes": {"simulated"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": [b"mixed"]},
        {"source_type": "local_file", "source": "fixture.csv",
         "notes": b"simulated"},
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": [(123,)]},
    ],
)
def test_rereview5_exotic_container_shapes_ineligible(dataset):
    from apex.registry import _provenance_decision

    assert _provenance_decision(dataset).eligible is False


@pytest.mark.parametrize(
    "dataset",
    [
        # List-of-mappings containers and agreeing cross-level
        # declarations remain eligible.
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": [{"provider": "binance"}]},
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": {"provider": "binance"}, "provider": "binance"},
        {"source_type": "local_file", "source": "fixture.csv",
         "dataset": [{"source_type": "local_file"}]},
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": []},
        {"source_type": "local_file", "source": "fixture.csv",
         "kind": "market_data", "provenance": {"kind": "market_data"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "generator": "exchange-feed", "provider": "binanceus",
         "feed": "live", "venue": "binanceus"},
        # Free text may mention synonyms without declaring them; a
        # path-like filename is a location, not a declaration.
        {"source_type": "local_file", "source": "fixture.csv",
         "path": "data/simulated.csv",
         "notes": "compared to a simulated, mock baseline"},
    ],
)
def test_rereview5_legitimate_shapes_still_promote(tmp_path, dataset):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr5-legit")
    with registry:
        run_id = registry.record_run(
            experiment, config={"x": 1},
            metrics={"sharpe": 1.5, **_validation(evidence)},
            dataset=_variant_dataset(dataset, "rr5-legit-fp"),
            status="VALIDATED", recorded_by="alice",
        )
        assert registry.best_run(experiment).run_id == run_id
        registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        assert registry.is_promoted(run_id) is True


# --- APEX-002 re-review #6 correction (Findings 1V/2V/3V) ----------------
# 1V: enumerated synonyms concatenated with a data/feed suffix
# (fakedata, mockdata, sandboxed...) escaped the whole-token scan and
# promoted. 2V: normalized cross-level agreement erased fingerprint/
# path identity (abc-def vs abc_def "agreed"). 3V: cyclic provenance
# crashed COMPLETED recording with RecursionError.

_REREVIEW6_CONCATENATED_SYNONYMS = (
    "fakedata", "mockdata", "dummydata", "generateddata",
    "sandboxdata", "fakefeed", "mockfeed", "sandboxed",
    "fakedataset", "dummydataset", "generateddataset",
    "sandboxdataset", "mockdataset",
)

_REREVIEW6_INELIGIBLE_DATASETS = (
    # 1V: concatenated enumerated synonyms in every declaration field.
    [
        {"source_type": "local_file", "source": "fixture.csv", key: value}
        for key in _REREVIEW5_DECLARATION_KEYS
        for value in _REREVIEW6_CONCATENATED_SYNONYMS
    ]
    + [
        {"source_type": "local_file", "source": value}
        for value in _REREVIEW6_CONCATENATED_SYNONYMS
    ]
    + [
        {"source_type": "local_file", "source": "fixture.csv",
         "origin": value}
        for value in _REREVIEW6_CONCATENATED_SYNONYMS
    ]
    + [
        {"source_type": "local_file", "sources": [value]}
        for value in _REREVIEW6_CONCATENATED_SYNONYMS
    ]
    + [
        {"source_type": "local_file", "source": "fixture.csv",
         "alignment": value}
        for value in _REREVIEW6_CONCATENATED_SYNONYMS
    ]
    + [
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": {"provider": "fakedata"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": {"generator": "mockdata"}},
        # Documented decision: mock is substring-scanned like every
        # other enumerated synonym, so "mockingbird" fails closed.
        {"source_type": "local_file", "source": "fixture.csv",
         "provider": "mockingbird"},
        {"source_type": "local_file", "source": "fixture.csv",
         "generator": "regenerated-feed"},
    ]
    # 2V: identity-bearing fields must agree exactly across levels;
    # punctuation/case variants are distinct identities, not agreement.
    + [
        # fingerprint: _variant_dataset pins top-level fingerprint;
        # nested variants that merely tokenize alike must conflict.
        {"source_type": "local_file", "source": "fixture.csv",
         "fingerprint": "rr6-fp",
         "provenance": {"fingerprint": "rr6_fp"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "fingerprint": "rr6-fp",
         "provenance": {"fingerprint": "RR6-FP"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "fingerprint": "abc-def",
         "provenance": {"fingerprint": "abc_def"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "fingerprint": "ABC123",
         "provenance": {"fingerprint": "abc123"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "source_sha256": "abc-def",
         "provenance": {"source_sha256": "abc_def"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "source_sha256": "ABC123",
         "provenance": {"source_sha256": "abc123"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "path": "/data/a.csv",
         "provenance": {"path": "data a csv"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "path": "/data/A.csv",
         "provenance": {"path": "/data/a.csv"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "store_path": "/data/store.sqlite3",
         "provenance": {"store_path": "data store sqlite3"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "store_path": "/data/Store.sqlite3",
         "provenance": {"store_path": "/data/store.sqlite3"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "provenance": {"timeframe": "1H"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "symbol": "AAA/USD",
         "provenance": {"symbol": "aaa/usd"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "symbol": "AAA-USD",
         "provenance": {"symbol": "AAA_USD"}},
    ]
)


@pytest.mark.parametrize("variant", _REREVIEW6_INELIGIBLE_DATASETS)
def test_rereview6_ineligible_rejected_at_record(tmp_path, variant):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr6-record")
    with registry:
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_variant_dataset(variant, "rr6-record-fp"),
                status="VALIDATED", recorded_by="alice",
            )


@pytest.mark.parametrize("variant", _REREVIEW6_INELIGIBLE_DATASETS)
def test_rereview6_ineligible_rejected_as_evidence(tmp_path, variant):
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("rr6-evidence")
        evidence = registry.record_run(
            experiment, config={"evidence": True}, metrics={"sharpe": 1.0},
            dataset=_variant_dataset(variant, "rr6-evidence-fp"),
            status="COMPLETED", recorded_by="validation-harness",
        )
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=_real_dataset(), status="VALIDATED",
                recorded_by="alice",
            )


@pytest.mark.parametrize("variant", _REREVIEW6_INELIGIBLE_DATASETS)
def test_rereview6_ineligible_rejected_at_promote_and_best_run(tmp_path, variant):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr6-promote")
    with registry:
        run_id = registry.record_run(
            experiment, config={"x": 1},
            metrics={"sharpe": 2.0, **_validation(evidence)},
            dataset=_real_dataset(), status="VALIDATED", recorded_by="alice",
        )
        registry._conn.execute(
            "UPDATE runs SET dataset_json = ? WHERE run_id = ?",
            (json.dumps(_variant_dataset(variant, "rr6-promote-fp")), run_id),
        )
        registry._conn.commit()
        with pytest.raises(InvalidPromotion):
            registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        assert registry.is_promoted(run_id) is False
        assert registry.best_run(experiment) is None


@pytest.mark.parametrize("variant", _REREVIEW6_INELIGIBLE_DATASETS)
def test_rereview6_ineligible_caps_lifecycle_order_independent(variant):
    from apex.registry import _provenance_decision
    from apex.tournament.pipeline import _lifecycle_decision

    dataset = _variant_dataset(variant, "rr6-lifecycle-fp")
    round_tripped = json.loads(json.dumps(dataset, sort_keys=True))
    assert _provenance_decision(dataset).eligible is False
    assert _provenance_decision(round_tripped).eligible is False
    decision = _lifecycle_decision(
        validation_passed=True, source_type="local_file",
        synthetic=not _provenance_decision(dataset).eligible,
        config={"allow_paper_trading": True, "approve_for_review": True,
                "approved_by": "owner", "approval_ref": "AUTH-TEST"},
    )
    assert decision["lifecycle"] == "CONDITIONALLY_ACCEPTED"
    assert decision["paper_trading_eligible"] is False


@pytest.mark.parametrize(
    "dataset",
    [
        # Exact identity agreement across levels remains eligible.
        {"source_type": "local_file", "source": "fixture.csv",
         "fingerprint": "abc-def",
         "provenance": {"fingerprint": "abc-def"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "path": "/data/A.csv",
         "provenance": {"path": "/data/A.csv"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "store_path": "/data/Store.sqlite3",
         "provenance": {"store_path": "/data/Store.sqlite3"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "source_sha256": "ABC123",
         "provenance": {"source_sha256": "ABC123"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "symbol": "AAA/USD", "provenance": {"symbol": "AAA/USD"}},
        # Declaration-name fields keep normalized agreement.
        {"source_type": "local_file", "source": "fixture.csv",
         "provider": "Binance", "provenance": {"provider": "binance"}},
        {"source_type": "local_file", "source": "fixture.csv",
         "provider": "binance-us", "provenance": {"provider": "Binance US"}},
        # Free text may still mention concatenated synonyms.
        {"source_type": "local_file", "source": "fixture.csv",
         "notes": "compared to fakedata and mockdata baselines"},
    ],
)
def test_rereview6_legitimate_shapes_still_promote(tmp_path, dataset):
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr6-legit")
    with registry:
        run_id = registry.record_run(
            experiment, config={"x": 1},
            metrics={"sharpe": 1.5, **_validation(evidence)},
            dataset=_variant_dataset(dataset, "rr6-legit-fp"),
            status="VALIDATED", recorded_by="alice",
        )
        assert registry.best_run(experiment).run_id == run_id
        registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        assert registry.is_promoted(run_id) is True


def _cyclic_dataset(shape):
    dataset = {"source_type": "local_file", "source": "fixture.csv"}
    if shape == "provenance_self":
        dataset["provenance"] = dataset
    elif shape == "nested_cycle":
        inner = {"provider": "binance"}
        inner["dataset"] = inner
        dataset["provenance"] = inner
    elif shape == "list_cycle":
        items = [{"provider": "binance"}]
        items.append(items)
        dataset["provenance"] = items
    elif shape == "notes_cycle":
        notes = {"provider": "binance"}
        notes["notes"] = notes
        dataset["notes"] = notes
    return dataset


@pytest.mark.parametrize(
    "shape", ["provenance_self", "nested_cycle", "list_cycle", "notes_cycle"]
)
def test_rereview6_cyclic_provenance_ineligible_decision(shape):
    from apex.registry import _provenance_decision

    decision = _provenance_decision(_cyclic_dataset(shape))
    assert decision.eligible is False
    assert "cyclic" in (decision.reason or "")


@pytest.mark.parametrize(
    "shape", ["provenance_self", "nested_cycle", "list_cycle", "notes_cycle"]
)
def test_rereview6_cyclic_provenance_completed_record_fails_cleanly(
    tmp_path, shape
):
    # Ordinary COMPLETED preservation cannot store a cyclic structure
    # as JSON; it must fail with the documented RegistryError, never
    # RecursionError.
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("rr6-cyclic")
        with pytest.raises(RegistryError, match="cyclic"):
            registry.record_run(
                experiment, config={"x": 1}, metrics={"sharpe": 1.0},
                dataset=_cyclic_dataset(shape), status="COMPLETED",
                recorded_by="alice",
            )


def test_rereview6_cyclic_config_and_metrics_fail_cleanly(tmp_path):
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("rr6-cyclic-config")
        cyclic_config = {"x": 1}
        cyclic_config["self"] = cyclic_config
        with pytest.raises(RegistryError, match="cyclic"):
            registry.record_run(
                experiment, config=cyclic_config, metrics={"sharpe": 1.0},
                dataset=_real_dataset(), status="COMPLETED",
                recorded_by="alice",
            )
        cyclic_metrics = {"sharpe": 1.0}
        cyclic_metrics["self"] = cyclic_metrics
        with pytest.raises(RegistryError, match="cyclic"):
            registry.record_run(
                experiment, config={"x": 1}, metrics=cyclic_metrics,
                dataset=_real_dataset(), status="COMPLETED",
                recorded_by="alice",
            )


def test_rereview6_shared_dag_provenance_still_eligible(tmp_path):
    # Aliased (shared, acyclic) substructures are not cycles: they are
    # scanned and remain eligible when clean.
    from apex.registry import _provenance_decision

    shared = {"provider": "binance"}
    dataset = {
        "source_type": "local_file", "source": "fixture.csv",
        "provenance": shared, "dataset": shared,
    }
    assert _provenance_decision(dataset).eligible is True
    registry, experiment, evidence = _registry_with_evidence(tmp_path, "rr6-dag")
    with registry:
        run_id = registry.record_run(
            experiment, config={"x": 1},
            metrics={"sharpe": 1.5, **_validation(evidence)},
            dataset=_variant_dataset(dataset, "rr6-dag-fp"),
            status="VALIDATED", recorded_by="alice",
        )
        registry.promote(run_id, approved_by="owner", approval_ref="AUTH-1")
        assert registry.is_promoted(run_id) is True


# --- Re-review #7 (1W): unbounded recursion on deep acyclic provenance ---
# _contains_cycle recursed without a depth bound or memoization and ran
# before every other check, so deep acyclic provenance (depth >= ~500)
# crashed the canonical decision with RecursionError instead of failing
# closed, and a doubling DAG took exponential time. Every provenance /
# config / dataset / metrics / manifest walk must be iterative,
# depth-bounded, and DAG-memoized: excessive depth is ineligible /
# RegistryError, never RecursionError, in bounded time.

def _deep_provenance(depth):
    node = {"provider": "binance"}
    for _ in range(depth):
        node = {"provenance": node}
    return {"source_type": "local_file", "source": "fixture.csv", **node}


def _deep_mapping(depth):
    node = {"leaf": 1}
    for _ in range(depth):
        node = {"nested": node}
    return node


def _doubling_dag(depth):
    node = {"provider": "binance"}
    for _ in range(depth):
        node = {"provenance": node, "dataset": node}
    return node


@pytest.mark.parametrize("depth", [100, 500, 2000])
def test_rereview7_deep_acyclic_provenance_decision_fails_closed(depth):
    import time

    from apex.registry import _provenance_decision

    start = time.monotonic()
    decision = _provenance_decision(_deep_provenance(depth))
    assert time.monotonic() - start < 5
    assert decision.eligible is False
    assert decision.reason  # ineligible with a reason, not a crash


def test_rereview7_doubling_dag_decision_bounded_time():
    import time

    from apex.registry import _provenance_decision

    dataset = {
        "source_type": "local_file", "source": "fixture.csv",
        "provenance": _doubling_dag(22),
    }
    start = time.monotonic()
    decision = _provenance_decision(dataset)
    assert time.monotonic() - start < 5
    assert decision.eligible is False  # nested too deeply / unverifiable


@pytest.mark.parametrize("status", ["COMPLETED", "VALIDATED"])
def test_rereview7_deep_dataset_record_fails_cleanly(tmp_path, status):
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("rr7-deep-dataset")
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, config={"x": 1}, metrics={"sharpe": 1.0},
                dataset=_deep_provenance(2000), status=status,
                recorded_by="alice",
            )


@pytest.mark.parametrize("field", ["config", "metrics"])
def test_rereview7_deep_config_metrics_record_fails_cleanly(tmp_path, field):
    kwargs = {"config": {"x": 1}, "metrics": {"sharpe": 1.0}}
    kwargs[field] = _deep_mapping(2000)
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("rr7-deep-field")
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, dataset=_real_dataset(), status="COMPLETED",
                recorded_by="alice", **kwargs,
            )


def test_rereview7_doubling_dag_config_record_bounded_time(tmp_path):
    import time

    dag = {"leaf": 1}
    for _ in range(22):
        dag = {"left": dag, "right": dag}
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("rr7-dag-config")
        start = time.monotonic()
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, config=dag, metrics={"sharpe": 1.0},
                dataset=_real_dataset(), status="COMPLETED",
                recorded_by="alice",
            )
        assert time.monotonic() - start < 10


def test_rereview7_moderately_nested_config_still_records(tmp_path):
    # The depth bound must not reject legitimate shallow nesting.
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("rr7-shallow")
        run_id = registry.record_run(
            experiment, config=_deep_mapping(50),
            metrics={"sharpe": 1.0}, dataset=_real_dataset(),
            status="COMPLETED", recorded_by="alice",
        )
        assert registry.get_run(run_id).status == "COMPLETED"


def test_rereview7_deep_provenance_lifecycle_caps_not_crashes():
    from apex.registry import _provenance_decision
    from apex.tournament.pipeline import _lifecycle_decision

    decision = _lifecycle_decision(
        validation_passed=True,
        source_type="local_file",
        config={
            "approve_for_review": True,
            "approved_by": "owner",
            "approval_ref": "AUTH-1",
        },
        synthetic=not _provenance_decision(_deep_provenance(2000)).eligible,
    )
    assert decision["lifecycle"] == "CONDITIONALLY_ACCEPTED"
    assert decision["paper_trading_eligible"] is False


def test_rereview7_deep_and_dag_manifest_claim_scan_bounded():
    import time

    from apex.registry import _manifest_claims_paper_trading

    deep = {"status": "COMPLETED"}
    node = deep
    for _ in range(2000):
        node["nested"] = {}
        node = node["nested"]
    start = time.monotonic()
    assert _manifest_claims_paper_trading(deep) is True  # refuse resume
    assert time.monotonic() - start < 5

    dag = {"status": "COMPLETED"}
    for _ in range(22):
        dag = {"left": dag, "right": dag}
    start = time.monotonic()
    _manifest_claims_paper_trading(dag)  # must terminate quickly either way
    assert time.monotonic() - start < 5


def test_rereview7_pipeline_jsonable_deep_and_dag_bounded():
    import time

    from apex.tournament.pipeline import _jsonable

    with pytest.raises(ValueError):
        _jsonable(_deep_mapping(2000))
    dag = {"leaf": 1}
    for _ in range(22):
        dag = {"left": dag, "right": dag}
    start = time.monotonic()
    with pytest.raises(ValueError):
        _jsonable(dag)
    assert time.monotonic() - start < 10
    assert _jsonable(_deep_mapping(50))  # shallow still works


def test_rereview7_cyclic_plus_deep_fails_cleanly(tmp_path):
    from apex.registry import _provenance_decision

    cyclic = _deep_provenance(500)
    node = cyclic
    while "provenance" in node:
        node = node["provenance"]
    node["provenance"] = cyclic  # cycle at the bottom of a deep chain
    decision = _provenance_decision(cyclic)
    assert decision.eligible is False
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("rr7-cyclic-deep")
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, config={"x": 1}, metrics={"sharpe": 1.0},
                dataset=cyclic, status="COMPLETED", recorded_by="alice",
            )


# --- Re-review #8 (1X/2X): expanded-byte budget + legacy read paths ---
# Node budget did not bound expanded bytes: aliased shared strings were
# re-folded/re-canonicalized per occurrence (500 keys x one 200KB string:
# decision 28.7s, manifest 53s, record wrote ~100MB). Expanded string
# bytes must count per occurrence toward a documented byte bound.
# Legacy deep stored JSON crashed registry read paths with
# RecursionError; deep-provenance reason mislabeled synthetic.

def _shared_string_mapping(keys, size=200_000):
    blob = "x" * size
    return {f"k{i}": blob for i in range(keys)}


def test_rereview8_shared_string_decision_byte_bounded():
    import time

    from apex.registry import _provenance_decision

    dataset = {
        "source_type": "local_file", "source": "fixture.csv",
        "notes": _shared_string_mapping(100),
    }
    start = time.monotonic()
    decision = _provenance_decision(dataset)
    assert time.monotonic() - start < 2
    assert decision.eligible is False
    assert "too large" in decision.reason or "byte" in decision.reason


def test_rereview8_shared_container_string_decision_byte_bounded():
    import time

    from apex.registry import _provenance_decision

    shared = {"blob": "x" * 200_000}
    dataset = {
        "source_type": "local_file", "source": "fixture.csv",
        "provenance": {f"k{i}": shared for i in range(100)},
    }
    start = time.monotonic()
    decision = _provenance_decision(dataset)
    assert time.monotonic() - start < 2
    assert decision.eligible is False


def test_rereview8_shared_unicode_string_bytes_counted():
    import time

    from apex.registry import _provenance_decision

    blob = "é" * 200_000  # 400KB in UTF-8
    dataset = {
        "source_type": "local_file", "source": "fixture.csv",
        "notes": {f"k{i}": blob for i in range(50)},  # 20MB expanded
    }
    start = time.monotonic()
    decision = _provenance_decision(dataset)
    assert time.monotonic() - start < 2
    assert decision.eligible is False
    assert "too large" in decision.reason or "byte" in decision.reason


def test_rereview8_shared_string_manifest_scan_byte_bounded():
    import time

    from apex.registry import _manifest_claims_paper_trading

    manifest = {"status": "COMPLETED", **_shared_string_mapping(100)}
    start = time.monotonic()
    # Oversized manifest refuses resume (claim=True), quickly.
    assert _manifest_claims_paper_trading(manifest) is True
    assert time.monotonic() - start < 2


def test_rereview8_shared_string_record_refused(tmp_path):
    import time

    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("rr8-shared-record")
        start = time.monotonic()
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, config=_shared_string_mapping(500),
                metrics={"sharpe": 1.0}, dataset=_real_dataset(),
                status="COMPLETED", recorded_by="alice",
            )
        assert time.monotonic() - start < 5
        assert registry.list_runs(experiment) == []


@pytest.mark.parametrize("field", ["metrics", "dataset"])
def test_rereview8_shared_string_other_fields_refused(tmp_path, field):
    kwargs = {
        "config": {"x": 1}, "metrics": {"sharpe": 1.0},
        "dataset": _real_dataset(),
    }
    if field == "metrics":
        kwargs["metrics"] = {"sharpe": 1.0, **_shared_string_mapping(100)}
    else:
        kwargs["dataset"] = {
            **_real_dataset(), "notes": _shared_string_mapping(100),
        }
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment(f"rr8-shared-{field}")
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, status="COMPLETED", recorded_by="alice",
                **kwargs,
            )


def test_rereview8_shared_string_lifecycle_caps_quickly():
    import time

    from apex.registry import _provenance_decision
    from apex.tournament.pipeline import _lifecycle_decision

    dataset = {
        "source_type": "local_file", "source": "fixture.csv",
        "notes": _shared_string_mapping(100),
    }
    start = time.monotonic()
    decision = _lifecycle_decision(
        validation_passed=True, source_type="local_file",
        config={
            "approve_for_review": True, "approved_by": "owner",
            "approval_ref": "AUTH-1",
        },
        synthetic=not _provenance_decision(dataset).eligible,
    )
    assert time.monotonic() - start < 2
    assert decision["lifecycle"] == "CONDITIONALLY_ACCEPTED"
    assert decision["paper_trading_eligible"] is False


def test_rereview8_canonical_and_jsonable_byte_bounded():
    import time

    from apex.registry import _canonical, _jsonable as registry_jsonable
    from apex.tournament.pipeline import _jsonable as pipeline_jsonable

    shared = _shared_string_mapping(100)
    start = time.monotonic()
    with pytest.raises(ValueError):
        _canonical(shared)
    with pytest.raises(RegistryError):
        registry_jsonable(shared)
    with pytest.raises(ValueError):
        pipeline_jsonable(shared)
    assert time.monotonic() - start < 2


def test_rereview8_legit_large_config_still_records(tmp_path):
    # 20 keys sharing one 200KB string = 4MB expanded: large but
    # reasonable, under the documented byte bound.
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("rr8-legit-large")
        run_id = registry.record_run(
            experiment, config=_shared_string_mapping(20),
            metrics={"sharpe": 1.0}, dataset=_real_dataset(),
            status="COMPLETED", recorded_by="alice",
        )
        run = registry.get_run(run_id)
        assert len(run.config) == 20
        assert len(run.config["k0"]) == 200_000


def test_rereview8_legit_manifest_under_byte_bound_not_claim():
    from apex.registry import _manifest_claims_paper_trading

    blob = "x" * 200_000
    manifest = {"status": "COMPLETED", **{f"k{i}": blob for i in range(20)}}
    assert _manifest_claims_paper_trading(manifest) is False


def _legacy_registry_with_deep_json(tmp_path, column):
    import sqlite3

    path = tmp_path / "r.sqlite3"
    with ExperimentRegistry(path) as registry:
        experiment = registry.ensure_experiment("rr8-legacy")
        run_id = registry.record_run(
            experiment, config={"x": 1}, metrics={"sharpe": 1.0},
            dataset=_real_dataset(), status="COMPLETED",
            recorded_by="alice",
        )
    deep = '{"a":' * 10_000 + "1" + "}" * 10_000
    conn = sqlite3.connect(path)
    if column == "payload_json":
        conn.execute(
            "UPDATE events SET payload_json = ? WHERE run_id = ?",
            (deep, run_id),
        )
    else:
        conn.execute(
            f"UPDATE runs SET {column} = ? WHERE run_id = ?",
            (deep, run_id),
        )
    conn.commit()
    conn.close()
    return path, experiment, run_id


@pytest.mark.parametrize(
    "column", ["dataset_json", "config_json", "metrics_json"]
)
def test_rereview8_legacy_deep_json_read_paths_fail_cleanly(tmp_path, column):
    path, experiment, run_id = _legacy_registry_with_deep_json(tmp_path, column)
    with ExperimentRegistry(path) as registry:
        with pytest.raises(RegistryError):
            registry.list_runs(experiment)
        with pytest.raises(RegistryError):
            registry.get_run(run_id)


def test_rereview8_legacy_deep_payload_audit_fails_cleanly(tmp_path):
    path, _experiment, run_id = _legacy_registry_with_deep_json(
        tmp_path, "payload_json"
    )
    with ExperimentRegistry(path) as registry:
        with pytest.raises(RegistryError):
            registry.audit(run_id)


def test_rereview8_legacy_deep_evidence_dataset_ineligible(tmp_path):
    # Evidence path already converts unreadable dataset to ineligible;
    # RecursionError must not escape it either.
    path, experiment, evidence_id = _legacy_registry_with_deep_json(
        tmp_path, "dataset_json"
    )
    with ExperimentRegistry(path) as registry:
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, config={"x": 2},
                metrics={"sharpe": 1.5, **_validation(evidence_id)},
                dataset=_real_dataset(), status="VALIDATED",
                recorded_by="alice",
            )


def test_rereview8_legacy_oversized_stored_json_fails_cleanly(tmp_path):
    import sqlite3

    path = tmp_path / "r.sqlite3"
    with ExperimentRegistry(path) as registry:
        experiment = registry.ensure_experiment("rr8-legacy-big")
        run_id = registry.record_run(
            experiment, config={"x": 1}, metrics={"sharpe": 1.0},
            dataset=_real_dataset(), status="COMPLETED",
            recorded_by="alice",
        )
    conn = sqlite3.connect(path)
    conn.execute(
        "UPDATE runs SET dataset_json = ? WHERE run_id = ?",
        ('"' + "x" * 70_000_000 + '"', run_id),
    )
    conn.commit()
    conn.close()
    with ExperimentRegistry(path) as registry:
        with pytest.raises(RegistryError):
            registry.get_run(run_id)


@pytest.mark.parametrize("depth", [11, 50, 99])
def test_rereview8_deep_provenance_reason_not_synthetic(depth):
    from apex.registry import _provenance_decision

    decision = _provenance_decision(_deep_provenance(depth))
    assert decision.eligible is False
    assert decision.synthetic is False
    assert "synthetic" not in decision.reason
    assert "deep" in decision.reason or "malformed" in decision.reason


# --- Re-review #9: cache retention bound (1Y) + failure-path events (2Y) ---

def test_rereview9_folding_caches_do_not_retain_large_strings():
    import gc
    import weakref

    from apex.registry import _fold_text, _text_tokens

    _fold_text.cache_clear()
    _text_tokens.cache_clear()
    class _BigStr(str):
        pass  # plain str does not support weakrefs

    refs = []
    for i in range(32):
        big = _BigStr(("x" * 100_000) + str(i))  # distinct, >> threshold
        refs.append(weakref.ref(big))
        _fold_text(big)
        _text_tokens(big)
        del big
    gc.collect()
    # Deterministic retention check: no large string may be held by the
    # caches after the caller drops it, and cache occupancy must not grow.
    assert all(ref() is None for ref in refs)
    assert _fold_text.cache_info().currsize == 0
    assert _text_tokens.cache_info().currsize == 0


def test_rereview9_folding_caches_still_cache_small_strings():
    from apex.registry import _fold_text, _text_tokens

    _fold_text.cache_clear()
    _text_tokens.cache_clear()
    assert _fold_text("Local_File") == "local_file"
    assert _fold_text("Local_File") == "local_file"
    assert _text_tokens("isSynthetic") == ("is", "synthetic")
    assert _fold_text.cache_info().hits >= 1
    assert _fold_text.cache_info().currsize == 1
    assert _text_tokens.cache_info().currsize == 1
    # Non-ASCII folds correctly but is never cached (re-review #10:
    # folding expansion defeats input-length cache bounds).
    assert _fold_text("Synthétic") == "synthetic"
    assert _fold_text.cache_info().currsize == 1


def _failing_cycle_with_events(tmp_path, monkeypatch, cycle_id, events_bytes):
    root = tmp_path / "reports" / cycle_id
    (root / "evidence").mkdir(parents=True)
    (root / "evidence" / "events.jsonl").write_bytes(events_bytes)

    def failing_record_run(self, *args, **kwargs):
        raise RegistryError("injected registry failure")

    monkeypatch.setattr(ExperimentRegistry, "record_run", failing_record_run)
    with pytest.raises(Exception, match="registry persistence failed"):
        run_cycle(_config(tmp_path, cycle_id))
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "FAILED"
    return (root / "evidence" / "events.jsonl").read_text(encoding="utf-8")


def test_rereview9_failure_handler_survives_deep_events_line(tmp_path, monkeypatch):
    deep = ("[" * 10_000 + "]" * 10_000).encode()
    events = _failing_cycle_with_events(
        tmp_path, monkeypatch, "TEST-R9-DEEP-EVENTS",
        b'{"event": "cycle_started"}\n' + deep + b"\n",
    )
    assert "cycle_failed" in events
    assert "cycle_started" in events  # readable prior rows preserved


def test_rereview9_failure_handler_size_guards_events(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "_MAX_STORED_JSON_BYTES", 1024)
    padding = b'{"event": "cycle_started", "pad": "' + b"x" * 4096 + b'"}\n'
    events = _failing_cycle_with_events(
        tmp_path, monkeypatch, "TEST-R9-BIG-EVENTS", padding
    )
    assert "cycle_failed" in events
    # Oversized file is treated as unreadable, not read whole: the prior
    # row is not carried over.
    assert "cycle_started" not in events


# --- Re-review #10: folding-expansion cache retention (1Z) + transient (2Z) ---

_EXPANDER = "\ufdfa"  # NFKC/casefold expands ~18x per char


def test_rereview10_expander_strings_not_retained_in_caches():
    from apex.registry import _fold_text, _text_tokens

    _fold_text.cache_clear()
    _text_tokens.cache_clear()
    for i in range(128):
        # Exactly at the old 4,096-char cache threshold: input length
        # was bounded, retained folded/token bytes were not (~127MB).
        value = _EXPANDER * 4090 + f"{i:06d}"
        assert len(value) == 4096
        _fold_text(value)
        _text_tokens(value)
    # Deterministic retention bound: expanding (non-ASCII) strings are
    # never admitted to either cache, whatever their input length.
    assert _fold_text.cache_info().currsize == 0
    assert _text_tokens.cache_info().currsize == 0


def test_rereview10_expander_via_decision_not_retained():
    from apex.registry import _fold_text, _provenance_decision, _text_tokens

    import gc
    import weakref

    _fold_text.cache_clear()
    _text_tokens.cache_clear()

    class _ExpanderStr(str):
        pass  # plain str does not support weakrefs

    refs = []
    for i in range(32):
        dataset = _real_dataset()
        provider = _ExpanderStr(_EXPANDER * 4090 + f"{i:06d}")
        refs.append(weakref.ref(provider))
        dataset["provider"] = provider
        assert _provenance_decision(dataset).eligible is False
        del dataset, provider
    gc.collect()
    # Expander values are not retained; only legit short ASCII keys
    # may occupy the caches.
    assert all(ref() is None for ref in refs)
    assert _fold_text.cache_info().currsize <= 16
    assert _text_tokens.cache_info().currsize <= 16


def test_rereview10_ascii_small_strings_still_cached():
    from apex.registry import _fold_text, _text_tokens

    _fold_text.cache_clear()
    _text_tokens.cache_clear()
    assert _fold_text("Local_File") == "local_file"
    assert _fold_text("Local_File") == "local_file"
    assert _text_tokens("isSynthetic") == ("is", "synthetic")
    assert _fold_text.cache_info().hits >= 1
    assert _fold_text.cache_info().currsize == 1
    assert _text_tokens.cache_info().currsize == 1
    # Non-ASCII folding still correct, just never retained.
    assert _fold_text("Synthétic") == "synthetic"
    assert _fold_text.cache_info().currsize == 1


def test_rereview10_expander_decision_transient_bounded():
    import time
    import tracemalloc

    from apex.registry import _provenance_decision

    dataset = _real_dataset()
    dataset["provider"] = _EXPANDER * 200_000  # 600KB UTF-8, in budget
    tracemalloc.start()
    started = time.monotonic()
    decision = _provenance_decision(dataset)
    elapsed = time.monotonic() - started
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert decision.eligible is False
    # Pre-fix: 19.5s and +120MB RSS from repeated token-tuple folding.
    assert elapsed < 5.0
    assert peak < 32 * 1024 * 1024


def test_rereview10_expander_manifest_scan_bounded():
    import time

    from apex.registry import _manifest_claims_paper_trading

    manifest = {"status": "completed", "provider": _EXPANDER * 200_000}
    started = time.monotonic()
    claims = _manifest_claims_paper_trading(manifest)
    elapsed = time.monotonic() - started
    # Long structured manifest values refuse resume (fail closed)
    # without folding-expansion amplification.
    assert claims is True
    assert elapsed < 5.0


def test_rereview10_expander_record_validated_rejected_fast(tmp_path):
    import time

    dataset = _real_dataset()
    dataset["provider"] = _EXPANDER * 200_000
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("expander-validated")
        evidence = registry.record_run(
            experiment, config={"x": 1}, metrics={"sharpe": 1.0},
            dataset=_real_dataset(), status="COMPLETED",
            recorded_by="alice",
        )
        started = time.monotonic()
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=dataset, status="VALIDATED",
                recorded_by="alice",
            )
        assert time.monotonic() - started < 5.0
        # Ordinary COMPLETED recording of the same dataset is preserved.
        run_id = registry.record_run(
            experiment, config={"x": 1}, metrics={"sharpe": 1.0},
            dataset=dataset, status="COMPLETED", recorded_by="alice",
        )
        assert len(registry.get_run(run_id).dataset["provider"]) == 200_000


def test_rereview10_long_declaration_and_key_fail_closed():
    from apex.registry import _provenance_decision

    dataset = _real_dataset()
    dataset["provider"] = "a" * 5000  # ASCII but beyond declaration bound
    assert _provenance_decision(dataset).eligible is False
    dataset = _real_dataset()
    dataset[_EXPANDER * 5000] = "x"
    assert _provenance_decision(dataset).eligible is False
    dataset = _real_dataset()
    dataset["source"] = "/" + "a" * 5000 + ".csv"
    assert _provenance_decision(dataset).eligible is False


def test_rereview10_legit_shapes_still_eligible():
    from apex.registry import _provenance_decision

    dataset = _real_dataset()
    dataset["provider"] = "binance-us"
    assert _provenance_decision(dataset).eligible is True
    # Long free text is exempt from the declaration bound and not folded.
    dataset = _real_dataset()
    dataset["notes"] = _EXPANDER * 100_000
    assert _provenance_decision(dataset).eligible is True
    # Path-like source within the bound remains eligible.
    dataset = _real_dataset()
    dataset["source"] = "/" + "a" * 3000 + ".csv"
    assert _provenance_decision(dataset).eligible is True


def test_rereview10_long_fold_is_bounded_and_discriminating():
    import time

    from apex.registry import _fold_text, _normalized_value

    started = time.monotonic()
    folded = _fold_text(_EXPANDER * 100_000)
    assert time.monotonic() - started < 5.0
    assert len(folded) < 128
    assert folded == _fold_text(_EXPANDER * 100_000)
    assert folded != _fold_text(_EXPANDER * 100_000 + "x")
    normalized = _normalized_value("a" * 100_000)
    assert len(normalized) < 128
    assert normalized != _normalized_value("a" * 99_999 + "b")


# --- Re-review #11: aggregate <=4,096-char expanders (3Z) ---

def _aggregate_expanders(count):
    # Distinct max-length expander strings: each passes the per-string
    # 4,096-char gate and the aggregate stays inside the 8MB byte
    # budget, but folding expansion cost adds linearly (3Z).
    return [_EXPANDER * 4090 + f"{i:06d}" for i in range(count)]


def test_rereview11_aggregate_expanders_decision_fails_closed_fast():
    import time

    from apex.registry import _provenance_decision

    dataset = _real_dataset()
    dataset["symbols"] = _aggregate_expanders(50)
    started = time.monotonic()
    decision = _provenance_decision(dataset)
    elapsed = time.monotonic() - started
    assert decision.eligible is False
    # Aggregate expansion budget, not merely per-string length or the
    # downstream non-ASCII-symbol rule. Pre-fix: ~7.6s of folding.
    assert "aggregate" in (decision.reason or "")
    assert elapsed < 5.0


def test_rereview11_aggregate_expanders_manifest_refuses_fast():
    import time

    from apex.registry import _manifest_claims_paper_trading

    manifest = {"status": "completed"}
    for i, value in enumerate(_aggregate_expanders(50)):
        manifest[f"field_{i}"] = value
    started = time.monotonic()
    claims = _manifest_claims_paper_trading(manifest)
    elapsed = time.monotonic() - started
    # Fail closed on aggregate expansion budget. Pre-fix: no claim
    # after ~11.3s of folding.
    assert claims is True
    assert elapsed < 5.0


def test_rereview11_aggregate_expanders_record_paths_fast(tmp_path):
    import time

    dataset = _real_dataset()
    dataset["symbols"] = _aggregate_expanders(50)
    with ExperimentRegistry(tmp_path / "r.sqlite3") as registry:
        experiment = registry.ensure_experiment("aggregate-expander")
        evidence = registry.record_run(
            experiment, config={"x": 1}, metrics={"sharpe": 1.0},
            dataset=_real_dataset(), status="COMPLETED",
            recorded_by="alice",
        )
        started = time.monotonic()
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, config={"x": 1},
                metrics={"sharpe": 1.0, **_validation(evidence)},
                dataset=dataset, status="VALIDATED",
                recorded_by="alice",
            )
        assert time.monotonic() - started < 5.0
        # Ordinary COMPLETED recording is preserved; every later gate
        # re-running the decision is aggregate-bounded, not ~seconds
        # of folding per crafted row.
        run_id = registry.record_run(
            experiment, config={"x": 1}, metrics={"sharpe": 1.0},
            dataset=dataset, status="COMPLETED", recorded_by="alice",
        )
        started = time.monotonic()
        assert registry.best_run(experiment, metric="sharpe") is None
        with pytest.raises(RegistryError):
            registry.promote(
                run_id, approved_by="bob",
                approval_ref="review-1",
            )
        assert time.monotonic() - started < 5.0


def test_rereview11_aggregate_budget_boundary_and_aliasing():
    from apex.registry import (
        _FREE_TEXT_KEYS,
        _MAX_AGGREGATE_NON_ASCII_CHARS,
        _oversized_structured_string,
    )

    cap = _MAX_AGGREGATE_NON_ASCII_CHARS
    assert cap == 32768
    # Each expander string carries 4,090 non-ASCII chars; 8 of them
    # plus 48 more is exactly the aggregate cap: not oversized.
    at_cap = {
        "symbols": _aggregate_expanders(cap // 4096),
        "venue": "é" * (cap - 8 * 4090),
    }
    assert _oversized_structured_string(at_cap, _FREE_TEXT_KEYS) is False
    # One more non-ASCII char anywhere structured: oversized.
    over_cap = {
        "symbols": _aggregate_expanders(cap // 4096),
        "venue": "é" * (cap - 8 * 4090 + 1),
    }
    assert _oversized_structured_string(over_cap, _FREE_TEXT_KEYS) is True
    # Aliased/shared strings are charged per occurrence: the same
    # max-length expander repeated past the cap does not hide.
    shared = _EXPANDER * 4096
    aliased = {"symbols": [shared] * (cap // 4096 + 1)}
    assert _oversized_structured_string(aliased, _FREE_TEXT_KEYS) is True
    # Keys count toward the aggregate too.
    keyed = {_EXPANDER * 4096 + f"{i:06d}": "x" for i in range(9)}
    # Keys above are 4,102 chars: per-string gate also fires; use
    # in-bound keys to isolate the aggregate charge.
    keyed = {(_EXPANDER * 4090 + f"{i:06d}"): "x" for i in range(9)}
    assert _oversized_structured_string(keyed, _FREE_TEXT_KEYS) is True
    # Free text is exempt and uncounted: it is never folded.
    free = {"notes": _EXPANDER * 100_000, "symbols": ["AAA/USD"]}
    assert _oversized_structured_string(free, _FREE_TEXT_KEYS) is False


def test_rereview11_legit_unicode_paths_still_eligible():
    from apex.registry import _manifest_claims_paper_trading, _provenance_decision

    dataset = _real_dataset()
    dataset["source"] = "/data/日本語/ café/naïve-über.csv"
    dataset["path"] = "/mnt/données/日本語/fixture.csv"
    dataset["store_path"] = "/mnt/almacén/日本語/store.sqlite3"
    assert _provenance_decision(dataset).eligible is True
    # Aggregate structured non-ASCII far below the cap, plus free
    # text far above it: free text is exempt/uncounted.
    dataset["notes"] = _EXPANDER * 100_000
    assert _provenance_decision(dataset).eligible is True
    manifest = {
        "status": "completed",
        "path": "/data/日本語/ café/fixture.csv",
        "notes": _EXPANDER * 100_000,
    }
    assert _manifest_claims_paper_trading(manifest) is False
