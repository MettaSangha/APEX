"""Synthetic end-to-end path: panel -> backtest -> portfolio -> paper -> registry."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from apex.backtest.engine import run_backtest
from apex.backtest.panel import Panel, build_panel
from apex.backtest.signals import make_strategy
from apex.paper.engine import run_paper_backtest
from apex.portfolio import PortfolioEngine
from apex.registry import ExperimentRegistry


def _synthetic_panel(symbols: tuple[str, ...] = ("AAA", "BBB", "CCC"), bars: int = 120) -> Panel:
    frames = []
    for index, symbol in enumerate(symbols):
        rows = np.arange(bars)
        close = 100.0 + index * 2.0 + np.sin(rows / 7.0) * 2.0 + rows * 0.02
        frames.append(
            pd.DataFrame(
                {
                    "timestamp": pd.date_range("2024-01-01", periods=bars, freq="h"),
                    "open": close,
                    "high": close + 0.5,
                    "low": close - 0.5,
                    "close": close,
                    "volume": np.full(bars, 1000.0 + index),
                    "symbol": symbol,
                    "timeframe": "1h",
                }
            )
        )
    return build_panel(pd.concat(frames, ignore_index=True))


def test_synthetic_end_to_end_path_is_consistent(tmp_path) -> None:
    panel = _synthetic_panel()
    assert panel is not None

    momentum = make_strategy("momentum", lookback=20)
    backtest = run_backtest(
        panel,
        momentum,
        initial_equity=10_000.0,
        min_bars=21,
        strategy_name="momentum",
    )
    assert backtest.final_equity > 0
    assert len(backtest.summary()) >= 4

    portfolio = PortfolioEngine(
        panel.close,
        initial_cash=10_000.0,
        cost_bps=5.0,
        name="synthetic-equal-weight",
    )
    portfolio_result = portfolio.run_equal_weight()
    assert portfolio_result.final_equity > 0

    def buy_one_unit(prices: dict[str, float], context: object) -> list[object]:
        from apex.paper.models import Order

        return [Order(symbol=symbol, side="buy", quantity=1.0) for symbol in prices]

    paper = run_paper_backtest(panel, buy_one_unit, initial_cash=100_000.0)
    assert paper.equity is not None
    assert len(paper.fills) > 0
    assert paper.final_equity > 0

    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("synthetic-end-to-end")
        run_id = registry.record_run(
            experiment,
            config={
                "strategy": "momentum",
                "lookback": 20,
                "bars": len(panel),
                "initial_equity": 10_000.0,
            },
            metrics={
                "sharpe": float(backtest.summary()["sharpe"]),
                "final_equity": float(backtest.final_equity),
                "max_drawdown": float(backtest.summary()["max_drawdown"]),
                "paper_final_equity": float(paper.final_equity),
                "portfolio_final_equity": float(portfolio_result.final_equity),
            },
            dataset=panel,
            status="COMPLETED",
        )
        recorded = registry.get_run(run_id)
        assert recorded.status == "COMPLETED"
        assert recorded.config["strategy"] == "momentum"
        assert float(recorded.metrics["final_equity"]) == pytest.approx(
            float(backtest.final_equity)
        )