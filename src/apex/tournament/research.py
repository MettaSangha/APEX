"""Hypothesis library and strategy construction for APEX research."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping

import numpy as np
import pandas as pd

from ..backtest.engine import BacktestError, run_backtest
from ..backtest.panel import (
    Panel,
    build_panel,
    declared_panel_source,
    fingerprint_bars,
    normalize_bars,
)
from ..backtest.signals import (
    BacktestStrategyError,
    make_strategy,
    mean_reversion,
    momentum,
    moving_average_cross,
)
from ..backtest.costs import CostModel
from ..backtest.engine import RiskConfig
from . import stats as stats_lib


PERIODS_PER_YEAR = 8760  # synthetic/public 1-hour bars


@dataclass(frozen=True)
class Hypothesis:
    id: str
    title: str
    family: str
    statement: str
    math: str
    rationale: str
    falsification: str
    candidate_id: str
    strategy_kind: str
    params: tuple[tuple[str, Any], ...] = ()
    is_baseline: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "family": self.family,
            "statement": self.statement,
            "math": self.math,
            "rationale": self.rationale,
            "falsification": self.falsification,
            "candidate_id": self.candidate_id,
            "strategy_kind": self.strategy_kind,
            "params": dict(self.params),
            "is_baseline": self.is_baseline,
        }


@dataclass(frozen=True)
class Variant:
    id: str
    hypothesis_id: str
    name: str
    strategy_kind: str
    params: dict[str, Any]
    is_baseline: bool = False

    def params_key(self) -> str:
        return json.dumps(self.params, sort_keys=True, separators=(",", ":"))


def _history(close: pd.DataFrame, symbol: str) -> pd.Series:
    return close[symbol].astype(float)


def xs_momentum(history, top_k: int = 2, lookback: int = 20) -> float | dict[str, float]:
    """Equal-weight the top-k symbols by the trailing lookback return."""
    history_view = history
    if not history_view.symbols():
        return {}
    scores: dict[str, float] = {}
    for symbol in history_view.symbols():
        close = _history(history_view.close, symbol)
        if len(close) < lookback + 1:
            scores[symbol] = float("-inf")
            continue
        past = float(close.iloc[-1 - lookback])
        current = float(close.iloc[-1])
        if past <= 0:
            scores[symbol] = float("-inf")
        else:
            scores[symbol] = current / past - 1.0
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    selected = [symbol for symbol, score in ranked if math.isfinite(score) and score > 0][: max(1, int(top_k))]
    if not selected:
        return {symbol: 0.0 for symbol in history_view.symbols()}
    weight = 1.0 / len(selected)
    return {symbol: (weight if symbol in selected else 0.0) for symbol in history_view.symbols()}


def gap_reversal(history, lookback: int = 20, threshold: float = 0.02) -> float | dict[str, float]:
    """Long only when the prior close-to-close return is at most -threshold."""
    weights: dict[str, float] = {}
    for symbol in history.symbols():
        close = _history(history.close, symbol)
        if len(close) < lookback + 1:
            weights[symbol] = 0.0
            continue
        past = float(close.iloc[-1 - lookback])
        current = float(close.iloc[-1])
        weights[symbol] = 1.0 if past > 0 and current / past - 1.0 <= -threshold else 0.0
    return weights


def volatility_target(
    history,
    target_volatility: float = 0.20,
    lookback: int = 20,
    cap: float = 1.0,
) -> float | dict[str, float]:
    """Scale exposure so trailing realized volatility is at most the target."""
    weights: dict[str, float] = {}
    for symbol in history.symbols():
        close = _history(history.close, symbol)
        if len(close) < lookback + 1:
            weights[symbol] = 0.0
            continue
        returns = close.pct_change(fill_method=None).dropna()
        volatility = float(returns.tail(lookback).std(ddof=1) * math.sqrt(PERIODS_PER_YEAR))
        if not math.isfinite(volatility) or volatility <= 0:
            weights[symbol] = 0.0
            continue
        weights[symbol] = float(min(float(cap), float(target_volatility) / volatility))
    return weights


def regime_trend(
    history,
    fast: int = 20,
    slow: int = 60,
    volatility_cap: float = 0.08,
) -> float | dict[str, float]:
    """Trend only while trailing realized volatility is below the cap."""
    weights: dict[str, float] = {}
    for symbol in history.symbols():
        close = _history(history.close, symbol)
        if len(close) < max(fast, slow) + 1:
            weights[symbol] = 0.0
            continue
        fast_ma = float(close.iloc[-fast:].mean())
        slow_ma = float(close.iloc[-slow:].mean())
        returns = close.pct_change(fill_method=None).dropna()
        volatility = float(returns.tail(20).std(ddof=1) * math.sqrt(PERIODS_PER_YEAR))
        if not all(math.isfinite(value) for value in (fast_ma, slow_ma, volatility)):
            weights[symbol] = 0.0
            continue
        weights[symbol] = 1.0 if (fast_ma > slow_ma and volatility < float(volatility_cap)) else 0.0
    return weights


def equal_weight(history) -> float | dict[str, float]:
    """Equal-weight every symbol in the panel (buy-and-hold benchmark)."""
    symbols = history.symbols()
    if not symbols:
        return {}
    weight = 1.0 / len(symbols)
    return {symbol: weight for symbol in symbols}


_CUSTOM_STRATEGIES: dict[str, Callable[[Any], float | dict[str, float]]] = {
    "xs_momentum": xs_momentum,
    "gap_reversal": gap_reversal,
    "volatility_target": volatility_target,
    "regime_trend": regime_trend,
    "equal_weight": equal_weight,
}


def _strategy_for(variant: Variant) -> Callable[[Any], float | dict[str, float]]:
    if variant.strategy_kind in _CUSTOM_STRATEGIES:
        params = dict(variant.params)

        def strategy(history, _params=params):
            return _CUSTOM_STRATEGIES[variant.strategy_kind](history, **_params)

        return strategy
    if variant.strategy_kind in {
        "moving_average_cross",
        "momentum",
        "mean_reversion",
    }:
        return make_strategy(variant.strategy_kind, **variant.params)
    raise BacktestStrategyError(f"unknown strategy kind {variant.strategy_kind!r}")


def build_hypotheses() -> list[Hypothesis]:
    """The hypothesis set is versioned and duplicated detection reads this list."""
    return [
        Hypothesis(
            id="H-ALPHA-001",
            title="20/60 moving-average trend",
            family="trend",
            statement="A 20/60 moving-average crossover selects a long-only portfolio that earns positive returns after costs.",
            math="w_i(t)=1 if C_i(t)>MA_20(C_i)(t) and MA_20(C_i)(t)>MA_60(C_i)(t), else 0; weights are equal across selected symbols.",
            rationale="Trend persistence is a documented asset-class phenomenon; a crossover is a simple, tradeable filter rather than a return-maximizing fit.",
            falsification="The selected configuration has non-positive pooled OOS Sharpe after costs, or fewer than 60% of folds with positive net Sharpe.",
            candidate_id="C-001",
            strategy_kind="moving_average_cross",
            params=(("fast", 20), ("slow", 60)),
        ),
        Hypothesis(
            id="H-ALPHA-002",
            title="20-bar oversold reversal",
            family="mean_reversion",
            statement="Buying symbols whose 20-bar close is more than 2 standard deviations below their recent mean earns positive net returns.",
            math="w_i(t)=1 if (C_i(t)-mean_20(C_i)(t))/std_20(C_i)(t) < -2.0, else 0; equal weight across selected symbols.",
            rationale="Short-term dislocation and liquidity-driven selling can reverse, particularly in liquid synthetic/high-volume assets.",
            falsification="No positive net OOS Sharpe, or the effect disappears when the threshold is tightened from 2.0 to 2.5.",
            candidate_id="C-002",
            strategy_kind="mean_reversion",
            params=(("lookback", 20), ("zscore", 2.0)),
        ),
        Hypothesis(
            id="H-ALPHA-003",
            title="Cross-sectional 20-day momentum",
            family="cross_sectional",
            statement="The two strongest 20-day return symbols earn positive net returns versus the equal-weight benchmark.",
            math="rank_i = rank_20(C_i(t)/C_i(t-20)); w_i(t)=1/2 for the top 2 ranks, else 0.",
            rationale="Relative strength can persist when investors reallocate across assets; it is distinct from absolute time-series momentum.",
            falsification="The top-half selection has negative pooled net Sharpe or a PBO above 0.50.",
            candidate_id="C-003",
            strategy_kind="xs_momentum",
            params=(("lookback", 20), ("top_k", 2)),
        ),
        Hypothesis(
            id="H-ALPHA-004",
            title="Negative gap reversal",
            family="microstructure",
            statement="Buying after a 20-bar close-to-close return of at most -2% earns positive next-bar returns.",
            math="w_i(t)=1 if C_i(t)/C_i(t-20)-1 <= -0.02, else 0; exit at the following close.",
            rationale="Exogenous news or liquidity gaps can overreact; a small, bounded reversal is testable without a microstructure feed.",
            falsification="Fewer than 20 trades, no positive net Sharpe, or no positive return in at least 4 of 6 folds.",
            candidate_id="C-004",
            strategy_kind="gap_reversal",
            params=(("lookback", 20), ("threshold", 0.02)),
        ),
        Hypothesis(
            id="H-ALPHA-005",
            title="20% annualized volatility targeting",
            family="volatility",
            statement="Scaling a 1.0 exposure so that 20-bar realized volatility is at most 20% annualized improves risk-adjusted returns.",
            math="w_i(t)=min(1, 0.20/(sigma_20,i(t)*sqrt(365))), where sigma is the 20-bar standard deviation of close returns.",
            rationale="Risk budgeting should target a constant volatility; this tests whether volatility-scaled exposure adds value versus a fixed 1.0 exposure.",
            falsification="The scaled variant has lower net Sharpe than the equal-weight benchmark or worse tail losses.",
            candidate_id="C-005",
            strategy_kind="volatility_target",
            params=(("target_volatility", 0.20), ("lookback", 20), ("cap", 1.0)),
        ),
        Hypothesis(
            id="H-ALPHA-006",
            title="Trend in low realized-volatility regimes",
            family="regime",
            statement="A 20/60 trend filter earns positive net returns only while 20-bar realized volatility is below 8% annualized.",
            math="w_i(t)=1 if MA_20(C_i)(t)>MA_60(C_i)(t) and sigma_20,i(t)<0.08, else 0.",
            rationale="Trend is weaker in stressed, high-volatility periods; conditioning the trend filter is a regime-aware variant.",
            falsification="The low-vol regime does not outperform the unconditional trend variant, or the high-vol regime is not worse.",
            candidate_id="C-006",
            strategy_kind="regime_trend",
            params=(("fast", 20), ("slow", 60), ("volatility_cap", 0.08)),
        ),
    ]


def build_variants(hypotheses: list[Hypothesis]) -> list[Variant]:
    variants: list[Variant] = []
    grids: dict[str, list[dict[str, Any]]] = {
        "moving_average_cross": [
            {"fast": 10, "slow": 30},
            {"fast": 20, "slow": 60},
            {"fast": 40, "slow": 100},
            {"fast": 5, "slow": 20},
        ],
        "mean_reversion": [
            {"lookback": 10, "zscore": 1.5},
            {"lookback": 20, "zscore": 2.0},
            {"lookback": 40, "zscore": 2.5},
        ],
        "xs_momentum": [
            {"lookback": 10, "top_k": 1},
            {"lookback": 20, "top_k": 2},
            {"lookback": 40, "top_k": 3},
        ],
        "gap_reversal": [
            {"lookback": 20, "threshold": 0.01},
            {"lookback": 20, "threshold": 0.02},
            {"lookback": 20, "threshold": 0.03},
        ],
        "volatility_target": [
            {"target_volatility": 0.10, "lookback": 20, "cap": 1.0},
            {"target_volatility": 0.20, "lookback": 20, "cap": 1.0},
            {"target_volatility": 0.30, "lookback": 20, "cap": 1.0},
        ],
        "regime_trend": [
            {"fast": 10, "slow": 30, "volatility_cap": 0.06},
            {"fast": 20, "slow": 60, "volatility_cap": 0.08},
            {"fast": 40, "slow": 100, "volatility_cap": 0.10},
        ],
    }
    for hypothesis in hypotheses:
        if hypothesis.is_baseline:
            continue
        params_grid = grids.get(hypothesis.strategy_kind, [dict(hypothesis.params)])
        for index, params in enumerate(params_grid, start=1):
            variants.append(
                Variant(
                    id=f"V-{hypothesis.id.split('-')[-1]}-{index:02d}",
                    hypothesis_id=hypothesis.id,
                    name=f"{hypothesis.title} [{json.dumps(params, sort_keys=True)}]",
                    strategy_kind=hypothesis.strategy_kind,
                    params=params,
                )
            )
    return variants


def load_panel(config: Mapping[str, Any]) -> Panel:
    """Load a public-data panel or an explicitly synthetic panel.

    No API keys or private data are read.  A local parquet/csv path is accepted
    only when it contains the canonical OHLCV columns.
    """
    data_path = config.get("data_path")
    if data_path:
        path = str(data_path)
        if str(path).lower().endswith(".parquet"):
            try:
                frame = pd.read_parquet(path)
            except ImportError as exc:  # pragma: no cover - environment dependent
                raise RuntimeError("parquet support requires pyarrow or fastparquet") from exc
        else:
            frame = pd.read_csv(path)
        normalized = normalize_bars(frame)
        panel = build_panel(normalized)
        # APEX-002: declared bar sources must survive into
        # provenance so the canonical decision can cap the
        # lifecycle: multi-source bars (which can include synthetic
        # rows) declare "mixed", a single declared source declares
        # itself; overwriting either with the file path would
        # launder ambiguous/synthetic provenance into declared-real
        # local_file evidence. No source column: the file path is
        # the declared source, as before.
        # C-F1: a present source column with any blank/missing/
        # malformed entry declares "mixed" (ineligible); blanks are
        # never dropped to launder the remainder. Only a wholly
        # absent source column keeps the file-path default.
        declared = declared_panel_source(normalized)
        declared_source = declared if declared is not None else path
        provenance = {
            "source_type": "local_file",
            "source": declared_source,
            "path": path,
            "source_sha256": _sha256_file(path),
            "rows": int(len(normalized)),
            "symbols": list(panel.symbols),
            "timeframe": panel.timeframe,
        }
        return panel.model_copy(update={"provenance": {**panel.provenance, **provenance}}) if hasattr(panel, "model_copy") else _set_provenance(panel, provenance)
    bars = int(config.get("bars", 5000))
    symbols = list(config.get("symbols") or ["BTC/USD", "ETH/USD", "SOL/USD"])
    timeframe = str(config.get("timeframe", "1h"))
    seed = int(config.get("seed", 7))
    from ..backtest.engine import synthetic_panel

    panel = synthetic_panel(bars=bars, symbols=symbols, timeframe=timeframe, seed=seed)
    provenance = {
        "source_type": "synthetic",
        "source": f"synthetic:seed={seed};bars={bars};symbols={','.join(symbols)};timeframe={timeframe}",
        "rows": int(bars * len(symbols)),
        "symbols": list(symbols),
        "timeframe": timeframe,
        "synthetic": True,
    }
    return _set_provenance(panel, provenance)


def _set_provenance(panel: Panel, provenance: dict[str, Any]) -> Panel:
    # Panel is frozen; construct a light wrapper by rebuilding the panel with the
    # same data and provenance is not exposed as a settable field in all versions.
    # The engine only needs the fingerprint and source, so attach to the object's
    # frozen dataclass by using dataclasses.replace.
    from dataclasses import replace

    return replace(panel, provenance={**panel.provenance, **provenance})


def _sha256_file(path: str) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def run_variant(
    panel: Panel,
    variant: Variant,
    start: int,
    end: int,
    *,
    cost_model: CostModel | None = None,
    risk_config: RiskConfig | None = None,
    run_id: str | None = None,
    label: str | None = None,
) -> Any:
    strategy = _strategy_for(variant)
    return run_backtest(
        panel,
        strategy,
        cost_model=cost_model,
        risk_config=risk_config,
        start=start,
        end=end,
        run_id=run_id,
        strategy_name=label or variant.name,
        strategy_version="1.0.0",
    )


def _finite_metric(result: Any, key: str) -> float:
    if key not in result.metrics:
        raise ValueError(f"missing metric: {key}")
    try:
        value = float(result.metrics[key])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"metric {key!r} is not numeric: {result.metrics[key]!r}") from exc
    if not math.isfinite(value):
        raise ValueError(f"metric {key!r} is not finite")
    return value


def make_folds(
    panel_length: int,
    *,
    folds: int = 6,
    min_test_bars: int = 400,
    embargo: int = 24,
    fold_bounds: Sequence[Sequence[int]] | None = None,
) -> list[dict[str, Any]]:
    """Create contiguous, embargoed test folds with expanding training data.

    ``fold_bounds`` is an explicit, pre-registered legacy grid.  Each item is
    ``[test_start, test_end]`` (the four-item form ``[train_start, train_end,
    test_start, test_end]`` is also accepted).  This makes a historical
    experiment replayable without silently changing its fold grid when the
    default balanced split is added or changed.
    """
    if fold_bounds is not None:
        if folds != len(fold_bounds):
            raise BacktestError("fold_bounds length must equal folds")
        result: list[dict[str, Any]] = []
        for index, bounds in enumerate(fold_bounds, start=1):
            if isinstance(bounds, Mapping):
                test_start = int(bounds["test_start"])
                test_end = int(bounds["test_end"])
                train_start = int(bounds.get("train_start", 0))
                train_end = int(bounds.get("train_end", test_start - embargo))
            else:
                values = [int(value) for value in bounds]
                if len(values) == 2:
                    test_start, test_end = values
                    train_start, train_end = 0, test_start - embargo
                elif len(values) == 4:
                    train_start, train_end, test_start, test_end = values
                else:
                    raise BacktestError("each fold bound must have 2 or 4 values")
            if min(test_start, test_end) < 0 or test_start >= test_end:
                raise BacktestError(f"fold {index} has invalid test bounds")
            if train_start >= train_end or train_end > test_start - embargo:
                raise BacktestError(f"fold {index} has invalid or unpurged train bounds")
            if test_end > panel_length:
                raise BacktestError(f"fold {index} extends beyond the panel")
            result.append(
                {
                    "fold_id": index,
                    "train_start": train_start,
                    "train_end": train_end,
                    "test_start": test_start,
                    "test_end": test_end,
                    "embargo_bars": test_start - train_end,
                }
            )
        return result
    if folds < 2:
        raise BacktestError("folds must be >= 2")
    if min_test_bars < 100:
        raise BacktestError("min_test_bars must be >= 100")
    if embargo < 0:
        raise BacktestError("embargo must be >= 0")
    first = max(1, min_test_bars * 2)
    if panel_length < first + folds * min_test_bars:
        # Every fold needs a full minimum test window.  A final fold that
        # starts at `panel_length - min_test_bars` while earlier folds expand
        # to that point produces one enormous fold and one minimum-length fold;
        # instead divide the post-warmup span into `folds` equal test windows.
        raise BacktestError("panel is too short for the requested folds")
    span = panel_length - first
    starts: list[int] = []
    for index in range(folds):
        starts.append(first + int(round(index * span / folds)))
    starts[-1] = min(starts[-1], panel_length - min_test_bars)
    if len(set(starts)) < folds:
        raise BacktestError("panel is too short for distinct folds")
    result: list[dict[str, Any]] = []
    for index, test_start in enumerate(starts, start=1):
        test_end = panel_length if index == len(starts) else starts[index]
        train_end = test_start - embargo
        if train_end <= 0:
            raise BacktestError("embargo leaves no training data")
        result.append(
            {
                "fold_id": index,
                "train_start": 0,
                "train_end": train_end,
                "test_start": test_start,
                "test_end": test_end,
                "embargo_bars": embargo,
            }
        )
    return result


def _aligned_equity_returns(equity: Any, *, label: str) -> np.ndarray:
    """Return the N-1 simple returns implied by an N-bar equity path.

    The first bar has no predecessor, so it cannot contribute a return.
    Emitting a synthetic zero there (the historical behavior) lengthened every
    fold by one bar and biased Sharpe ratios toward zero; callers must compare
    the result with N-1 test bars, not N.
    """
    if isinstance(equity, pd.DataFrame):
        if "equity" in equity.columns:
            equity = equity["equity"]
        else:
            raise ValueError(f"{label} has no equity column")
    values = pd.Series(equity, dtype="float64").reset_index(drop=True)
    if values.empty:
        raise ValueError(f"{label} equity path is empty")
    if values.isna().any():
        raise ValueError(f"{label} equity path contains missing values")
    if (values <= 0).any():
        raise ValueError(f"{label} equity path must be strictly positive")
    returns = values.pct_change(fill_method=None).iloc[1:].to_numpy(dtype=float)
    if not np.isfinite(returns).all():
        raise ValueError(f"{label} equity path produces non-finite returns")
    return returns


def _returns_from_result(result: Any, label: str) -> np.ndarray:
    """Portfolio returns from a backtest result's equity path."""
    equity = getattr(result, "equity", None)
    if equity is None:
        raise ValueError(f"{label} result has no equity path")
    return _aligned_equity_returns(equity, label=label)


def _returns_from_equity(result: Any, label: str) -> np.ndarray:
    """Portfolio returns from a backtest result's benchmark equity path."""
    benchmark = getattr(result, "benchmark", None)
    if benchmark is None:
        raise ValueError(f"{label} result has no benchmark path")
    if isinstance(benchmark, pd.DataFrame):
        if "benchmark" in benchmark.columns:
            equity = benchmark["benchmark"]
        elif "equity" in benchmark.columns:
            equity = benchmark["equity"]
        else:
            raise ValueError(f"{label} benchmark has no equity column")
    else:
        equity = benchmark
    return _aligned_equity_returns(equity, label=f"{label} benchmark")


def _compounded_total(returns: np.ndarray | Iterable[float]) -> float:
    values = np.asarray(list(returns), dtype=float)
    if values.size == 0:
        raise ValueError("cannot compound an empty return series")
    if not np.isfinite(values).all():
        raise ValueError("return series contains non-finite values")
    total = float(np.prod(1.0 + values))
    if not math.isfinite(total):
        raise ValueError("compounded total return is non-finite")
    return total - 1.0


def _strategy_warmup_bars(variant: Variant) -> int:
    """History the strategy needs before its first signal is valid."""
    params = variant.params or {}
    if variant.strategy_kind == "moving_average_cross":
        return max(0, int(params.get("slow", 0)))
    if variant.strategy_kind in {"mean_reversion", "xs_momentum", "gap_reversal", "volatility_target"}:
        return max(0, int(params.get("lookback", 0)) + 1)
    if variant.strategy_kind == "regime_trend":
        fast = int(params.get("fast", 0))
        slow = int(params.get("slow", 0))
        lookback = int(params.get("lookback", 0))
        return max(0, max(fast, slow, lookback + 1))
    return 0


def fold_variant_metrics(
    panel: Panel,
    variant: Variant,
    fold: Mapping[str, Any],
    *,
    cost_model: CostModel,
    risk_config: RiskConfig,
    run_prefix: str,
) -> dict[str, Any] | None:
    """Run one variant on one fold and return compact, serializable metrics."""
    warmup = _strategy_warmup_bars(variant)
    train_start = max(int(fold["train_start"]), warmup)
    test_start = max(int(fold["test_start"]), warmup)
    train_end = int(fold["train_end"])
    test_end = int(fold["test_end"])
    if train_start >= train_end or test_start >= test_end:
        return {
            "fold_id": int(fold["fold_id"]),
            "valid": False,
            "error": "warmup leaves an empty train or test window",
            "warmup_bars": warmup,
        }
    try:
        train = run_variant(
            panel,
            variant,
            train_start,
            train_end,
            cost_model=cost_model,
            risk_config=risk_config,
            run_id=f"{run_prefix}-train-{fold['fold_id']}",
            label=f"train-{variant.id}",
        )
        test = run_variant(
            panel,
            variant,
            test_start,
            test_end,
            cost_model=cost_model,
            risk_config=risk_config,
            run_id=f"{run_prefix}-test-{fold['fold_id']}",
            label=f"test-{variant.id}",
        )
    except (BacktestError, BacktestStrategyError, ValueError) as exc:
        return {
            "fold_id": int(fold["fold_id"]),
            "valid": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
    # Warmup can shift the effective test start; the return length must use
    # the window that was actually executed, not the nominal fold bounds.
    expected = test_end - test_start
    expected_returns = max(0, expected - 1)
    if expected <= 1:
        return {
            "fold_id": int(fold["fold_id"]),
            "valid": False,
            "error": "fold must contain at least two bars to produce a return",
        }
    try:
        # Equity paths are the only unambiguous portfolio return source.
        # ``result.returns`` is per-symbol and its first column is not the
        # portfolio return in multi-symbol runs.  An N-bar test window has
        # N-1 returns; a leading synthetic zero would make every fold one bar
        # too long and flatter its Sharpe ratio.
        test_returns = _returns_from_result(test, "strategy")
        benchmark_returns = _returns_from_equity(test, "benchmark")
        if test_returns.size != expected_returns:
            raise ValueError(
                f"strategy return length {test_returns.size} != fold return "
                f"length {expected_returns} ({expected} test bars - 1)"
            )
        if benchmark_returns.size != expected_returns:
            raise ValueError(
                f"benchmark return length {benchmark_returns.size} != fold return "
                f"length {expected_returns} ({expected} test bars - 1)"
            )
        effective_test_end = test_start + int(test_returns.size) + 1
        if effective_test_end != test_end:
            raise ValueError(
                f"effective test window {effective_test_end} != nominal test end {test_end}"
            )
        total_return = _compounded_total(test_returns)
        benchmark_total = _compounded_total(benchmark_returns)
        reported_total = float(test.total_return)
        if not math.isclose(
            total_return, reported_total, rel_tol=1e-9, abs_tol=1e-12
        ):
            raise ValueError(
                f"derived total return {total_return!r} does not reconcile with "
                f"reported total return {reported_total!r}"
            )
        train_sharpe = _finite_metric(train, "sharpe")
        test_sharpe = _finite_metric(test, "sharpe")
        test_max_drawdown = _finite_metric(test, "max_drawdown")
        train_total_return = _compounded_total(_returns_from_result(train, "train"))
        if not math.isclose(
            train_total_return, float(train.total_return), rel_tol=1e-9, abs_tol=1e-12
        ):
            raise ValueError("train derived total return does not reconcile")
    except ValueError as exc:
        return {
            "fold_id": int(fold["fold_id"]),
            "valid": False,
            "error": f"invalid fold metrics: {exc}",
        }
    return {
        "fold_id": int(fold["fold_id"]),
        "valid": True,
        "train_sharpe": train_sharpe,
        "train_total_return": train_total_return,
        "test_sharpe": test_sharpe,
        "test_total_return": total_return,
        "test_max_drawdown": test_max_drawdown,
        "test_trades": int(len(test.trades)),
        "test_benchmark_total_return": benchmark_total,
        "warmup_bars": warmup,
        "effective_train_start": train_start,
        "effective_test_start": test_start,
        "effective_test_end": effective_test_end,
        "test_bar_count": int(test_returns.size + 1),
        "test_returns": [float(value) for value in test_returns],
        "benchmark_returns": [float(value) for value in benchmark_returns],
        "equity_final": float(test.final_equity),
        "run_id": str(test.run_id),
    }


def run_tournament(config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Run one complete, reproducible research tournament and persist evidence.

    The function is deliberately deterministic for a fixed panel, fold grid,
    cost model, seed, and code version.  It records the full evidence bundle in
    the append-only registry and writes a versioned report directory.
    """
    from .pipeline import run_cycle

    return run_cycle(config or {})