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
