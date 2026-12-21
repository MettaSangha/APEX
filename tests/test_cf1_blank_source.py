"""Gate 4 C-F1: blank/malformed source provenance must not launder.

Pre-fix: load_panel/build_panel dropped blank (NaN) source entries, so
half-declared/half-blank and all-blank panels declared an eligible
local_file source; numeric sources were stringified into eligibility.
"""
from __future__ import annotations

import csv

import pandas as pd
import pytest

from apex.backtest.panel import build_panel, declared_panel_source
from apex.registry import ExperimentRegistry, RegistryError, _provenance_decision
from apex.tournament.research import load_panel


def _write_csv(tmp_path, sources):
    path = tmp_path / "bars.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        header = ["timestamp", "symbol", "timeframe", "open", "high",
                  "low", "close", "volume"]
        if sources is not None:
            header.append("source")
        writer.writerow(header)
        for i in range(4):
            row = [1704067200000 + i * 3600000, "AAA/USD", "1h",
                   100, 101, 99, 100.5, 10]
            if sources is not None:
                row.append(sources[i])
            writer.writerow(row)
    return path


INELIGIBLE = [
    ["binanceus", "binanceus", "", ""],          # half valid / half blank
    ["", "", "", ""],                            # all blank
    ["binanceus", "", "binanceus", ""],          # interleaved blank
    [" ", " ", " ", " "],                        # whitespace-only
    ["binanceus", "  ", "binanceus", "\t"],      # valid + whitespace
    ["\u00a0"] * 4,                              # NBSP-only
    ["\u200b"] * 4,                              # zero-width-only
    ["binanceus", "synthetic", "", "binanceus"], # valid+synthetic+blank
]


@pytest.mark.parametrize("sources", INELIGIBLE)
def test_blank_source_panel_ineligible(tmp_path, sources):
    panel = load_panel({"data_path": str(_write_csv(tmp_path, sources))})
    assert panel.provenance["source"] == "mixed"
    assert _provenance_decision(panel.provenance).eligible is False


def test_valid_source_panel_still_eligible(tmp_path):
    panel = load_panel({"data_path": str(_write_csv(tmp_path, ["binanceus"] * 4))})
    assert panel.provenance["source"] == "binanceus"
    assert _provenance_decision(panel.provenance).eligible is True


def test_no_source_column_default_unchanged(tmp_path):
    # Existing contract: absent column -> file path is declared source.
    panel = load_panel({"data_path": str(_write_csv(tmp_path, None))})
    assert panel.provenance["source"].endswith("bars.csv")
    assert _provenance_decision(panel.provenance).eligible is True


def _frame(sources):
    return pd.DataFrame({
        "timestamp": [1704067200000 + i * 3600000 for i in range(4)],
        "symbol": ["AAA/USD"] * 4, "timeframe": ["1h"] * 4,
        "open": [100.0] * 4, "high": [101.0] * 4, "low": [99.0] * 4,
        "close": [100.5] * 4, "volume": [10.0] * 4, "source": sources,
    })


@pytest.mark.parametrize("sources", [
    [None] * 4, [float("nan")] * 4, [123] * 4, [True] * 4, [1.5] * 4,
    [b"binanceus"] * 4, ["binanceus", None, "binanceus", None],
    ["binanceus", 123, "binanceus", 123], ["binanceus", True] * 2,
])
def test_malformed_source_frame_ineligible(sources):
    assert declared_panel_source(_frame(sources)) == "mixed"
    panel = build_panel(_frame(sources))
    assert panel.source == "mixed"
    assert panel.provenance["source"] == "mixed"


def test_declared_panel_source_contract():
    assert declared_panel_source(_frame(["binanceus"] * 4)) == "binanceus"
    assert declared_panel_source(_frame(["a", "b", "a", "b"])) == "mixed"
    no_col = _frame(["x"] * 4).drop(columns=["source"])
    assert declared_panel_source(no_col) is None
    assert build_panel(no_col).source == "mixed"  # pre-existing default


def test_blank_source_cannot_record_validated_or_promote(tmp_path):
    panel = load_panel({"data_path": str(_write_csv(
        tmp_path, ["binanceus", "binanceus", "", ""]))})
    registry = ExperimentRegistry(tmp_path / "registry.sqlite3")
    with registry:
        experiment = registry.create_experiment(name="cf1")
        before = registry.list_runs(experiment)
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment, config={"x": 1}, metrics={"sharpe": 1.5},
                dataset=dict(panel.provenance), status="VALIDATED",
                recorded_by="alice",
            )
        # Rejection leaves registry state unchanged.
        assert registry.list_runs(experiment) == before
        assert registry.best_run(experiment) is None
