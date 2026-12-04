"""Chronological, purged splitting and dataset assembly.

All splits are positional. The purge window is measured in bars and covers the
forward label horizon plus an optional embargo, so a training row near a split
boundary cannot carry information from the validation or test block.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np
import pandas as pd

from .features import FEATURE_NAMES


class DataError(ValueError):
    """Raised when a split or dataset is invalid."""


@dataclass(frozen=True)
class ChronologicalSplit:
    train: np.ndarray
    val: np.ndarray
    test: np.ndarray
    purge_bars: int


@dataclass(frozen=True)
class WalkForwardFold:
    fold: int
    train: np.ndarray
    val: np.ndarray
    test: np.ndarray
    purge_bars: int


@dataclass(frozen=True)
class Dataset:
    X: np.ndarray
    y: np.ndarray
    timestamps: np.ndarray
    forward_returns: np.ndarray
    indices: np.ndarray

    def __len__(self) -> int:
        return int(self.X.shape[0])


def split_chronological(
    n_rows: int,
    train_frac: float,
    val_frac: float,
    test_frac: float,
    *,
    purge_bars: int = 0,
) -> ChronologicalSplit:
    """Split rows in time, dropping purge rows at both boundaries."""
    if n_rows < 1:
        raise DataError("n_rows must be >= 1")
    if purge_bars < 0:
        raise DataError("purge_bars must be >= 0")
    fractions = (float(train_frac), float(val_frac), float(test_frac))
    if any(value <= 0 for value in fractions):
        raise DataError("all split fractions must be > 0")
    if abs(sum(fractions) - 1.0) > 1e-9:
        raise DataError("split fractions must sum to 1.0")

    n_train = int(n_rows * fractions[0])
    n_val = int(n_rows * fractions[1])
    n_test = n_rows - n_train - n_val
    if min(n_train, n_val, n_test) < 1:
        raise DataError("split produces an empty segment; use more rows or larger fractions")

    train_end = n_train - purge_bars
    val_end = n_train + n_val - purge_bars
    test_start = n_train + n_val
    if train_end < 1 or val_end <= train_end or test_start >= n_rows:
        raise DataError("purge_bars is too large for the requested split")

    return ChronologicalSplit(
        train=np.arange(0, train_end, dtype="int64"),
        val=np.arange(n_train, val_end, dtype="int64"),
        test=np.arange(test_start, n_rows, dtype="int64"),
        purge_bars=int(purge_bars),
    )


def purged_walk_forward(
    n_rows: int,
    n_folds: int,
    *,
    embargo_bars: int = 0,
    min_train_bars: int = 1,
    horizon_bars: int = 1,
) -> list[WalkForwardFold]:
    """Expanding-window walk-forward with purged train and validation tails.

    Data is divided into ``n_folds + 2`` contiguous blocks. Fold ``i`` trains on
    blocks ``0..i``, validates on block ``i+1``, and tests on block ``i+2``.
    The last ``purge_bars`` rows of the combined train and of the validation
    block are removed, where ``purge_bars = horizon_bars + embargo_bars``.
    Folds whose training set is too small are skipped.
    """
    if n_rows < 1:
        raise DataError("n_rows must be >= 1")
    if n_folds < 1:
        raise DataError("n_folds must be >= 1")
    if embargo_bars < 0:
        raise DataError("embargo_bars must be >= 0")
    if min_train_bars < 1:
        raise DataError("min_train_bars must be >= 1")
    if horizon_bars < 1:
        raise DataError("horizon_bars must be >= 1")

    purge = int(horizon_bars) + int(embargo_bars)
    if purge < 1:
        purge = 1
    blocks = np.array_split(np.arange(n_rows, dtype="int64"), n_folds + 2)
    folds: list[WalkForwardFold] = []
    for index in range(n_folds):
        train_parts = blocks[: index + 1]
        val_block = blocks[index + 1]
        test_block = blocks[index + 2]
        if len(test_block) == 0:
            break
        train = np.concatenate(train_parts) if len(train_parts) > 1 else train_parts[0]
        train = train[:-purge] if len(train) > purge else train[:0]
        val = val_block[:-purge] if len(val_block) > purge else val_block[:0]
        if len(train) < min_train_bars or len(val) < 1 or len(test_block) < 1:
            continue
        folds.append(
            WalkForwardFold(
                fold=index + 1,
                train=np.asarray(train, dtype="int64"),
                val=np.asarray(val, dtype="int64"),
                test=np.asarray(test_block, dtype="int64"),
                purge_bars=purge,
            )
        )
    if not folds:
        raise DataError(
            "not enough rows for a valid purged walk-forward; "
            "reduce n_folds or provide more data"
        )
    return folds


def build_dataset(
    features: pd.DataFrame,
    labels: pd.Series,
    indices: Sequence[int] | np.ndarray,
    forward_returns: pd.Series,
) -> Dataset:
    """Build a clean model matrix from feature rows and labels.

    Rows with non-finite feature values or a NaN label are dropped. The
    returned arrays are aligned and in the same order as ``indices``.
    """
    if not isinstance(features, pd.DataFrame) or not isinstance(labels, pd.Series):
        raise DataError("features and labels must be pandas objects")
    missing = [name for name in ("timestamp", *FEATURE_NAMES) if name not in features.columns]
    if missing:
        raise DataError(f"features are missing columns: {', '.join(missing)}")
    if len(labels) != len(features) or len(forward_returns) != len(features):
        raise DataError("labels and forward_returns must align with features")
    if len(indices) == 0:
        raise DataError("indices must not be empty")

    index = np.asarray(list(indices), dtype="int64")
    if index.ndim != 1 or len(np.unique(index)) != len(index):
        raise DataError("indices must be a 1-D sequence of unique positions")
    if index.min() < 0 or index.max() >= len(features):
        raise DataError("indices contain out-of-range positions")

    block_features = features.iloc[index]
    block_labels = labels.iloc[index].to_numpy(dtype="float64")
    block_returns = forward_returns.iloc[index].to_numpy(dtype="float64")
    block_timestamps = block_features["timestamp"].to_numpy(dtype="int64")

    x = block_features.loc[:, list(FEATURE_NAMES)].to_numpy(dtype="float64")
    finite_x = np.all(np.isfinite(x), axis=1)
    finite_y = np.isfinite(block_labels) & np.isfinite(block_returns)
    valid_y = np.isin(block_labels, (0.0, 1.0))
    valid = finite_x & finite_y & valid_y
    if not np.any(valid):
        raise DataError("no usable rows after dropping NaN labels or features")

    return Dataset(
        X=np.ascontiguousarray(x[valid], dtype="float32"),
        y=block_labels[valid].astype("int64"),
        timestamps=block_timestamps[valid],
        forward_returns=block_returns[valid],
        indices=index[valid],
    )