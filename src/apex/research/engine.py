"""End-to-end research pipeline: data, features, purged splits, models, report.

The pipeline is strictly point-in-time. Training rows precede validation rows
precede test rows, with a purge at every boundary equal to the label horizon
plus the configured embargo. Walk-forward folds use an expanding training
window and an untouched test block.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..config import Config, assert_safety
from ..data.adapter import PublicMarketDataClient
from ..data.pipeline import ensure_bars
from ..data.store import LocalDataStore
from .backtest import evaluate_long_only
from .dataset import (
    ChronologicalSplit,
    Dataset,
    build_dataset,
    purged_walk_forward,
    split_chronological,
)
from .features import DEFAULT_WARMUP_BARS, FEATURE_NAMES, build_features
from .labels import make_labels
from .model import (
    SUPPORTED_MODELS,
    build_model,
    classification_metrics,
    feature_importance,
    fit_model,
    predict_proba,
    save_model,
)

_TIMEFRAME_MS = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
    "1w": 604_800_000,
}


class ResearchError(RuntimeError):
    """Raised when a research run cannot be completed."""


@dataclass(frozen=True)
class _ScoreResult:
    train: Dataset
    val: Dataset
    test: Dataset
    model: Any
    val_probability: np.ndarray
    test_probability: np.ndarray


def _timestamp_ms(value: datetime) -> int:
    return int(value.timestamp() * 1000)


def _return_stats(returns: np.ndarray, probability: np.ndarray) -> dict[str, float]:
    returns = np.asarray(returns, dtype="float64")
    probability = np.asarray(probability, dtype="float64")
    if returns.size == 0:
        return {}
    up = probability >= 0.5
    return {
        "mean_forward_return_bps": float(np.mean(returns) * 10_000.0),
        "median_forward_return_bps": float(np.median(returns) * 10_000.0),
        "hit_rate_all": float(np.mean(returns > 0)),
        "hit_rate_predicted_up": float(np.mean(returns[up] > 0)) if np.any(up) else 0.0,
        "hit_rate_predicted_down": float(np.mean(returns[~up] > 0)) if np.any(~up) else 0.0,
        "mean_return_predicted_up_bps": float(np.mean(returns[up]) * 10_000.0) if np.any(up) else 0.0,
        "mean_return_predicted_down_bps": float(np.mean(returns[~up]) * 10_000.0) if np.any(~up) else 0.0,
    }


def _score_split(
    *,
    features: pd.DataFrame,
    labels: pd.Series,
    forward_returns: pd.Series,
    train_indices: np.ndarray,
    val_indices: np.ndarray,
    test_indices: np.ndarray,
    model_name: str,
    random_state: int,
) -> _ScoreResult:
    train = build_dataset(features, labels, train_indices, forward_returns)
    val = build_dataset(features, labels, val_indices, forward_returns)
    test = build_dataset(features, labels, test_indices, forward_returns)
    if len(train) < 2 or len(val) < 2 or len(test) < 2:
        raise ResearchError(
            "not enough clean rows in a split "
            f"(train={len(train)}, val={len(val)}, test={len(test)})"
        )
    model = build_model(model_name, random_state=random_state)
    fit_model(model, train.X, train.y)
    val_probability = predict_proba(model, val.X)
    test_probability = predict_proba(model, test.X)
    return _ScoreResult(
        train=train,
        val=val,
        test=test,
        model=model,
        val_probability=val_probability,
        test_probability=test_probability,
    )


def _prediction_rows(
    split: str,
    fold: int | None,
    dataset: Dataset,
    probability: np.ndarray,
) -> list[dict[str, Any]]:
    return [
        {
            "split": split,
            "fold": "" if fold is None else int(fold),
            "timestamp": int(ts),
            "y": int(label),
            "probability": float(prob),
            "forward_return": float(ret),
        }
        for ts, label, prob, ret in zip(
            dataset.timestamps,
            dataset.y,
            probability,
            dataset.forward_returns,
        )
    ]


def _aggregate_fold_metrics(fold_metrics: list[dict[str, Any]]) -> dict[str, Any]:
    if not fold_metrics:
        return {}
    common = set(fold_metrics[0])
    for metrics in fold_metrics[1:]:
        common &= set(metrics)
    common -= {"rows", "threshold", "confusion_matrix"}
    result: dict[str, Any] = {}
    for key in sorted(common):
        values = np.array([float(m[key]) for m in fold_metrics], dtype="float64")
        values = values[np.isfinite(values)]
        if values.size == 0:
            continue
        result[key] = {
            "mean": float(np.mean(values)),
            "std": float(np.std(values, ddof=1)) if values.size > 1 else 0.0,
            "min": float(np.min(values)),
            "max": float(np.max(values)),
        }
    return result


def _prediction_frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(
            columns=["split", "fold", "timestamp", "y", "probability", "forward_return"]
        )
    return pd.DataFrame(rows)


def run_research(
    config: Config,
    *,
    client: PublicMarketDataClient | None = None,
    store: LocalDataStore | None = None,
    out_dir: str | Path | None = None,
    model_name: str | None = None,
    data_end_ms: int | None = None,
    config_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run a purged research study and return the JSON report.

    The function writes the model artifact and prediction ledger to ``out_dir``.
    The caller writes the JSON report (or use :func:`write_research_report`).
    """
    assert_safety(config)
    if not isinstance(config, Config):
        raise ResearchError("config must be an apex.config.Config instance")
    key = (model_name or config.research.model).lower()
    if key not in SUPPORTED_MODELS:
        raise ResearchError(
            f"unsupported model {key!r}; supported: {', '.join(SUPPORTED_MODELS)}"
        )
    out = Path(out_dir) if out_dir is not None else Path("reports/research")
    out.mkdir(parents=True, exist_ok=True)
    random_state = int(config.research.random_state)
    horizon = int(config.research.horizon_bars)
    embargo = int(config.research.embargo_bars)
    purge = horizon + embargo
    threshold = 0.5
    cost_bps_per_side = sum(
        float(getattr(config.backtest, name, 0.0))
        for name in ("fee_bps", "spread_bps", "slippage_bps")
    )

    start_ms = _timestamp_ms(config.research.start)
    end_ms = _timestamp_ms(config.research.end)
    if end_ms <= start_ms:
        raise ResearchError("research.start must be before research.end")
    if data_end_ms is None:
        data_end_ms = end_ms + horizon * _TIMEFRAME_MS[config.data.default_timeframe]
    if data_end_ms <= end_ms:
        raise ResearchError("data_end_ms must be after research.end")

    if store is None:
        store = LocalDataStore(config.data.store_path)
    if client is None:
        client = PublicMarketDataClient()

    bars = ensure_bars(
        client,
        store,
        config.data.default_symbol,
        config.data.default_timeframe,
        start_ms,
        data_end_ms,
        download_limit=config.data.download_limit,
        max_pages=100,
    )
    if len(bars) < 2:
        raise ResearchError("not enough bars to build features and labels")

    warmup = int(DEFAULT_WARMUP_BARS)
    features = build_features(bars, warmup_bars=warmup)
    if features.empty:
        raise ResearchError("feature frame is empty after warmup")
    expected_timestamps = bars["timestamp"].iloc[warmup:].reset_index(drop=True)
    if not np.array_equal(
        features["timestamp"].to_numpy(dtype="int64"),
        expected_timestamps.to_numpy(dtype="int64"),
    ):
        raise ResearchError("feature timestamps do not align with bar timestamps")

    labels_all, forward_all = make_labels(bars["close"], horizon_bars=horizon)
    labels = labels_all.iloc[warmup:].reset_index(drop=True)
    forward_returns = forward_all.iloc[warmup:].reset_index(drop=True)

    timestamps = features["timestamp"].to_numpy(dtype="int64")

    def _eval_indices(indices: np.ndarray) -> np.ndarray:
        keep = timestamps[indices] < end_ms
        return np.asarray(indices[keep], dtype="int64")

    split = split_chronological(
        len(features),
        config.research.train_frac,
        config.research.val_frac,
        config.research.test_frac,
        purge_bars=purge,
    )
    split = ChronologicalSplit(
        train=split.train,
        val=split.val,
        test=_eval_indices(split.test),
        purge_bars=split.purge_bars,
    )
    if len(split.test) < 2:
        raise ResearchError("the filtered holdout split has fewer than two rows")

    single = _score_split(
        features=features,
        labels=labels,
        forward_returns=forward_returns,
        train_indices=split.train,
        val_indices=split.val,
        test_indices=split.test,
        model_name=key,
        random_state=random_state,
    )
    single_val_metrics = classification_metrics(single.val.y, single.val_probability)
    single_test_metrics = classification_metrics(single.test.y, single.test_probability)
    single_val_returns = _return_stats(single.val.forward_returns, single.val_probability)
    single_test_returns = _return_stats(single.test.forward_returns, single.test_probability)

    importance: list[dict[str, Any]]
    try:
        importance = feature_importance(
            single.model,
            single.test.X,
            single.test.y,
            feature_names=list(FEATURE_NAMES),
            n_repeats=5,
            random_state=random_state,
        )
    except Exception as exc:  # importance is diagnostic; never fail a run over it
        importance = [
            {"feature": f, "mean": None, "std": None, "error": str(exc)} for f in FEATURE_NAMES
        ]

    folds = purged_walk_forward(
        len(features),
        config.research.n_folds,
        embargo_bars=embargo,
        min_train_bars=config.research.min_train_bars,
        horizon_bars=horizon,
    )
    fold_rows: list[dict[str, Any]] = []
    prediction_rows: list[dict[str, Any]] = []
    pooled_y: list[np.ndarray] = []
    pooled_probability: list[np.ndarray] = []
    pooled_returns: list[np.ndarray] = []
    for fold in folds:
        test_indices = _eval_indices(fold.test)
        if len(test_indices) < 2:
            continue
        scored = _score_split(
            features=features,
            labels=labels,
            forward_returns=forward_returns,
            train_indices=fold.train,
            val_indices=fold.val,
            test_indices=test_indices,
            model_name=key,
            random_state=random_state,
        )
        val_metrics = classification_metrics(scored.val.y, scored.val_probability)
        test_metrics = classification_metrics(scored.test.y, scored.test_probability)
        pooled_y.append(np.asarray(scored.test.y, dtype="int64"))
        pooled_probability.append(np.asarray(scored.test_probability, dtype="float64"))
        pooled_returns.append(np.asarray(scored.test.forward_returns, dtype="float64"))
        fold_rows.append(
            {
                "fold": fold.fold,
                "purge_bars": fold.purge_bars,
                "train_rows": len(scored.train),
                "val_rows": len(scored.val),
                "test_rows": len(scored.test),
                "val_metrics": val_metrics,
                "test_metrics": test_metrics,
                "val_return_stats": _return_stats(scored.val.forward_returns, scored.val_probability),
                "test_return_stats": _return_stats(
                    scored.test.forward_returns, scored.test_probability
                ),
                "strategy": evaluate_long_only(
                    scored.test.forward_returns,
                    scored.test_probability,
                    cost_bps_per_side=cost_bps_per_side,
                    threshold=threshold,
                    seed=random_state + fold.fold,
                ),
            }
        )
        prediction_rows.extend(
            _prediction_rows("fold_val", fold.fold, scored.val, scored.val_probability)
        )
        prediction_rows.extend(
            _prediction_rows("fold_test", fold.fold, scored.test, scored.test_probability)
        )

    if not fold_rows:
        raise ResearchError("no valid walk-forward folds completed")

    pooled_probability_array = np.concatenate(pooled_probability)
    pooled_returns_array = np.concatenate(pooled_returns)
    pooled_y_array = np.concatenate(pooled_y)
    pooled: dict[str, Any] = classification_metrics(pooled_y_array, pooled_probability_array)
    pooled["rows"] = int(len(pooled_y_array))
    pooled["return_stats"] = _return_stats(pooled_returns_array, pooled_probability_array)
    pooled["strategy"] = evaluate_long_only(
        pooled_returns_array,
        pooled_probability_array,
        cost_bps_per_side=cost_bps_per_side,
        threshold=threshold,
        seed=random_state,
    )
    fold_metric_lists = [row["test_metrics"] for row in fold_rows]
    aggregate = _aggregate_fold_metrics(fold_metric_lists)

    model_path = save_model(single.model, out / "model.joblib")
    predictions = _prediction_frame(prediction_rows)
    prediction_path = out / "predictions.csv"
    predictions.to_csv(prediction_path, index=False)

    report: dict[str, Any] = {
        "schema_version": 2,
        "status": "ok",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "config_path": str(Path(config_path).resolve()) if config_path is not None else None,
        "data": {
            "symbol": config.data.default_symbol,
            "timeframe": config.data.default_timeframe,
            "rows": int(len(bars)),
            "first_timestamp": int(bars["timestamp"].min()),
            "last_timestamp": int(bars["timestamp"].max()),
            "start_ms": start_ms,
            "end_ms": end_ms,
            "evaluation_end_ms": end_ms,
            "data_end_ms": data_end_ms,
            "warmup_bars": warmup,
            "feature_rows": int(len(features)),
            "store_path": str(Path(config.data.store_path)),
        },
        "research": {
            "start": config.research.start.isoformat(),
            "end": config.research.end.isoformat(),
            "horizon_bars": horizon,
            "embargo_bars": embargo,
            "purge_bars": purge,
            "train_frac": config.research.train_frac,
            "val_frac": config.research.val_frac,
            "test_frac": config.research.test_frac,
            "n_folds_requested": int(config.research.n_folds),
            "min_train_bars": int(config.research.min_train_bars),
            "model": key,
            "random_state": random_state,
            "warmup_bars": warmup,
            "feature_names": list(FEATURE_NAMES),
        },
        "costs": {
            "fee_bps": float(getattr(config.backtest, "fee_bps", 0.0)),
            "spread_bps": float(getattr(config.backtest, "spread_bps", 0.0)),
            "slippage_bps": float(getattr(config.backtest, "slippage_bps", 0.0)),
            "cost_bps_per_side": cost_bps_per_side,
            "round_trip_bps": 2.0 * cost_bps_per_side,
            "threshold": threshold,
        },
        "splits": {
            "single": {
                "purge_bars": split.purge_bars,
                "train_rows": len(single.train),
                "val_rows": len(single.val),
                "test_rows": len(single.test),
                "first_test_timestamp": int(single.test.timestamps[0]),
                "last_test_timestamp": int(single.test.timestamps[-1]),
            },
            "walk_forward": {
                "n_folds_completed": len(fold_rows),
                "folds": fold_rows,
                "aggregate_test": aggregate,
                "pooled_test": pooled,
            },
        },
        "metrics": {
            "single_val": single_val_metrics,
            "single_test": single_test_metrics,
            "single_val_return_stats": single_val_returns,
            "single_test_return_stats": single_test_returns,
        },
        "feature_importance": importance,
        "artifacts": {
            "model": str(model_path.resolve()),
            "predictions": str(prediction_path.resolve()),
        },
        "safety": {
            "exchange_id": config.exchange.id.lower(),
            "market_type": config.exchange.market_type,
            "public_only": bool(config.exchange.public_only),
            "live_enabled": bool(config.paper.live_enabled),
            "environment": config.app.environment,
            "paper_only": bool(config.paper.mode == "paper" and not config.paper.live_enabled),
        },
    }
    return report


def _json_default(value: Any) -> Any:
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"not JSON serializable: {type(value)!r}")


def write_research_report(report: dict[str, Any], path: str | Path) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(report, indent=2, default=_json_default) + "\n",
        encoding="utf-8",
    )
    return destination