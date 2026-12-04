"""Event-time labels for bar-level classification."""

from __future__ import annotations

import numpy as np
import pandas as pd


class LabelError(ValueError):
    """Raised when a close series cannot produce labels."""


def make_labels(
    close: pd.Series,
    horizon_bars: int = 1,
) -> tuple[pd.Series, pd.Series]:
    """Return ``(label, forward_return)`` aligned to ``close``.

    ``label`` is 1.0 when the close rises over the next ``horizon_bars`` bars,
    0.0 when it falls, and NaN where the forward close is unavailable. The
    label is strictly forward-looking; it must not be used as a feature.
    """
    if not isinstance(close, pd.Series):
        close = pd.Series(close, dtype="float64")
    if int(horizon_bars) != horizon_bars or int(horizon_bars) < 1:
        raise LabelError("horizon_bars must be a positive integer")
    horizon_bars = int(horizon_bars)
    values = pd.to_numeric(close, errors="coerce")
    if values.isna().any():
        raise LabelError("close contains missing or non-numeric values")
    if (values <= 0).any():
        raise LabelError("close must be positive")
    if not np.all(np.isfinite(values.to_numpy(dtype="float64"))):
        raise LabelError("close contains non-finite values")

    forward_return = values.shift(-horizon_bars) / values - 1.0
    label = (forward_return > 0).astype("float64")
    label[forward_return.isna()] = np.nan
    return label, forward_return