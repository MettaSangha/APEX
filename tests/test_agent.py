"""Tests for the paper-only synthetic research agent."""

from __future__ import annotations

import json
from typing import cast

import pytest

from apex.agents import PAPER_ONLY, AgentError, ResearchAgent
from apex.agents import research_agent as agent_module
from apex.backtest.costs import CostModel
from apex.registry import ExperimentRegistry


def test_agent_is_synthetic_paper_only(tmp_path) -> None:
    assert PAPER_ONLY is True
    agent = ResearchAgent(
        "agent-smoke",
        symbols=["BTC/USD"],
        bars=300,
        n_bootstraps=100,
        registry_path=tmp_path / "registry.sqlite3",
    )
    report = agent.run()

    assert report.ok, report.error
    assert report.params["mode"] == "paper"
    assert report.params["data"] == "synthetic"
    assert report.stages == {
        "plan": "completed",
        "data": "completed",
        "backtest": "completed",
        "validate": "completed",
        "record": "completed",
    }
    assert report.validation["status"] == "STATISTICAL_ONLY"
    assert report.validation["n_observations"] > 0
    assert report.run is not None


def test_agent_records_an_immutable_run(tmp_path) -> None:
    db = tmp_path / "registry.sqlite3"
    report = ResearchAgent(
        "agent-registry",
        strategy="equal_weight",
        symbols=["BTC/USD", "ETH/USD"],
        bars=300,
        lookback=10,
        n_bootstraps=100,
        registry_path=db,
    ).run()

    assert report.ok, report.error
    assert report.run is not None
    run_id = report.run["run_id"]

    with ExperimentRegistry(db) as registry:
        record = registry.get_run(run_id)
        assert record.experiment_name == "agent-registry"
        assert record.status == "COMPLETED"
        assert record.config["agent"] is True
        assert record.config["data_source"] == "synthetic"
        assert record.config["paper_only"] is True
        assert record.dataset["source"] == "synthetic:apex"
        assert record.dataset["symbols"] == ["BTC/USD", "ETH/USD"]
        assert record.metrics["sharpe"] == pytest.approx(
            report.validation["sharpe_point_estimate"]
        )
        assert record.metrics["sharpe_ci_lower"] == pytest.approx(
            report.validation["sharpe_ci_lower"]
        )
        assert len(registry.list_runs(experiment_name="agent-registry")) == 1


def test_agent_rejects_invalid_configuration_without_recording(tmp_path) -> None:
    report = ResearchAgent(
        "agent-invalid",
        bars=20,
        registry_path=tmp_path / "registry.sqlite3",
    ).run()

    assert not report.ok
    assert report.stages == {}
    assert "bars must be at least 30" in (report.error or "")
    assert report.run is None

    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        assert registry.list_runs("agent-invalid") == []


def test_agent_is_long_only(tmp_path) -> None:
    report = ResearchAgent(
        "agent-short",
        allow_short=True,
        bars=300,
        n_bootstraps=100,
        registry_path=tmp_path / "registry.sqlite3",
    ).run()

    assert not report.ok
    assert "long-only" in (report.error or "")


def test_agent_passes_configured_costs_into_backtest(tmp_path, monkeypatch) -> None:
    captured: dict[str, object] = {}
    original = agent_module.run_backtest

    def spy(*args, **kwargs):
        captured.update(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(agent_module, "run_backtest", spy)

    report = ResearchAgent(
        "agent-costs",
        fee_bps=5.5,
        spread_bps=2.5,
        slippage_bps=1.25,
        bars=300,
        n_bootstraps=100,
        registry_path=tmp_path / "registry.sqlite3",
    ).run()

    assert report.ok, report.error
    cost_model = cast(CostModel, captured["cost_model"])
    assert cost_model.fee_bps == 5.5
    assert cost_model.spread_bps == 2.5
    assert cost_model.slippage_bps == 1.25


def test_cli_agent_run_records_json(tmp_path, capsys) -> None:
    from apex.cli import main

    db = tmp_path / "registry.sqlite3"
    exit_code = main(
        [
            "agent",
            "run",
            "--experiment",
            "cli-agent",
            "--strategy",
            "equal_weight",
            "--symbols",
            "BTC/USD",
            "ETH/USD",
            "--bars",
            "300",
            "--lookback",
            "20",
            "--n-bootstraps",
            "100",
            "--db",
            str(db),
        ]
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["run"] is not None

    with ExperimentRegistry(db) as registry:
        assert len(registry.list_runs(experiment_name="cli-agent")) == 1


def test_cli_agent_invalid_configuration_fails_closed(tmp_path, capsys) -> None:
    from apex.cli import main

    exit_code = main(
        [
            "agent",
            "run",
            "--experiment",
            "cli-invalid",
            "--bars",
            "20",
            "--db",
            str(tmp_path / "registry.sqlite3"),
        ]
    )
    assert exit_code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["run"] is None


def test_agent_rejects_unknown_strategy() -> None:
    with pytest.raises(AgentError):
        ResearchAgent("agent-bad-strategy", strategy="unknown", bars=300)