from __future__ import annotations

import pandas as pd
import pytest

from apex.backtest.panel import build_panel
from apex.registry import (
    ExperimentRegistry,
    InvalidPromotion,
    RunAlreadyExists,
    RunNotFound,
)


def _panel(symbols: list[str] = ("AAA", "BBB")):
    frames = []
    for index, symbol in enumerate(symbols):
        frame = pd.DataFrame(
            {
                "timestamp": pd.date_range("2024-01-01", periods=24, freq="h"),
                "open": [100.0 + index + i for i in range(24)],
                "high": [101.0 + index + i for i in range(24)],
                "low": [99.0 + index + i for i in range(24)],
                "close": [100.5 + index + i for i in range(24)],
                "volume": [1000.0 + i for i in range(24)],
                "symbol": symbol,
                "timeframe": "1h",
            }
        )
        frames.append(frame)
    return build_panel(pd.concat(frames, ignore_index=True))


def test_registry_records_immutable_runs_and_configs(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("momentum", owner="metta")
        config = {"lookback": 20, "cost_bps": 2.0}
        dataset = _panel()

        first = registry.record_run(
            experiment,
            config=config,
            metrics={"sharpe": 1.0, "validation": {"status": "PASS"}},
            dataset=dataset,
            seed=7,
        )
        second = registry.record_run(
            experiment,
            config=config,
            metrics={"sharpe": 1.1, "validation": {"status": "PASS"}},
            dataset=dataset,
            seed=7,
        )

        assert first != second
        assert registry.get_run(first).attempt == 1
        assert registry.get_run(second).attempt == 2
        assert registry.get_run(first).metrics["sharpe"] == 1.0
        assert registry.get_run(second).metrics["sharpe"] == 1.1
        assert registry.get_run(first).config_hash == registry.get_run(second).config_hash
        assert registry.get_run(first).dataset_fingerprint == registry.get_run(second).dataset_fingerprint

        with pytest.raises(RunAlreadyExists):
            registry.record_run(
                experiment,
                run_id=first,
                config=config,
                metrics={"sharpe": 9.0},
                dataset=dataset,
            )


def test_registry_rejects_unknown_experiment_and_run(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        with pytest.raises(Exception):
            registry.record_run(
                "missing",
                config={"x": 1},
                metrics={"sharpe": 1.0},
                dataset=_panel(),
            )
        with pytest.raises(RunNotFound):
            registry.get_run("missing")


def test_registry_requires_approval_and_validation(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("validation")
        run_id = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 1.0},
            dataset=_panel(),
            status="COMPLETED",
        )
        with pytest.raises(InvalidPromotion):
            registry.promote(run_id, approved_by="metta", approval_ref="ref-1")
        validated = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 1.0, "validation": {"status": "PASS"}},
            dataset=_panel(),
            status="VALIDATED",
        )
        promoted = registry.promote(
            validated, approved_by="metta", approval_ref="ref-1", reason="checked"
        )
        assert registry.is_promoted(validated)
        assert promoted.approved_by == "metta"


def test_registry_promotion_rejects_bad_approval(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("approval")
        run_id = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 1.0},
            dataset=_panel(),
            status="VALIDATED",
        )
        with pytest.raises(InvalidPromotion):
            registry.promote(run_id, approved_by="", approval_ref="ref")
        with pytest.raises(InvalidPromotion):
            registry.promote(run_id, approved_by="metta", approval_ref="")


def test_registry_compare_and_best_run(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("compare")
        ids = []
        for value in (1.0, 2.0, 3.0):
            ids.append(
                registry.record_run(
                    experiment,
                    config={"value": value},
                    metrics={"sharpe": value, "validation": {"status": "PASS"}},
                    dataset=_panel(),
                    status="VALIDATED",
                )
            )
        rows = registry.compare(ids)
        assert [row["metrics"]["sharpe"] for row in rows] == [1.0, 2.0, 3.0]
        assert registry.best_run(experiment, metric="sharpe").metrics["sharpe"] == 3.0
        assert registry.best_run(experiment, metric="sharpe", maximize=False).metrics["sharpe"] == 1.0