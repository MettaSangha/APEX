"""The tournament must honor a frozen cost/risk configuration.

run_cycle used to construct CostModel() and RiskConfig() directly, so a
pre-registration's cost model could not reach the backtests and the manifest
did not record the effective contract.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apex.backtest.engine import BacktestError
from apex.tournament.pipeline import run_cycle

ZERO_COST = {
    "fee_bps": 0.0,
    "spread_bps": 0.0,
    "slippage_bps": 0.0,
    "impact_coef_bps": 0.0,
    "max_participation": 0.05,
}
HIGH_COST = {**ZERO_COST, "fee_bps": 50.0, "slippage_bps": 50.0}


def _config(tmp_path: Path, name: str, **overrides: object) -> dict:
    config = {
        "cycle": 1,
        "cycle_id": f"CYCLE-{name}",
        "experiment_name": f"COST-TEST-{name}",
        "registry_path": str(tmp_path / f"{name}.sqlite3"),
        "output_dir": str(tmp_path / name),
        "bars": 600,
        "symbols": ["BTC/USD"],
        "timeframe": "1h",
        "seed": 7,
        "folds": 2,
        "min_test_bars": 150,
        "embargo": 10,
        "bootstrap_n": 50,
        "bootstrap_block": 10,
        "cost_stress_multiplier": 1.0,
        "min_validation_dsr": 0.95,
        "max_pbo": 0.5,
        "max_drawdown": -0.5,
        "min_stress_sharpe": -10.0,
        "min_fold_sharpe": -10.0,
        "min_folds": 2,
        "allow_paper_trading": False,
        "approve_for_review": False,
    }
    config.update(overrides)
    return config


def _manifest(tmp_path: Path, name: str) -> dict:
    path = tmp_path / name / f"CYCLE-{name}" / "manifest.json"
    assert path.is_file(), f"missing manifest: {path}"
    return json.loads(path.read_text(encoding="utf-8"))


def test_cost_config_reaches_manifest_and_changes_results(tmp_path: Path) -> None:
    run_cycle(_config(tmp_path, "low", cost_model=ZERO_COST))
    run_cycle(_config(tmp_path, "high", cost_model=HIGH_COST))

    low = _manifest(tmp_path, "low")
    high = _manifest(tmp_path, "high")

    assert low["config"]["cost_model"]["fee_bps"] == 0.0
    assert high["config"]["cost_model"]["fee_bps"] == 50.0
    assert low["research_id"] != high["research_id"]

    def total_returns(manifest: dict) -> list[float]:
        return [
            float(c["summary"]["total_return"])
            for c in manifest.get("candidates", [])
            if c.get("summary", {}).get("total_return") is not None
        ]

    assert total_returns(low) != total_returns(high), (
        "changing the cost model did not change any candidate result; "
        "the frozen cost contract is not reaching the backtests"
    )


def test_risk_config_is_accepted_and_recorded(tmp_path: Path) -> None:
    run_cycle(
        _config(
            tmp_path,
            "risk",
            risk_config={"max_leverage": 0.5, "max_weight": 0.4},
        )
    )
    manifest = _manifest(tmp_path, "risk")
    assert manifest["config"]["risk_config"]["max_leverage"] == 0.5
    assert manifest["config"]["risk_config"]["max_weight"] == 0.4


def test_unknown_cost_key_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(BacktestError, match="unknown cost_model keys"):
        run_cycle(_config(tmp_path, "bad", cost_model={**ZERO_COST, "fee_bs": 1.0}))


def test_unknown_risk_key_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(BacktestError, match="unknown risk_config keys"):
        run_cycle(_config(tmp_path, "badrisk", risk_config={"max_levarage": 0.5}))