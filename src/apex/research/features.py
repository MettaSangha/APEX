"""Supervised features for bar-level classification.

Every feature at row ``t`` is computed from bars at or before ``t`` only. Labels
use the close at ``t + horizon_bars`` and are constructed separately so the
feature path cannot accidentally see the future.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

REQUIRED_BAR_COLUMNS = ("timestamp", "open", "high", "low", "close", "volume")
DEFAULT_WARMUP_BARS = 96

FEATURE_NAMES: tuple[str, ...] = (
    "log_ret_1",
    "log_ret_2",
    "log_ret_4",
    "log_ret_8",
    "ema_24_dev",
    "ema_96_dev",
    "ma_ratio_96",
    "vol_24",
    "rsi_14",
    "volume_z_24",
    "log_vol_24",
    "vwap_24_dev",
    "hour_sin",
    "hour_cos",
)


class FeatureError(ValueError):
    """Raised when bars are missing, malformed, or too short."""


def _as_float(series: pd.Series, name: str) -> pd.Series:
    values = pd.to_numeric(series, errors="coerce")
    return values.astype("float64")


def _validate_bars(bars: pd.DataFrame, warmup_bars: int) -> pd.DataFrame:
    if not isinstance(bars, pd.DataFrame):
        raise FeatureError("bars must be a pandas DataFrame")
    if warmup_bars < 1:
        raise FeatureError("warmup_bars must be >= 1")
    missing = [column for column in REQUIRED_BAR_COLUMNS if column not in bars.columns]
    if missing:
        raise FeatureError(f"bars are missing columns: {', '.join(missing)}")

    df = bars.loc[:, list(REQUIRED_BAR_COLUMNS)].copy()
    ts = pd.to_numeric(df["timestamp"], errors="coerce")
    if ts.isna().any():
        raise FeatureError("timestamp contains missing or non-numeric values")
    ts_values = ts.to_numpy(dtype="float64")
    if not np.all(np.equal(np.mod(ts_values, 1.0), 0.0)):
        raise FeatureError("timestamp must be integer epoch milliseconds")
    df["timestamp"] = ts.astype("int64")
    for column in ("open", "high", "low", "close", "volume"):
        df[column] = _as_float(df[column], column)

    values = df[list(("open", "high", "low", "close", "volume"))].to_numpy(dtype="float64")
    if not np.all(np.isfinite(values)):
        raise FeatureError("OHLCV contains non-finite values")
    if np.any(values[:, 0] <= 0) or np.any(values[:, 1] <= 0) or np.any(values[:, 2] <= 0) or np.any(values[:, 3] <= 0):
        raise FeatureError("open, high, low and close must be positive")
    if np.any(values[:, 4] < 0):
        raise FeatureError("volume must be non-negative")
    if np.any(values[:, 1] < np.maximum(values[:, 0], values[:, 3])):
        raise FeatureError("high must be >= max(open, close)")
    if np.any(values[:, 2] > np.minimum(values[:, 0], values[:, 3])):
        raise FeatureError("low must be <= min(open, close)")

    df = df.sort_values("timestamp", kind="mergesort").reset_index(drop=True)
    if df["timestamp"].duplicated().any():
        raise FeatureError("bar timestamps must be unique")
    if len(df) < warmup_bars + 2:
        raise FeatureError(
            f"need at least {warmup_bars + 2} bars for warmup_bars={warmup_bars}, got {len(df)}"
        )
    return df


def _rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    rsi = rsi.mask((avg_loss == 0) & (avg_gain > 0), 100.0)
    rsi = rsi.mask((avg_loss == 0) & (avg_gain == 0), 50.0)
    return rsi


def build_features(
    bars: pd.DataFrame,
    warmup_bars: int = DEFAULT_WARMUP_BARS,
) -> pd.DataFrame:
    """Return feature rows (plus ``timestamp``) after the warmup period.

    The returned frame has columns ``timestamp`` followed by
    :data:`FEATURE_NAMES`. Rows with insufficient history are dropped. Feature
    values may still be NaN where a rolling window is undefined; the dataset
    builder is responsible for dropping those rows explicitly.
    """
    df = _validate_bars(bars, warmup_bars)
    close = df["close"]
    volume = df["volume"]
    high = df["high"]
    low = df["low"]

    log_ret_1 = np.log(close).diff()
    log_ret_2 = np.log(close).diff(2)
    log_ret_4 = np.log(close).diff(4)
    log_ret_8 = np.log(close).diff(8)

    ema_24 = close.ewm(span=24, adjust=False, min_periods=24).mean()
    ema_96 = close.ewm(span=96, adjust=False, min_periods=96).mean()
    ma_96 = close.rolling(96, min_periods=96).mean()

    returns = np.log(close).diff()
    vol_24 = returns.rolling(24, min_periods=24).std()

    rsi_14 = _rsi(close, 14)

    log_volume = np.log1p(volume)
    volume_mean = log_volume.rolling(24, min_periods=24).mean()
    volume_std = log_volume.rolling(24, min_periods=24).std(ddof=0)
    log_vol_24 = log_volume - volume_mean
    volume_z_24 = (log_volume - volume_mean) / (volume_std + 1e-12)

    tp = (high + low + close) / 3.0
    volume_sum = volume.rolling(24, min_periods=24).sum()
    tp_volume_sum = (tp * volume).rolling(24, min_periods=24).sum()
    vwap_24 = tp_volume_sum / volume_sum.replace(0.0, np.nan)
    vwap_24_dev = close / vwap_24 - 1.0

    timestamps = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
    hour = timestamps.dt.hour + (timestamps.dt.minute / 60.0)
    hour_sin = np.sin(2.0 * np.pi * hour / 24.0)
    hour_cos = np.cos(2.0 * np.pi * hour / 24.0)

    features = pd.DataFrame(
        {
            "timestamp": df["timestamp"].to_numpy(dtype="int64"),
            "log_ret_1": log_ret_1.to_numpy(dtype="float64"),
            "log_ret_2": log_ret_2.to_numpy(dtype="float64"),
            "log_ret_4": log_ret_4.to_numpy(dtype="float64"),
            "log_ret_8": log_ret_8.to_numpy(dtype="float64"),
            "ema_24_dev": (close / ema_24 - 1.0).to_numpy(dtype="float64"),
            "ema_96_dev": (close / ema_96 - 1.0).to_numpy(dtype="float64"),
            "ma_ratio_96": (close / ma_96 - 1.0).to_numpy(dtype="float64"),
            "vol_24": vol_24.to_numpy(dtype="float64"),
            "rsi_14": rsi_14.to_numpy(dtype="float64"),
            "volume_z_24": volume_z_24.to_numpy(dtype="float64"),
            "log_vol_24": log_vol_24.to_numpy(dtype="float64"),
            "vwap_24_dev": vwap_24_dev.to_numpy(dtype="float64"),
            "hour_sin": hour_sin.to_numpy(dtype="float64"),
            "hour_cos": hour_cos.to_numpy(dtype="float64"),
        }
    )
    features = features.iloc[warmup_bars:].reset_index(drop=True)
    features = features.replace([np.inf, -np.inf], np.nan)
    return features


def feature_frame(
    bars: pd.DataFrame,
    warmup_bars: int = DEFAULT_WARMUP_BARS,
) -> pd.DataFrame:
    """Return only the feature columns (no timestamp), for model fitting."""
    features = build_features(bars, warmup_bars=warmup_bars)
    return features.loc[:, list(FEATURE_NAMES)]