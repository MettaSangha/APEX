"""Model construction, evaluation and serialization.

The default model is a regularized histogram gradient boosting classifier. A
standardized logistic regression is available as a low-variance baseline.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence

import joblib
import numpy as np
import pandas as pd
from sklearn.base import ClassifierMixin
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    balanced_accuracy_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    log_loss,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

SUPPORTED_MODELS = ("logistic_regression", "hist_gradient_boosting")


class ModelError(ValueError):
    """Raised when a model cannot be fit or evaluated."""


def build_model(name: str, random_state: int = 42) -> ClassifierMixin:
    key = name.lower()
    if key == "logistic_regression":
        return Pipeline(
            [
                ("scaler", StandardScaler()),
                (
                    "clf",
                    LogisticRegression(
                        max_iter=1000,
                        solver="lbfgs",
                        random_state=random_state,
                    ),
                ),
            ]
        )
    if key == "hist_gradient_boosting":
        return HistGradientBoostingClassifier(
            max_iter=200,
            learning_rate=0.05,
            max_leaf_nodes=31,
            l2_regularization=1.0,
            early_stopping=False,
            random_state=random_state,
        )
    raise ModelError(
        f"unsupported model {name!r}; expected one of {', '.join(SUPPORTED_MODELS)}"
    )


def _validate_xy(X: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    if not isinstance(X, np.ndarray):
        X = np.asarray(X, dtype="float64")
    if not isinstance(y, np.ndarray):
        y = np.asarray(y)
    if X.ndim != 2:
        raise ModelError("X must be a 2-D array")
    if X.shape[0] != y.shape[0]:
        raise ModelError("X and y must have the same number of rows")
    if X.shape[0] < 2:
        raise ModelError("need at least two rows to fit a model")
    if not np.all(np.isfinite(X)):
        raise ModelError("X contains non-finite values")
    if not np.all(np.isin(y, (0, 1))):
        raise ModelError("y must contain only 0 and 1")
    if len(np.unique(y)) < 2:
        raise ModelError("y must contain both classes")
    return np.ascontiguousarray(X, dtype="float32"), y.astype("int64")


def fit_model(
    model: ClassifierMixin,
    X: np.ndarray,
    y: np.ndarray,
    sample_weight: np.ndarray | None = None,
) -> ClassifierMixin:
    X_array, y_array = _validate_xy(np.asarray(X), np.asarray(y))
    if sample_weight is not None:
        weights = np.asarray(sample_weight, dtype="float64")
        if weights.shape != y_array.shape or not np.all(np.isfinite(weights)) or np.any(weights <= 0):
            raise ModelError("sample_weight must be finite and positive")
        model.fit(X_array, y_array, clf__sample_weight=weights)
    else:
        model.fit(X_array, y_array)
    return model


def predict_proba(model: ClassifierMixin, X: np.ndarray) -> np.ndarray:
    array = np.asarray(X, dtype="float32")
    if array.ndim != 2:
        raise ModelError("X must be a 2-D array")
    if not np.all(np.isfinite(array)):
        raise ModelError("X contains non-finite values")
    probabilities = model.predict_proba(array)
    if probabilities.ndim != 2 or probabilities.shape[1] != 2:
        raise ModelError("model must expose two-class probabilities")
    classes = list(getattr(model, "classes_", [0, 1]))
    if 1 not in classes:
        raise ModelError("model does not contain the positive class")
    positive = classes.index(1)
    values = np.asarray(probabilities[:, positive], dtype="float64")
    if np.any((values < 0) | (values > 1)):
        raise ModelError("model produced probabilities outside [0, 1]")
    return values


def classification_metrics(
    y_true: Sequence[int] | np.ndarray,
    y_prob: Sequence[float] | np.ndarray,
    *,
    threshold: float = 0.5,
) -> dict[str, float | int | str]:
    y = np.asarray(y_true).astype("int64")
    probability = np.asarray(y_prob, dtype="float64")
    if y.ndim != 1 or probability.ndim != 1 or len(y) != len(probability):
        raise ModelError("y_true and y_prob must be aligned 1-D arrays")
    if len(y) < 2:
        raise ModelError("need at least two rows for metrics")
    if not np.all(np.isin(y, (0, 1))):
        raise ModelError("y_true must contain only 0 and 1")
    if np.any((probability < 0) | (probability > 1)):
        raise ModelError("y_prob must be in [0, 1]")
    if not (0.0 <= threshold <= 1.0):
        raise ModelError("threshold must be in [0, 1]")

    predicted = (probability >= threshold).astype("int64")
    matrix = confusion_matrix(y, predicted, labels=[0, 1])
    metrics: dict[str, float | int | str] = {
        "rows": int(len(y)),
        "threshold": float(threshold),
        "accuracy": float(accuracy_score(y, predicted)),
        "balanced_accuracy": float(balanced_accuracy_score(y, predicted)),
        "precision": float(precision_score(y, predicted, zero_division=0)),
        "recall": float(recall_score(y, predicted, zero_division=0)),
        "f1": float(f1_score(y, predicted, zero_division=0)),
        "majority_baseline": float(max(np.mean(y == 0), np.mean(y == 1))),
        "confusion_matrix": matrix.tolist(),
    }
    if len(np.unique(y)) == 2:
        metrics["roc_auc"] = float(roc_auc_score(y, probability))
        metrics["average_precision"] = float(average_precision_score(y, probability))
        clipped = np.clip(probability, 1e-12, 1.0 - 1e-12)
        metrics["log_loss"] = float(log_loss(y, clipped, labels=[0, 1]))
    metrics["brier"] = float(brier_score_loss(y, probability))
    return metrics


def feature_importance(
    model: ClassifierMixin,
    X: np.ndarray,
    y: np.ndarray,
    feature_names: Sequence[str],
    *,
    n_repeats: int = 3,
    random_state: int = 42,
    max_samples: int = 2000,
) -> list[dict[str, Any]]:
    """Permutation importance (ROC-AUC decrease) on a deterministic sample."""
    if len(feature_names) != np.asarray(X).shape[1]:
        raise ModelError("feature_names must match the number of X columns")
    if len(np.unique(y)) < 2 or len(X) < 2:
        return []
    rng = np.random.default_rng(random_state)
    indices = np.arange(len(X))
    if len(indices) > max_samples:
        indices = rng.choice(indices, size=max_samples, replace=False)
    result = permutation_importance(
        model,
        np.asarray(X)[indices],
        np.asarray(y)[indices],
        n_repeats=max(1, int(n_repeats)),
        random_state=random_state,
        scoring="roc_auc",
        n_jobs=1,
    )
    rows: list[dict[str, float | str]] = []
    for name, mean, std in zip(feature_names, result.importances_mean, result.importances_std):
        rows.append(
            {
                "feature": str(name),
                "mean": float(mean),
                "std": float(std),
            }
        )
    rows.sort(key=lambda item: float(item["mean"]), reverse=True)
    return rows


def save_model(model: ClassifierMixin, path: str | Path) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, destination, compress=3)
    return destination


def load_model(path: str | Path) -> ClassifierMixin:
    source = Path(path)
    if not source.exists():
        raise ModelError(f"model file not found: {source}")
    model = joblib.load(source)
    if not hasattr(model, "predict_proba"):
        raise ModelError("model artifact does not expose predict_proba")
    return model


def _finite_float(value: float) -> float:
    return float(value) if math.isfinite(float(value)) else float("nan")


def describe_model(name: str, random_state: int = 42) -> dict[str, Any]:
    model = build_model(name, random_state=random_state)
    return {
        "name": name.lower(),
        "class": type(model).__name__,
        "params": {key: str(value) for key, value in model.get_params().items()},
    }