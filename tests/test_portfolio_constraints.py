"""Regression tests for constrained long-only portfolio construction."""

from __future__ import annotations

import pandas as pd
import pytest

from apex.portfolio import apply_constraints, rebalance_portfolio


def test_max_weight_cap_leaves_cash_when_it_cannot_be_reconciled():
    weights = apply_constraints({"A": 0.9, "B": 0.1}, max_weight=0.4)

    assert weights["A"] == pytest.approx(0.4)
    assert weights["B"] == pytest.approx(0.1)
    assert weights.sum() == pytest.approx(0.5)
    assert weights.max() <= 0.4 + 1e-12


def test_max_weight_cap_concentrates_remaining_exposure_across_other_names():
    weights = apply_constraints(
        {"A": 0.9, "B": 0.05, "C": 0.05},
        max_weight=0.4,
    )

    assert weights["A"] == pytest.approx(0.4)
    assert weights["B"] == pytest.approx(0.3)
    assert weights["C"] == pytest.approx(0.3)
    assert weights.sum() == pytest.approx(1.0)
    assert weights.max() <= 0.4 + 1e-12


def test_max_position_cap_leaves_cash_when_it_cannot_be_reconciled():
    weights = apply_constraints(
        {"A": 1.0, "B": 1.0, "C": 1.0},
        max_position=0.2,
    )

    assert weights["A"] == pytest.approx(0.2)
    assert weights["B"] == pytest.approx(0.2)
    assert weights["C"] == pytest.approx(0.2)
    assert weights.sum() == pytest.approx(0.6)
    assert weights.max() <= 0.2 + 1e-12


def test_max_position_cap_does_not_trim_holdings_that_fit():
    weights = apply_constraints(
        {"A": 1.0, "B": 1.0, "C": 1.0},
        max_position=0.4,
    )

    assert weights["A"] == pytest.approx(1 / 3)
    assert weights["B"] == pytest.approx(1 / 3)
    assert weights["C"] == pytest.approx(1 / 3)
    assert weights.sum() == pytest.approx(1.0)


def test_max_gross_binds_when_no_per_name_cap_is_present():
    weights = apply_constraints(
        {"A": 1.0, "B": 1.0, "C": 1.0},
        max_gross=0.5,
    )

    assert weights["A"] == pytest.approx(1 / 6)
    assert weights["B"] == pytest.approx(1 / 6)
    assert weights["C"] == pytest.approx(1 / 6)
    assert weights.sum() == pytest.approx(0.5)


def test_max_position_and_gross_caps_are_both_enforced():
    weights = apply_constraints(
        {"A": 1.0, "B": 1.0, "C": 1.0},
        max_position=0.25,
        max_gross=0.5,
    )

    assert weights.max() <= 0.25 + 1e-12
    assert weights.abs().sum() == pytest.approx(0.5)


def test_infeasible_min_weight_fails_closed():
    with pytest.raises(Exception, match="min_weight.*infeasible"):
        apply_constraints(
            {"A": 0.9, "B": 0.05, "C": 0.05},
            min_weight=0.4,
        )


def test_rebalance_portfolio_respects_max_weight_cap():
    weights = rebalance_portfolio(
        {"A": 0.5, "B": 0.5},
        {"A": 0.9, "B": 0.1},
        max_weight=0.4,
    )

    assert weights["A"] == pytest.approx(0.4)
    assert weights["B"] == pytest.approx(0.1)
    assert weights.sum() == pytest.approx(0.5)

def test_portfolio_engine_max_position_holds_cash_when_cap_binds():
    import pandas as pd
    from apex.portfolio import PortfolioEngine

    prices = pd.DataFrame(
        {"A": [10.0, 10.0], "B": [10.0, 10.0]},
        index=pd.date_range("2020-01-01", periods=2, freq="D"),
    )
    targets = pd.DataFrame(
        {"A": [0.5, 1.0], "B": [0.5, 0.0]},
        index=prices.index,
    )
    engine = PortfolioEngine(
        prices,
        target_weights=targets,
        max_position=0.4,
        cost_bps=0.0,
    )

    result = engine.run()
    assert result.weights.iloc[0].max() <= 0.4 + 1e-12
    assert result.weights.iloc[1].max() <= 0.4 + 1e-12
    assert result.exposure.iloc[0] < 1.0 - 1e-9


def test_portfolio_engine_turnover_is_one_way_around_equity():
    import pandas as pd
    from apex.portfolio import PortfolioEngine

    prices = pd.DataFrame(
        {"A": [10.0, 10.0], "B": [10.0, 10.0]},
        index=pd.date_range("2020-01-01", periods=2, freq="D"),
    )
    targets = pd.DataFrame(
        {"A": [1.0, 0.0], "B": [0.0, 1.0]},
        index=prices.index,
    )
    engine = PortfolioEngine(
        prices,
        initial_cash=10_000.0,
        target_weights=targets,
        cost_bps=0.0,
    )

    result = engine.run()
    assert result.total_turnover == pytest.approx(2.0)
