"""APEX agents.

Agents are deterministic pipelines that produce research evidence.  They do
not trade, place orders, or read market data from the network unless a future
module is explicitly given that capability; this package is deliberately
limited to synthetic data and local computation.

The stage list is part of the contract: a run is not successful unless every
stage reached ``completed``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from ..backtest.costs import CostModel
from ..backtest.engine import RiskConfig, run_backtest
from ..backtest.metrics import periods_per_year
from ..backtest.panel import build_panel, synthetic_bars
from ..backtest.signals import make_strategy
from ..registry import ExperimentRegistry
from ..validation import bootstrap_sharpe_confidence_interval

__all__ = [
    "DEFAULT_REGISTRY_PATH",
    "PAPER_ONLY",
    "AgentError",
    "AgentReport",
    "ResearchAgent",
]

DEFAULT_REGISTRY_PATH = "data/apex_registry.sqlite3"
PAPER_ONLY = True


class AgentError(ValueError):
    """Raised when the requested agent configuration is invalid."""


@dataclass
class AgentReport:
    """Serialisable result of an agent run."""

    ok: bool
    experiment: str
    strategy: str
    params: dict[str, Any]
    stages: dict[str, str] = field(default_factory=dict)
    validation: dict[str, Any] = field(default_factory=dict)
    run: dict[str, Any] | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "experiment": self.experiment,
            "strategy": self.strategy,
            "params": self.params,
            "stages": self.stages,
            "validation": self.validation,
            "run": self.run,
            "error": self.error,
        }


class ResearchAgent:
    """Run a bounded, local research study and record the result.

    The agent follows a fixed order: validate the plan, generate explicitly
    synthetic bars, build a timestamp-aligned panel, run the paper-only
    backtest, compute statistical evidence, and append one immutable registry
    record.  It never contacts a market-data provider and never executes.
    """

    def __init__(
        self,
        experiment: str,
        strategy: str = "momentum",
        *,
        symbols: Sequence[str] = ("BTC/USD",),
        timeframe: str = "1h",
        bars: int = 600,
        lookback: int = 20,
        initial_equity: float = 10_000.0,
        fee_bps: float = 2.0,
        spread_bps: float = 0.5,
        slippage_bps: float = 1.0,
        max_weight: float = 1.0,
        max_leverage: float = 1.0,
        allow_short: bool = False,
        seed: int = 7,
        n_bootstraps: int = 300,
        alpha: float = 0.05,
        registry_path: str | Path = DEFAULT_REGISTRY_PATH,
    ) -> None:
        if not isinstance(experiment, str) or not experiment.strip():
            raise AgentError("experiment must be a non-empty string")
        if len(experiment) > 128:
            raise AgentError("experiment must be at most 128 characters")
        self.experiment = experiment.strip()
        self.strategy = strategy
        if self.strategy.strip().lower() not in {"momentum", "equal_weight"}:
            raise AgentError(
                "strategy must be 'momentum' or 'equal_weight' for the research agent"
            )
        self.timeframe = timeframe
        self.bars = bars
        self.lookback = lookback
        self.initial_equity = initial_equity
        self.fee_bps = fee_bps
        self.spread_bps = spread_bps
        self.slippage_bps = slippage_bps
        self.max_weight = max_weight
        self.max_leverage = max_leverage
        self.allow_short = allow_short
        self.seed = seed
        self.n_bootstraps = n_bootstraps
        self.alpha = alpha
        self.registry_path = Path(registry_path)

        if not symbols:
            raise AgentError("at least one symbol is required")
        symbol_values = tuple(str(symbol).strip() for symbol in symbols)
        if any(not symbol for symbol in symbol_values):
            raise AgentError("symbols must be non-empty strings")
        if len(set(symbol_values)) != len(symbol_values):
            raise AgentError("symbols must be unique")
        if len(symbol_values) > 20:
            raise AgentError("at most 20 symbols are supported per agent run")
        self.symbols = symbol_values

    def _params(self) -> dict[str, Any]:
        return {
            "mode": "paper",
            "data": "synthetic",
            "experiment": self.experiment,
            "strategy": self.strategy,
            "symbols": list(self.symbols),
            "timeframe": self.timeframe,
            "bars": self.bars,
            "lookback": self.lookback,
            "initial_equity": self.initial_equity,
            "fee_bps": self.fee_bps,
            "spread_bps": self.spread_bps,
            "slippage_bps": self.slippage_bps,
            "max_weight": self.max_weight,
            "max_leverage": self.max_leverage,
            "allow_short": self.allow_short,
            "seed": self.seed,
            "n_bootstraps": self.n_bootstraps,
            "alpha": self.alpha,
        }

    def _validate(self) -> None:
        if self.bars < 30:
            raise AgentError("bars must be at least 30")
        if self.lookback < 1 or self.lookback >= self.bars - 2:
            raise AgentError("lookback must be at least 1 and leave at least two bars")
        if not math.isfinite(self.initial_equity) or self.initial_equity <= 0:
            raise AgentError("initial_equity must be positive and finite")
        for name, value in (
            ("fee_bps", self.fee_bps),
            ("spread_bps", self.spread_bps),
            ("slippage_bps", self.slippage_bps),
        ):
            if not math.isfinite(value) or value < 0:
                raise AgentError(f"{name} must be non-negative and finite")
        if not (0 < self.max_weight <= 1.0):
            raise AgentError("max_weight must be in (0, 1]")
        if not self.max_leverage >= self.max_weight:
            raise AgentError("max_leverage must be >= max_weight")
        if not self.n_bootstraps >= 2 or self.n_bootstraps > 10_000:
            raise AgentError("n_bootstraps must be between 2 and 10000")
        if not (0.0 < self.alpha < 0.5):
            raise AgentError("alpha must be in (0, 0.5)")
        if self.allow_short:
            raise AgentError("the research agent is long-only")
        if self.strategy.strip().lower() not in {"momentum", "equal_weight"}:
            raise AgentError(
                "strategy must be 'momentum' or 'equal_weight' for the research agent"
            )
        # Catch invalid strategy names before data generation so the failure
        # is reported as a plan error rather than a backtest error.
        make_strategy(self.strategy, lookback=self.lookback)

    def _run_stages(self) -> tuple[Any, dict[str, Any], dict[str, Any]]:
        bars = pd.concat(
            [
                synthetic_bars(
                    bars=self.bars,
                    symbol=symbol,
                    timeframe=self.timeframe,
                    seed=self.seed + 101 * index,
                    drift=0.00015 + 0.00001 * index,
                    volatility=0.008 + 0.001 * index,
                )
                for index, symbol in enumerate(self.symbols)
            ],
            ignore_index=True,
        )
        panel = build_panel(bars, symbols=self.symbols, align="intersection")
        strategy = make_strategy(self.strategy, lookback=self.lookback)
        result = run_backtest(
            panel,
            strategy,
            cost_model=CostModel(
                fee_bps=self.fee_bps,
                spread_bps=self.spread_bps,
                slippage_bps=self.slippage_bps,
            ),
            initial_equity=self.initial_equity,
            risk_config=RiskConfig(
                max_weight=self.max_weight,
                max_leverage=self.max_leverage,
                allow_short=self.allow_short,
            ),
            min_bars=self.lookback + 1,
            strategy_name=self.strategy,
            strategy_version="1.0.0",
        )

        returns = result.returns[symbols_column_list(result)].dropna()
        if returns.empty:
            raise ValueError("no returns are available for validation")
        portfolio_returns = returns.mean(axis=1)
        sharpe = float(result.metrics.get("sharpe", 0.0))
        bootstrap = bootstrap_sharpe_confidence_interval(
            portfolio_returns,
            n_bootstraps=self.n_bootstraps,
            alpha=self.alpha,
            seed=self.seed,
            periods_per_year=periods_per_year(list(result.panel.timestamps)),
            method="stationary",
        )
        validation = {
            "status": "STATISTICAL_ONLY",
            "note": "Synthetic data; this is pipeline evidence, not market evidence.",
            "n_observations": len(portfolio_returns),
            "sharpe_point_estimate": sharpe,
            "sharpe_ci_lower": float(bootstrap["lower"]),
            "sharpe_ci_upper": float(bootstrap["upper"]),
            "bootstrap_method": "stationary",
            "bootstrap_seed": self.seed,
            "alpha": self.alpha,
        }
        config = {
            **result.config,
            "agent": True,
            "symbols": list(self.symbols),
            "data_source": "synthetic",
            "paper_only": True,
        }
        return result, config, validation

    def run(self) -> AgentReport:
        stages: dict[str, str] = {}
        params = self._params()
        try:
            self._validate()
            stages["plan"] = "completed"

            result, config, validation = self._run_stages()
            stages["data"] = "completed"
            stages["backtest"] = "completed"
            stages["validate"] = "completed"

            registry = ExperimentRegistry(self.registry_path)
            registry.ensure_experiment(self.experiment)
            run_id = registry.record_run(
                self.experiment,
                config=config,
                metrics={
                    "sharpe": result.metrics.get("sharpe"),
                    "total_return": result.total_return,
                    "max_drawdown": result.metrics.get("max_drawdown"),
                    "final_equity": result.final_equity,
                    "trade_count": len(result.trades),
                    "sharpe_ci_lower": validation["sharpe_ci_lower"],
                    "sharpe_ci_upper": validation["sharpe_ci_upper"],
                },
                dataset=result.panel.provenance,
                notes="; ".join(result.notes),
                seed=self.seed,
            )
            stages["record"] = "completed"
            record = registry.get_run(run_id)
            return AgentReport(
                ok=True,
                experiment=self.experiment,
                strategy=self.strategy,
                params=params,
                stages=stages,
                validation=validation,
                run=record.to_dict(),
            )
        except Exception as exc:  # report a failed pipeline, never a partial success
            return AgentReport(
                ok=False,
                experiment=self.experiment,
                strategy=self.strategy,
                params=params,
                stages=stages,
                error=f"{type(exc).__name__}: {exc}",
            )


def symbols_column_list(result: Any) -> list[str]:
    """Return the portfolio symbol columns in a stable order."""
    return list(result.returns.columns)