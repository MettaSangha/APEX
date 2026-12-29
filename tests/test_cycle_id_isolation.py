"""Regression tests for WS-3 cycle-ID/output isolation.

A resume is valid only when the manifest's research_id matches the current
configuration, including experiment, cost, risk, data path, cycle identity,
and engine version. Legacy manifests without research_id fail closed.
"""

from __future__ import annotations

import json

import pytest

import apex.tournament.pipeline as pipeline_module
from apex.backtest.costs import CostModel
from apex.backtest.engine import RiskConfig
from apex.tournament.pipeline import (
    ResumeIdentityError,
    _compute_evidence_digest,
    _default_config,
    _manifest_payload_digest,
    _research_id,
    run_cycle,
)


def _config(tmp_path, cycle_id: str, experiment_name: str = "EXP-A", **overrides) -> dict:
    config = {
        "cycle_id": cycle_id,
        "cycle": 9203,
        "experiment_name": experiment_name,
        "registry_path": str(tmp_path / "registry.sqlite3"),
        "output_dir": str(tmp_path / "reports"),
        "bars": 400,
        "symbols": ["AAA/USD"],
        "timeframe": "1h",
        "seed": 1,
        "folds": 2,
        "min_test_bars": 100,
        "embargo": 24,
        "bootstrap_n": 10,
        "bootstrap_block": 10,
        "min_folds": 3,
        "data_path": None,
    }
    config.update(overrides)
    return config


def _root(tmp_path, config: dict):
    return tmp_path / "reports" / config["cycle_id"]


def _write_manifest(
    output_root,
    config: dict,
    cycle_id: str,
    *,
    status: str = "COMPLETED",
    include_research_id: bool = True,
    cost_model: CostModel | None = None,
    risk_config: RiskConfig | None = None,
) -> dict:
    output_root.mkdir(parents=True, exist_ok=True)
    (output_root / "candidates.json").write_text('{"candidates": []}\n', encoding="utf-8")
    evidence = output_root / "evidence"
    evidence.mkdir(exist_ok=True)
    (evidence / "fold_results.jsonl").write_text('{"fold": 1}\n', encoding="utf-8")

    cost_model = cost_model or CostModel()
    risk_config = risk_config or RiskConfig()
    manifest = {
        "cycle_id": cycle_id,
        "status": status,
        "config": {},
        "cycle": 1,
        "started_at": "2026-12-23T00:00:00Z",
        "completed_at": "2026-12-23T00:00:01Z",
        "candidates": [],
        "ranking": [],
        "rejected_candidates": [],
        "research_universe": {},
        "registry_run_ids": {},
        "registry_missing_run_ids": [],
        "multiple_testing": {},
        "validation": {},
        "monitoring": None,
        "panel_fingerprint": None,
        "data_audit_passed": True,
        "pbo_eligible": False,
        "pbo_status": {},
    }
    if include_research_id:
        effective = _default_config(dict(config))
        manifest["research_id"] = _research_id(
            effective,
            cycle_id,
            effective["experiment_name"],
            effective["registry_path"],
            cost_model,
            risk_config,
            effective.get("data_path"),
        )
    digest, files = _compute_evidence_digest(output_root)
    manifest["evidence_digest"] = digest
    manifest["evidence_files"] = files
    manifest["completion"] = {
        "protocol": "evidence-then-manifest-v1",
        "evidence_digest": digest,
        "evidence_file_count": len(files),
    }
    manifest["manifest_payload_digest"] = _manifest_payload_digest(manifest)
    (output_root / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )
    return manifest


def test_resume_verifies_identity_and_does_not_recompute(tmp_path):
    config = _config(tmp_path, "C-ID-HAPPY")
    root = _root(tmp_path, config)
    _write_manifest(root, config, config["cycle_id"])
    manifest_before = (root / "manifest.json").read_bytes()

    result = run_cycle({**config, "resume": True})

    assert result["resumed"] is True
    assert result["verified"] is True
    assert result["status"] == "COMPLETED"
    assert result["manifest_completion"]["complete"] is True
    assert (root / "manifest.json").read_bytes() == manifest_before


def test_warning_status_allowed_with_matching_identity(tmp_path):
    config = _config(tmp_path, "C-ID-WARNING")
    root = _root(tmp_path, config)
    _write_manifest(root, config, config["cycle_id"], status="COMPLETED_WITH_REGISTRY_WARNING")

    result = run_cycle({**config, "resume": True})

    assert result["resumed"] is True
    assert result["verified"] is True
    assert result["status"] == "COMPLETED_WITH_REGISTRY_WARNING"
    assert result["manifest_completion"]["complete"] is False
    assert result["manifest_completion"]["evidence_intact"] is True


def test_experiment_name_change_refuses(tmp_path):
    config = _config(tmp_path, "C-ID-EXP", experiment_name="EXP-A")
    root = _root(tmp_path, config)
    _write_manifest(root, config, config["cycle_id"])
    changed = {**config, "experiment_name": "EXP-B"}

    with pytest.raises(ResumeIdentityError):
        run_cycle({**changed, "resume": True})


def test_cost_model_change_refuses(tmp_path, monkeypatch):
    config = _config(tmp_path, "C-ID-COST")
    root = _root(tmp_path, config)
    _write_manifest(root, config, config["cycle_id"])

    real_cost = pipeline_module.CostModel
    monkeypatch.setattr(pipeline_module, "CostModel", lambda: real_cost(fee_bps=3.0))

    with pytest.raises(ResumeIdentityError):
        run_cycle({**config, "resume": True})


def test_risk_config_change_refuses(tmp_path, monkeypatch):
    config = _config(tmp_path, "C-ID-RISK")
    root = _root(tmp_path, config)
    _write_manifest(root, config, config["cycle_id"])

    real_risk = pipeline_module.RiskConfig
    monkeypatch.setattr(pipeline_module, "RiskConfig", lambda: real_risk(max_weight=0.8))

    with pytest.raises(ResumeIdentityError):
        run_cycle({**config, "resume": True})


def test_data_path_changes_research_id():
    base = {
        "cycle": 1,
        "bars": 100,
        "symbols": ["AAA/USD"],
        "timeframe": "1h",
        "seed": 1,
        "folds": 2,
        "min_test_bars": 10,
        "embargo": 0,
        "bootstrap_n": 5,
        "bootstrap_block": 5,
        "min_fold_sharpe": 0.0,
        "max_parameter_sensitivity": 1.0,
        "min_folds": 2,
        "cost_stress_multiplier": 1.0,
        "min_validation_dsr": 0.0,
        "max_pbo": 1.0,
        "max_drawdown": 1.0,
        "max_cvar_95": 1.0,
        "min_worst_bar": 0.0,
        "min_stress_sharpe": 0.0,
        "fold_bounds": None,
    }
    common = dict(base)
    left = _research_id(
        common, "C", "E", "/tmp/reg.db", CostModel(), RiskConfig(), "/data/a"
    )
    right = _research_id(
        common, "C", "E", "/tmp/reg.db", CostModel(), RiskConfig(), "/data/b"
    )
    assert left != right


def test_cycle_id_changes_research_id():
    common = {
        "cycle": 1,
        "bars": 100,
        "symbols": ["AAA/USD"],
        "timeframe": "1h",
        "seed": 1,
        "folds": 2,
        "min_test_bars": 10,
        "embargo": 0,
        "bootstrap_n": 5,
        "bootstrap_block": 5,
        "min_fold_sharpe": 0.0,
        "max_parameter_sensitivity": 1.0,
        "min_folds": 2,
        "cost_stress_multiplier": 1.0,
        "min_validation_dsr": 0.0,
        "max_pbo": 1.0,
        "max_drawdown": 1.0,
        "max_cvar_95": 1.0,
        "min_worst_bar": 0.0,
        "min_stress_sharpe": 0.0,
        "fold_bounds": None,
    }
    left = _research_id(common, "C1", "E", "/tmp/reg.db", CostModel(), RiskConfig(), None)
    right = _research_id(common, "C2", "E", "/tmp/reg.db", CostModel(), RiskConfig(), None)
    assert left != right


def test_engine_version_changes_research_id(monkeypatch):
    common = {
        "cycle": 1,
        "bars": 100,
        "symbols": ["AAA/USD"],
        "timeframe": "1h",
        "seed": 1,
        "folds": 2,
        "min_test_bars": 10,
        "embargo": 0,
        "bootstrap_n": 5,
        "bootstrap_block": 5,
        "min_fold_sharpe": 0.0,
        "max_parameter_sensitivity": 1.0,
        "min_folds": 2,
        "cost_stress_multiplier": 1.0,
        "min_validation_dsr": 0.0,
        "max_pbo": 1.0,
        "max_drawdown": 1.0,
        "max_cvar_95": 1.0,
        "min_worst_bar": 0.0,
        "min_stress_sharpe": 0.0,
        "fold_bounds": None,
    }
    left = _research_id(common, "C", "E", "/tmp/reg.db", CostModel(), RiskConfig(), None)
    monkeypatch.setattr(pipeline_module, "RESEARCH_ENGINE_VERSION", "2")
    right = _research_id(common, "C", "E", "/tmp/reg.db", CostModel(), RiskConfig(), None)
    assert left != right


def test_legacy_manifest_without_research_id_refuses(tmp_path):
    config = _config(tmp_path, "C-ID-LEGACY")
    root = _root(tmp_path, config)
    _write_manifest(root, config, config["cycle_id"], include_research_id=False)

    with pytest.raises(ResumeIdentityError):
        run_cycle({**config, "resume": True})


def test_force_skips_identity_refusal(tmp_path, monkeypatch):
    config = _config(tmp_path, "C-ID-FORCE")
    root = _root(tmp_path, config)
    _write_manifest(root, config, config["cycle_id"], include_research_id=False)

    class _Boom(RuntimeError):
        pass

    class _BoomRegistry:
        def __init__(self, *args, **kwargs):
            raise _Boom("registry construction")

    monkeypatch.setattr(pipeline_module, "ExperimentRegistry", _BoomRegistry)

    with pytest.raises(_Boom):
        run_cycle({**config, "resume": True, "force": True})
