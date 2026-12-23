"""Integration test: research reports carry cost-aware strategy metrics."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

import pytest

from apex.config import load_config
from apex.data.synthetic import SyntheticMarketDataClient
from apex.data.store import LocalDataStore
from apex.research.engine import run_research


def _synthetic_config():
    config = load_config("config.toml")
    return replace(
        config,
        research=replace(
            config.research,
            start=datetime(2024, 1, 1, tzinfo=timezone.utc),
            end=datetime(2024, 1, 31, 23, 0, 0, tzinfo=timezone.utc),
            n_folds=2,
            min_train_bars=200,
        ),
    )


def test_run_research_attaches_cost_aware_strategy(tmp_path):
    report = run_research(
        _synthetic_config(),
        client=SyntheticMarketDataClient(symbol="BTC/USD", timeframe="1h"),
        store=LocalDataStore(":memory:"),
        out_dir=tmp_path,
        model_name="logistic_regression",
        config_path=None,
    )

    pooled = report["splits"]["walk_forward"]["pooled_test"]
    strategy = pooled["strategy"]

    assert strategy["cost_bps_per_side"] == 9.0
    assert strategy["round_trip_bps"] == 18.0
    assert strategy["rows"] == pooled["rows"]
    assert strategy["net_mean_bps"] == pytest.approx(
        strategy["gross_mean_bps"] - strategy["cost_mean_bps"]
    )
    assert strategy["net_ci95_low_bps"] <= strategy["net_ci95_high_bps"]
    for fold in report["splits"]["walk_forward"]["folds"]:
        assert "strategy" in fold
        assert fold["strategy"]["round_trip_bps"] == 18.0