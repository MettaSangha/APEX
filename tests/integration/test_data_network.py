"""Integration tests against the real Binance.US public REST API.

Run with APEX_ALLOW_NETWORK=1. By default these tests are skipped, and the
unit-test conftest blocks all socket connections outside the integration
marker.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

import pytest

from apex.data import PublicMarketDataClient
from apex.data.pipeline import DataFetchError, ensure_bars
from apex.data.store import LocalDataStore

pytestmark = pytest.mark.integration

requires_network = pytest.mark.skipif(
    os.environ.get("APEX_ALLOW_NETWORK") != "1",
    reason="Set APEX_ALLOW_NETWORK=1 to enable the live Binance.US public-data test",
)


@requires_network
def test_btc_usd_1h_smoke() -> None:
    client = PublicMarketDataClient()
    df = client.fetch_ohlcv("BTC/USD", "1h", limit=5)

    assert not df.empty
    assert list(df.columns) == [
        "timestamp",
        "symbol",
        "timeframe",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "source",
        "fetched_at",
    ]
    assert df["symbol"].unique().tolist() == ["BTC/USD"]
    assert df["timeframe"].unique().tolist() == ["1h"]
    assert df["timestamp"].is_monotonic_increasing
    assert df["timestamp"].is_unique
    assert (df["high"] >= df[["open", "low", "close"]].max(axis=1)).all()
    assert (df["low"] <= df[["open", "high", "close"]].min(axis=1)).all()
    assert (df[["open", "high", "low", "close", "volume"]] >= 0).all().all()


@requires_network
def test_btc_usd_1h_range_smoke() -> None:
    client = PublicMarketDataClient()
    latest = client.fetch_ohlcv("BTC/USD", "1h", limit=1)
    assert len(latest) == 1
    end = int(latest["timestamp"].iloc[0])
    start = end - 2 * 3_600_000
    df = client.fetch_range("BTC/USD", "1h", start, end)

    assert len(df) >= 1
    assert df["timestamp"].between(start, end, inclusive="left").all()
    assert df["timestamp"].is_monotonic_increasing
    assert df["timestamp"].is_unique


@requires_network
def test_ensure_bars_live_1h_grid() -> None:
    """Real exchange -> store -> verified 1h grid (last 3 closed hours)."""
    client = PublicMarketDataClient()
    store = LocalDataStore(":memory:")
    try:
        latest = client.fetch_ohlcv("BTC/USD", "1h", limit=1)
        assert len(latest) == 1
        end = int(latest["timestamp"].iloc[0])
        start = end - 3 * 3_600_000
        frame = ensure_bars(client, store, "BTC/USD", "1h", start, end)
        assert len(frame) == 3
        assert frame["timestamp"].tolist() == [
            start,
            start + 3_600_000,
            start + 7_200_000,
        ]
    except DataFetchError:
        pytest.skip("live 1h window unavailable or incomplete")
    finally:
        store.close()


@requires_network
def test_ensure_bars_live_1w_monday_grid() -> None:
    """Real exchange -> store -> verified Monday-opened 1w grid (recent weeks)."""
    client = PublicMarketDataClient()
    store = LocalDataStore(":memory:")
    week = 7 * 24 * 3_600_000
    weekly = client.fetch_ohlcv("BTC/USD", "1w", limit=6)
    assert len(weekly) >= 4
    # Exclude the two most recent bars: the last is the current partial week
    # and the one before may also be incomplete depending on the boundary.
    start = int(weekly["timestamp"].iloc[-5])
    end = int(weekly["timestamp"].iloc[-3])
    try:
        frame = ensure_bars(client, store, "BTC/USD", "1w", start, end)
    except DataFetchError:
        pytest.skip("live 1w window unavailable or incomplete")
    finally:
        store.close()

    assert frame["timestamp"].tolist() == [start, start + week]
    assert all(
        datetime.fromtimestamp(ts / 1000, tz=timezone.utc).weekday() == 0
        for ts in frame["timestamp"]
    )
