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
