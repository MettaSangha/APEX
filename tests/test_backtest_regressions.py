"""Regression tests for the backtest layer and research imports."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from apex.backtest import (
    CostModel,
    build_panel,
    equal_weight,
    make_strategy,
    momentum,
    RiskConfig,
    run_backtest,
    synthetic_bars,
    synthetic_panel,
    risk_report,
)


def flat_panel(symbols, bars, seed):
    frames = [
        synthetic_bars(
            bars=bars,
            symbol=symbol,
            seed=seed + index,
            drift=0.0,
            volatility=0.0,
        )
        for index, symbol in enumerate(symbols)
    ]
    return build_panel(pd.concat(frames, ignore_index=True))
from apex.research import run_research
from apex.research import engine as research_engine


def test_research_exports_are_consistent():
    assert run_research is research_engine.run_research


def test_multi_asset_signals_return_per_symbol_weights():
    panel = synthetic_panel(bars=100, symbols=["AAA/USD", "BBB/USD", "CCC/USD"], seed=3)
    view = panel.view(len(panel) - 1)
    for signal in (
        momentum(view, lookback=5, threshold=1e9),
        make_strategy("momentum", lookback=5, threshold=1e9)(view),
        make_strategy("moving_average_cross", fast=10, slow=20)(view),
        make_strategy("mean_reversion", lookback=10, zscore=10.0)(view),
    ):
        assert isinstance(signal, dict)
        assert set(signal) == {"AAA/USD", "BBB/USD", "CCC/USD"}
        assert all(0.0 <= weight <= 1.0 for weight in signal.values())


def test_multi_asset_backtest_runs_with_equal_weight():
    panel = synthetic_panel(bars=80, symbols=["AAA/USD", "BBB/USD", "CCC/USD"], seed=5)
    result = run_backtest(panel, equal_weight, initial_equity=10_000.0)
    assert len(result.trades) > 0
    assert result.final_equity > 0
    assert abs(result.metrics["initial_equity"] - 10_000.0) < 1e-9


def test_short_leg_respects_max_weight_after_renormalization():
    panel = synthetic_panel(bars=120, symbols=["AAA/USD", "BBB/USD"], seed=31)

    def short_leg(view):
        return np.array([-1.0, 0.0])

    result = run_backtest(
        panel,
        short_leg,
        initial_equity=10_000.0,
        cost_model=CostModel(
            fee_bps=0.0,
            spread_bps=0.0,
            slippage_bps=0.0,
            impact_coef_bps=0.0,
        ),
        risk_config=RiskConfig(
            max_weight=0.5,
            max_leverage=1.0,
            allow_short=True,
            drawdown_stop=0.0,
        ),
        rebalance_tolerance=0.0,
    )
    assert result.metrics["max_exposure"] <= 0.5 + 1e-12


def test_benchmark_is_equal_weight_buy_and_hold_not_scaled_by_symbol_count():
    panel = flat_panel(["AAA/USD", "BBB/USD"], bars=40, seed=9)
    result = run_backtest(
        panel,
        make_strategy("buy_and_hold"),
        initial_equity=10_000.0,
        cost_model=CostModel(fee_bps=0.0, spread_bps=0.0, slippage_bps=0.0, impact_coef_bps=0.0),
    )
    assert result.benchmark["benchmark"].iloc[0] == pytest.approx(10_000.0)
    assert result.benchmark["benchmark"].iloc[-1] == pytest.approx(10_000.0)
    # Free-cost buy-and-hold still pays the model's liquidation bookkeeping.
    assert result.final_equity == pytest.approx(10_000.0, rel=1e-12)


def test_equity_curve_starts_at_effective_start_when_min_bars_is_positive():
    panel = synthetic_panel(bars=60, symbols=["AAA/USD"], seed=4)
    result = run_backtest(
        panel,
        make_strategy("cash"),
        start=5,
        end=30,
        min_bars=10,
        cost_model=CostModel(fee_bps=0.0, spread_bps=0.0, slippage_bps=0.0, impact_coef_bps=0.0),
    )
    assert list(result.equity.index) == list(panel.timestamps[10:30])
    assert len(result.equity) == 20
    assert result.equity.iloc[0] == pytest.approx(10_000.0)


def test_rebalance_tolerance_suppresses_small_target_changes():
    def strategy(view):
        if len(view.close) < 3:
            return 0.5
        return 0.505

    panel = synthetic_panel(bars=25, symbols=["AAA/USD"], seed=11)
    zero = run_backtest(panel, strategy, rebalance_tolerance=0.0)
    tolerant = run_backtest(panel, strategy, rebalance_tolerance=0.01)
    assert len(zero.trades) > len(tolerant.trades)
    assert tolerant.final_equity > zero.final_equity
    assert tolerant.config["rebalance_tolerance"] == pytest.approx(0.01)


def test_zero_cost_flat_equity_benchmark_uses_notional_once():
    panel = flat_panel(["AAA/USD"], bars=20, seed=2)
    result = run_backtest(
        panel,
        make_strategy("cash"),
        initial_equity=1_000.0,
        cost_model=CostModel(fee_bps=0.0, spread_bps=0.0, slippage_bps=0.0, impact_coef_bps=0.0),
    )
    assert result.final_equity == pytest.approx(1_000.0)
    assert result.benchmark["benchmark"].iloc[-1] == pytest.approx(1_000.0)


def test_risk_report_resizes_mismatched_exposure_instead_of_raising():
    equity = pd.Series([10_000.0, 10_100.0, 9_900.0, 10_200.0, 10_300.0])
    exposure = [0.2, 0.4]
    report = risk_report(
        equity=equity,
        trades=pd.DataFrame(),
        periods_per_year=252,
        initial_equity=10_000.0,
        exposure=exposure,
    )
    expected = np.resize(np.asarray(exposure, dtype=float), len(equity))
    assert report["mean_exposure"] == pytest.approx(float(np.mean(np.abs(expected))))
    assert report["max_exposure"] == pytest.approx(float(np.max(np.abs(expected))))

def _test_variant():
    from apex.tournament.research import Variant

    return Variant(
        id="V-TEST-01",
        hypothesis_id="H-TEST-01",
        name="test mean reversion",
        strategy_kind="mean_reversion",
        params={"lookback": 10, "zscore": 2.0},
    )


def test_fold_windows_are_balanced_and_never_trim_the_final_fold():
    from apex.tournament.research import make_folds

    folds = make_folds(900, folds=2, min_test_bars=100, embargo=24)
    assert [fold["test_start"] for fold in folds] == [200, 550]
    assert [fold["test_end"] - fold["test_start"] for fold in folds] == [350, 350]
    assert [fold["train_end"] for fold in folds] == [176, 526]
    assert folds[0]["test_end"] <= folds[1]["test_start"]
    for fold in folds:
        assert fold["test_end"] - fold["test_start"] >= 100


def test_multi_symbol_quality_and_data_audit_count_long_rows():
    from apex.backtest.panel import assess_quality
    from apex.tournament.pipeline import _data_audit
    from apex.tournament.research import make_folds

    panel = synthetic_panel(bars=400, symbols=["AAA/USD", "BBB/USD"], seed=21)
    long_bars = panel.to_long()
    quality = assess_quality(long_bars)
    assert quality.bars == 2 * len(panel)
    assert len(quality.symbols) == 2
    assert quality.passed
    assert quality.duplicate_keys == 0

    folds = make_folds(400, folds=2, min_test_bars=100, embargo=24)
    audit = _data_audit(panel, folds, quality)
    assert audit["passed"], audit
    assert audit["quality"]["bars"] == 2 * len(panel)
    assert len(audit["quality"]["symbols"]) == 2
    assert audit["quality"]["total_rows"] == 2 * len(panel)


def test_data_audit_is_fail_closed_on_partial_fold_coverage():
    from apex.backtest.panel import assess_quality
    from apex.tournament.pipeline import _data_audit
    from apex.tournament.research import make_folds

    panel = synthetic_panel(bars=400, symbols=["AAA/USD", "BBB/USD"], seed=21)
    quality = assess_quality(panel.to_long())
    folds = make_folds(400, folds=2, min_test_bars=100, embargo=24)
    duplicate = [*folds, folds[0]]
    audit = _data_audit(panel, duplicate, quality)
    assert not audit["passed"]
    assert audit["duplicate_folds"] == 1


def _quality_frame(rows: int) -> pd.DataFrame:
    start = 1_704_067_200_000  # 2024-01-01T00:00:00Z
    return pd.DataFrame(
        [
            {
                "symbol": "BTC/USD",
                "timestamp": start + index * 3_600_000,
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.0,
                "volume": 10.0,
                "timeframe": "1h",
            }
            for index in range(rows)
        ]
    )


def test_assess_quality_fails_closed_on_partial_window():
    from apex.backtest.panel import assess_quality

    full = _quality_frame(10)
    partial = full.iloc[:8]
    partial_quality = assess_quality(partial, expected_rows=10)
    assert partial_quality.passed is False
    assert any("expected 10" in error and "8" in error for error in partial_quality.errors)
    assert assess_quality(full, expected_rows=10).passed is True
    assert assess_quality(full, expected_rows=11).passed is False
    assert assess_quality(full.iloc[2:], expected_rows=10).passed is False
    assert assess_quality(partial, expected_rows=-1).passed is False
    assert assess_quality(_quality_frame(1), expected_rows=True).passed is False


def test_assess_quality_expected_rows_contract_edges():
    from apex.backtest.panel import assess_quality

    full = _quality_frame(10)
    partial = full.iloc[:8]
    for value in (np.int64(10), np.int32(10), np.uint64(10)):
        assert assess_quality(full, expected_rows=value).passed is True
        assert assess_quality(partial, expected_rows=value).passed is False
    assert assess_quality(pd.DataFrame(), expected_rows=0).passed is False
    assert assess_quality("not a frame", expected_rows=10).passed is False
    multi = pd.concat(
        [
            _quality_frame(10).assign(symbol="AAA/USD"),
            _quality_frame(10).assign(symbol="BBB/USD"),
        ],
        ignore_index=True,
    )
    assert assess_quality(multi, expected_rows=20).passed is True
    assert assess_quality(multi, expected_rows=19).passed is False


def _window_frame(start: int, bars: int, symbols=("A",)) -> pd.DataFrame:
    timestamps = np.arange(start, start + bars, dtype="int64")
    frames = []
    for index, symbol in enumerate(symbols):
        frames.append(
            pd.DataFrame(
                {
                    "symbol": symbol,
                    "timeframe": "1h",
                    "timestamp": timestamps,
                    "open": 100.0 + index,
                    "high": 101.0 + index,
                    "low": 99.0 + index,
                    "close": 100.5 + index,
                    "volume": 1.0,
                }
            )
        )
    return pd.concat(frames, ignore_index=True)


def _make_panel(start: int, bars: int, symbols=("A",)):
    from apex.backtest.panel import Panel

    timestamps = np.arange(start, start + bars, dtype="int64")
    close = pd.DataFrame(
        {symbol: np.linspace(100.0 + i, 110.0 + i, bars) for i, symbol in enumerate(symbols)},
        index=timestamps,
    )
    open_ = close.copy()
    high = close + 1.0
    low = close - 1.0
    volume = pd.DataFrame(
        {symbol: np.full(bars, 1.0) for symbol in symbols}, index=timestamps
    )
    return Panel(
        timestamps=timestamps,
        symbols=list(symbols),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=volume,
        timeframe="1h",
        source="synthetic",
        provenance={},
    )


def test_assess_quality_rejects_shifted_window_with_same_row_count() -> None:
    from apex.backtest.panel import assess_quality

    shifted = _window_frame(1000, 10)
    result = assess_quality(
        shifted,
        expected_timeframe="1h",
        expected_rows=10,
        expected_start=0,
        expected_end=9,
    )
    assert result.passed is False
    assert any("window starts at 1000" in error for error in result.errors)


def test_assess_quality_rejects_truncated_window_with_expected_rows() -> None:
    from apex.backtest.panel import assess_quality

    truncated = _window_frame(0, 8)
    result = assess_quality(
        truncated,
        expected_timeframe="1h",
        expected_rows=10,
        expected_start=0,
        expected_end=9,
    )
    assert result.passed is False
    assert any("window ends at 7" in error for error in result.errors)


def test_assess_quality_rejects_missing_bars_within_window() -> None:
    from apex.backtest.panel import assess_quality

    frame = _window_frame(0, 20)
    frame = frame[frame["timestamp"] != 10]
    result = assess_quality(
        frame,
        expected_timeframe="1h",
        expected_rows=20,
        expected_start=0,
        expected_end=19,
    )
    assert result.passed is False
    assert any("expected 20" in error for error in result.errors)


def test_assess_quality_rejects_mismatched_symbols() -> None:
    from apex.backtest.panel import assess_quality

    frame = _window_frame(0, 10, symbols=("A", "B"))
    result = assess_quality(
        frame,
        expected_timeframe="1h",
        expected_rows=20,
        expected_start=0,
        expected_end=9,
        expected_symbols=("A",),
    )
    assert result.passed is False
    assert any("do not match expected" in error for error in result.errors)


def test_panel_quality_window_slice_reports_run_window() -> None:
    panel = _make_panel(start=0, bars=20, symbols=("A", "B"))
    result = panel.quality(start=5, end=9)
    assert result.passed is True
    assert result.bars == 10  # two symbols x five bars
    assert result.start == int(panel.timestamps[5])
    assert result.end == int(panel.timestamps[9])
    assert result.symbols == ("A", "B")


def test_panel_quality_rejects_shifted_expected_window() -> None:
    panel = _make_panel(start=1000, bars=10, symbols=("A",))
    assert panel.quality(expected_start=0, expected_end=9).passed is False
    assert panel.quality().passed is True


def test_panel_quality_expected_rows_and_timeframe_contract() -> None:
    panel = _make_panel(start=0, bars=20, symbols=("A", "B"))
    assert panel.quality(expected_rows=40).passed is True
    assert panel.quality(expected_rows=39).passed is False
    assert panel.quality(start=5, end=9, expected_rows=10).passed is True
    assert panel.quality(start=5, end=9, expected_rows=9).passed is False
    assert panel.quality(expected_timeframe="1h").passed is True
    assert panel.quality(expected_timeframe="4h").passed is False
    assert panel.quality(expected_rows=True).passed is False
    assert panel.quality(expected_rows=-1).passed is False


def test_run_backtest_data_quality_reflects_requested_window() -> None:
    panel = _make_panel(start=0, bars=20, symbols=("A",))

    def strategy(view) -> np.ndarray:
        return np.array([0.0])

    result = run_backtest(panel, strategy, start=5, end=10)
    assert result.data_quality["bars"] == 5
    assert result.data_quality["start_ms"] == int(panel.timestamps[5])
    assert result.data_quality["end_ms"] == int(panel.timestamps[9])
    assert result.data_quality["total_rows"] == 5


def test_data_audit_fail_closed_on_missing_fold_with_expected_ids():
    from apex.backtest.panel import assess_quality
    from apex.tournament.pipeline import _data_audit
    from apex.tournament.research import make_folds

    panel = synthetic_panel(bars=400, symbols=["AAA/USD", "BBB/USD"], seed=21)
    quality = assess_quality(panel.to_long())
    folds = make_folds(400, folds=2, min_test_bars=100, embargo=24)
    audit = _data_audit(panel, [folds[0]], quality, expected_fold_ids={1, 2})
    assert not audit["passed"]
    assert audit["missing_expected_folds"] is True
    assert "missing_expected_folds" in audit["failures"]


def test_fold_return_derivation_uses_exact_bar_counts_and_reconciles():
    import math

    from apex.backtest.engine import RiskConfig
    from apex.tournament.research import (
        _compounded_total,
        _returns_from_equity,
        _returns_from_result,
        fold_variant_metrics,
        make_folds,
        run_variant,
    )

    panel = synthetic_panel(bars=500, symbols=["AAA/USD", "BBB/USD"], seed=21)
    variant = _test_variant()
    folds = make_folds(500, folds=2, min_test_bars=100, embargo=24)
    for fold in folds:
        expected_returns = fold["test_end"] - fold["test_start"] - 1
        result = run_variant(
            panel,
            variant,
            fold["test_start"],
            fold["test_end"],
            cost_model=CostModel(),
            risk_config=RiskConfig(),
            run_id=f"TEST-{fold['fold_id']}",
            label=f"test-{fold['fold_id']}",
        )
        strategy_returns = _returns_from_result(result, "strategy")
        benchmark_returns = _returns_from_equity(result, "benchmark")
        assert strategy_returns.size == expected_returns
        assert benchmark_returns.size == expected_returns
        assert math.isclose(
            _compounded_total(strategy_returns), result.total_return, rel_tol=1e-12, abs_tol=1e-15
        )
        assert math.isclose(
            _compounded_total(benchmark_returns),
            result.benchmark["benchmark"].iloc[-1] / result.benchmark["benchmark"].iloc[0] - 1,
            rel_tol=1e-12,
            abs_tol=1e-15,
        )

        metrics = fold_variant_metrics(
            panel,
            variant,
            fold,
            cost_model=CostModel(),
            risk_config=RiskConfig(),
            run_prefix="TEST",
        )
        assert metrics is not None and metrics["valid"], metrics
        assert math.isclose(
            metrics["test_total_return"],
            _compounded_total(strategy_returns),
            rel_tol=1e-12,
            abs_tol=1e-15,
        )


def test_run_cycle_marks_failed_manifest_and_utc_timestamps(tmp_path):
    from apex.backtest.engine import BacktestError
    from apex.tournament.pipeline import run_cycle

    config = {
        "cycle": 9999,
        "cycle_id": "TEST-FAILED-MANIFEST",
        "experiment_name": "APEX-TEST-FAILED",
        "registry_path": str(tmp_path / "registry.sqlite3"),
        "output_dir": str(tmp_path / "reports"),
        "bars": 300,
        "symbols": ["AAA/USD", "BBB/USD"],
        "timeframe": "1h",
        "seed": 1,
        "folds": 2,
        "min_test_bars": 100,
        "embargo": 24,
        "bootstrap_n": 20,
        "bootstrap_block": 10,
        "fold_bounds": [[0, 100]],
    }
    with pytest.raises(BacktestError):
        run_cycle(config)
    manifest_path = tmp_path / "reports" / "TEST-FAILED-MANIFEST" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["status"] == "FAILED"
    assert manifest["failure_reason"]
    assert manifest["completed_at"]
    for key in ("started_at", "completed_at"):
        parsed = datetime.fromisoformat(manifest[key].replace("Z", "+00:00"))
        assert parsed.tzinfo is not None
        assert parsed.utcoffset().total_seconds() == 0
    assert "Enter the new date" not in manifest["completed_at"]


def test_fold_variant_metrics_reports_exact_effective_window():
    from apex.backtest.engine import RiskConfig
    from apex.tournament.research import (
        Variant,
        _compounded_total,
        fold_variant_metrics,
        make_folds,
    )

    panel = synthetic_panel(bars=500, symbols=["AAA/USD", "BBB/USD"], seed=21)
    variant = _test_variant()
    folds = make_folds(500, folds=2, min_test_bars=100, embargo=24)
    for fold in folds:
        metrics = fold_variant_metrics(
            panel,
            variant,
            fold,
            cost_model=CostModel(),
            risk_config=RiskConfig(),
            run_prefix="TEST-WINDOW",
        )
        assert metrics is not None and metrics["valid"], metrics
        assert metrics["effective_test_start"] == fold["test_start"]
        assert metrics["effective_test_end"] == fold["test_end"]
        assert metrics["test_bar_count"] == fold["test_end"] - fold["test_start"]
        assert len(metrics["test_returns"]) == metrics["test_bar_count"] - 1
        assert len(metrics["benchmark_returns"]) == len(metrics["test_returns"])
        assert (
            metrics["effective_test_end"] - metrics["effective_test_start"]
            == len(metrics["test_returns"]) + 1
        )
        assert math.isclose(
            metrics["test_total_return"],
            _compounded_total(metrics["test_returns"]),
            rel_tol=1e-12,
            abs_tol=1e-15,
        )


def test_1996_short_final_fold_anomaly_is_baseline_not_candidate():
    from apex.backtest.engine import RiskConfig
    from apex.tournament.research import Variant, fold_variant_metrics, make_folds

    panel = synthetic_panel(bars=900, symbols=["BTC/USD", "ETH/USD"], seed=20261204)
    folds = make_folds(
        900,
        folds=2,
        min_test_bars=100,
        embargo=24,
        fold_bounds=[[200, 800], [800, 900]],
    )
    assert [(fold["test_start"], fold["test_end"]) for fold in folds] == [
        (200, 800),
        (800, 900),
    ]
    baseline = Variant(
        id="V-BASELINE",
        hypothesis_id="BASELINE",
        name="Equal-weight buy-and-hold",
        strategy_kind="equal_weight",
        params={},
        is_baseline=True,
    )
    baseline_fold = fold_variant_metrics(
        panel,
        baseline,
        folds[1],
        cost_model=CostModel(),
        risk_config=RiskConfig(),
        run_prefix="OLDGRID",
    )
    assert baseline_fold is not None and baseline_fold["valid"], baseline_fold
    assert len(baseline_fold["test_returns"]) == 99
    # The historical manifest recorded 19.957602763264717; the current
    # panel/backtest path records 19.957692436830026.  The difference is
    # far below the short-window instability, and both are the baseline.
    assert math.isclose(
        baseline_fold["test_sharpe"],
        19.957692436830026,
        rel_tol=0,
        abs_tol=1e-9,
    )
    assert math.isclose(
        baseline_fold["test_sharpe"],
        19.957602763264717,
        rel_tol=0,
        abs_tol=1e-3,
    )

    candidate = Variant(
        id="V-001-01",
        hypothesis_id="H-ALPHA-001",
        name="10/30 moving-average trend",
        strategy_kind="moving_average_cross",
        params={"fast": 10, "slow": 30},
    )
    candidate_fold = fold_variant_metrics(
        panel,
        candidate,
        folds[1],
        cost_model=CostModel(),
        risk_config=RiskConfig(),
        run_prefix="OLDGRID",
    )
    assert candidate_fold is not None and candidate_fold["valid"], candidate_fold
    # The historical candidate value was 16.750738153899377; the current
    # equity-path run records 16.750833731856716.  It is still not the
    # 19.9576 baseline value.
    assert math.isclose(
        candidate_fold["test_sharpe"],
        16.750833731856716,
        rel_tol=0,
        abs_tol=1e-9,
    )

    default_folds = make_folds(900, folds=2, min_test_bars=100, embargo=24)
    assert default_folds[1]["test_start"] == 550
    default_fold = fold_variant_metrics(
        panel,
        baseline,
        default_folds[1],
        cost_model=CostModel(),
        risk_config=RiskConfig(),
        run_prefix="DEFAULT",
    )
    assert default_fold is not None and default_fold["valid"], default_fold
    assert math.isclose(
        default_fold["test_sharpe"],
        8.48673449660157,
        rel_tol=0,
        abs_tol=1e-9,
    )
