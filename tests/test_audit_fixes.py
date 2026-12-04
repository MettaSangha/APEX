"""Regression tests for the read-only audit fixes."""

from __future__ import annotations

import math

import pandas as pd
import pytest

from apex.tournament.pipeline import _cycle_id, _default_config
from apex.tournament.research import PERIODS_PER_YEAR, volatility_target
from apex.tournament.stats import multiple_testing


def test_multiple_testing_fails_closed_when_folds_are_insufficient() -> None:
    result = multiple_testing({"A": [1.0, 2.0], "B": [-1.0, -2.0]}, min_folds=3)
    assert result["evaluated"] is False
    assert set(result["not_evaluated"]) == {"A", "B"}
    assert result["p_values"]["A"] == 1.0
    assert result["rejected_holm_bh"] == []


def test_multiple_testing_evaluates_with_enough_folds() -> None:
    result = multiple_testing({"A": [0.1, 0.2, 0.3]}, min_folds=3)
    assert result["evaluated"] is True
    assert result["not_evaluated"] == []


def test_cycle_id_includes_risk_stress_and_dsr_knobs() -> None:
    base = _default_config({"cycle": 1, "folds": 6})
    base_id = _cycle_id(base)
    changes = {
        "min_folds": 2,
        "cost_stress_multiplier": 3.0,
        "min_validation_dsr": 0.5,
        "max_pbo": 0.9,
        "max_drawdown": -0.5,
        "max_cvar_95": -0.1,
        "min_worst_bar": -0.1,
        "min_stress_sharpe": 0.1,
    }
    for key, value in changes.items():
        assert _cycle_id({**base, key: value}) != base_id, key


class _History:
    def __init__(self, close: pd.DataFrame) -> None:
        self.close = close

    def symbols(self) -> list[str]:
        return list(self.close.columns)


def test_volatility_target_uses_hourly_annualization() -> None:
    close = pd.DataFrame(
        {"BTC": [100 * (1.01 if i % 2 == 0 else 0.99) for i in range(100)]}
    )
    returns = close["BTC"].pct_change().dropna().tail(20)
    expected = 0.20 / (returns.std(ddof=1) * math.sqrt(PERIODS_PER_YEAR))
    weight = volatility_target(
        _History(close), target_volatility=0.20, lookback=20, cap=1.0
    )["BTC"]
    assert weight == pytest.approx(expected)
    assert weight < 0.5