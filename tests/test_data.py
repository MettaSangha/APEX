"""Unit tests for the public Binance.US data layer."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

from apex.data import DataValidationError, PublicMarketDataClient
from apex.data.adapter import COLUMNS, SUPPORTED_TIMEFRAMES
from apex.data.gateway_client import GatewayConnection, GatewayPermanentError
from apex.data.pipeline import DataFetchError, ensure_bars, load_range
from apex.data.store import LocalDataStore, ensure_complete
from apex.safety import SafetyViolation

START = 1_704_067_200_000
HOUR = 3_600_000
BAR = [START, 100.0, 101.0, 99.0, 100.5, 10.0]
CHILD = Path(__file__).parent / "gateway_fake_child.py"


def _one_row(timestamp: int, timeframe: str = "1h") -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "timestamp": timestamp,
                "symbol": "BTC/USD",
                "timeframe": timeframe,
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.5,
                "volume": 10.0,
                "source": "binanceus.public",
                "fetched_at": "2024-01-01T00:00:00+00:00",
            }
        ]
    )


def _bar(offset: int, *, o: float = 100.0, h: float = 101.0, l: float = 99.0, c: float = 100.5, v: float = 10.0):
    ts = START + offset * HOUR
    return [ts, o, h, l, c, v]


def _rows(count: int) -> list[list[float]]:
    return [_bar(i) for i in range(count)]


@pytest.fixture()
def make_client(tmp_path):
    clients: list[PublicMarketDataClient] = []

    def make(scenario: dict | None = None, **kwargs):
        scenario = dict(scenario or {"ohlcv": {"rows": [BAR]}})
        calls_path = tmp_path / f"calls-{len(clients)}.log"
        scenario["calls_path"] = str(calls_path)
        scenario_path = tmp_path / f"scenario-{len(clients)}.json"
        scenario_path.write_text(json.dumps(scenario), encoding="utf-8")
        client = PublicMarketDataClient(
            gateway_command=[sys.executable, str(CHILD), str(scenario_path)],
            **kwargs,
        )
        clients.append(client)
        return client, calls_path

    yield make
    for client in clients:
        client.close()


def _call_count(path: Path) -> int:
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def test_fetch_ohlcv_normalizes_and_validates(make_client) -> None:
    client, _ = make_client({"ohlcv": {"rows": _rows(2)}})
    df = client.fetch_ohlcv("BTC/USD", "1h", limit=2)

    assert list(df.columns) == COLUMNS
    assert len(df) == 2
    assert df["symbol"].tolist() == ["BTC/USD", "BTC/USD"]
    assert df["timeframe"].tolist() == ["1h", "1h"]
    assert df["source"].unique().tolist() == ["binanceus.public"]
    assert df["timestamp"].is_monotonic_increasing
    assert df["timestamp"].is_unique
    assert (df["high"] >= df[["open", "low", "close"]].max(axis=1)).all()
    assert (df["low"] <= df[["open", "high", "close"]].min(axis=1)).all()
    assert df["fetched_at"].notna().all()


def test_fetch_ohlcv_rejects_invalid_ohlc(make_client) -> None:
    client, _ = make_client({"ohlcv": {"rows": [[START, 1.0, 0.5, 1.5, 1.0, 1.0]]}})
    with pytest.raises(DataValidationError):
        client.fetch_ohlcv("BTC/USD", "1h")


def test_fetch_ohlcv_rejects_duplicate_timestamps(make_client) -> None:
    rows = [
        [START, 1.0, 1.1, 0.9, 1.05, 1.0],
        [START, 1.0, 1.2, 0.8, 1.1, 1.0],
    ]
    client, _ = make_client({"ohlcv": {"rows": rows}})
    with pytest.raises(DataValidationError):
        client.fetch_ohlcv("BTC/USD", "1h")


def test_fetch_ohlcv_retries_transient_errors(make_client) -> None:
    client, calls = make_client(
        {
            "ohlcv": {"rows": _rows(1)},
            "errors": {"fetch_ohlcv": ["network_error"]},
        },
        max_attempts=3,
        base_delay=0.001,
    )
    df = client.fetch_ohlcv("BTC/USD", "1h")
    assert len(df) == 1
    assert _call_count(calls) == 2


def test_fetch_ohlcv_does_not_retry_non_transient_errors(make_client) -> None:
    client, calls = make_client(
        {"ohlcv": {"rows": _rows(1)}, "errors": {"fetch_ohlcv": "permanent"}},
        max_attempts=4,
        base_delay=0.001,
    )
    with pytest.raises(GatewayPermanentError):
        client.fetch_ohlcv("BTC/USD", "1h")
    assert _call_count(calls) == 1


def test_fetch_range_paginates_and_deduplicates(make_client) -> None:
    client, calls = make_client({"ohlcv": {"rows": _rows(25)}})
    df = client.fetch_range(
        "BTC/USD",
        "1h",
        START,
        START + 25 * HOUR,
        limit=10,
    )

    assert _call_count(calls) == 4
    assert len(df) == 25
    assert df["timestamp"].is_monotonic_increasing
    assert df["timestamp"].is_unique
    assert df["timestamp"].iloc[0] == START
    assert df["timestamp"].iloc[-1] == START + 24 * HOUR


def test_fetch_range_rejects_conflicting_duplicates(make_client) -> None:
    half_hour = 30 * 60_000
    rows = [
        [START + i * half_hour, 100.0 + i, 101.0 + i, 99.0 + i, 100.5 + i, 10.0]
        for i in range(10)
    ]
    conflict = list(rows[8])
    conflict[1] = 999.0

    client, _ = make_client({"pages": [rows, [conflict]]})
    with pytest.raises(DataValidationError):
        client.fetch_range(
            "BTC/USD",
            "30m",
            START,
            START + 25 * 30 * 60_000,
            limit=10,
        )


def test_fetch_range_rejects_invalid_range(make_client) -> None:
    client, calls = make_client({"ohlcv": {"rows": _rows(2)}})
    with pytest.raises(DataValidationError):
        client.fetch_range("BTC/USD", "1h", START, START)
    assert _call_count(calls) == 0


def test_fetch_range_rejects_bad_symbol_before_network(make_client) -> None:
    client, calls = make_client({"ohlcv": {"rows": _rows(2)}})
    with pytest.raises(DataValidationError):
        client.fetch_range("BTC-USD", "1h", START, START + HOUR)
    assert _call_count(calls) == 0


def test_fetch_ohlcv_rejects_bad_symbol_and_timeframe(make_client) -> None:
    client, calls = make_client({"ohlcv": {"rows": _rows(2)}})
    with pytest.raises(DataValidationError):
        client.fetch_ohlcv("BTC-USD", "1h")
    with pytest.raises(DataValidationError):
        client.fetch_ohlcv("BTC/USD", "1M")
    assert _call_count(calls) == 0


def test_empty_response_returns_schema(make_client) -> None:
    client, _ = make_client({"ohlcv": {"rows": []}})
    df = client.fetch_ohlcv("BTC/USD", "1h")
    assert df.empty
    assert list(df.columns) == COLUMNS
    assert str(df["timestamp"].dtype) == "int64"


def test_client_blocks_exchange_and_private_methods(make_client) -> None:
    client, _ = make_client({"ohlcv": {"rows": [BAR]}})
    with pytest.raises(SafetyViolation):
        client._exchange
    with pytest.raises(SafetyViolation):
        client.create_order("BTC/USD", "market", "buy", 1.0)
    with pytest.raises(SafetyViolation):
        client._exchange.fetch_balance()


def test_public_client_rejects_removed_exchange_argument() -> None:
    with pytest.raises(SafetyViolation, match="exchange"):
        PublicMarketDataClient(exchange=object())


def test_public_client_rejects_removed_options_argument() -> None:
    with pytest.raises(SafetyViolation, match="options"):
        PublicMarketDataClient(options={})


def test_public_client_rejects_positional_exchange_argument() -> None:
    with pytest.raises(SafetyViolation, match="exchange"):
        PublicMarketDataClient(object())


def test_parent_holds_gateway_connection_not_exchange(make_client) -> None:
    client, _ = make_client(
        {
            "marker": "fake-gateway-marker",
            "ohlcv": {"rows": [BAR]},
        }
    )
    assert isinstance(client._connection, GatewayConnection)
    assert client._connection._proc is not None
    assert "_exchange" not in client.__dict__
    assert "fake-gateway-marker" not in repr(client)
    assert "fake-gateway-marker" not in repr(client.__dict__)


def test_close_terminates_child_and_fails_closed(make_client) -> None:
    client, _ = make_client({"ohlcv": {"rows": [BAR]}})
    process = client._connection._proc
    client.close()
    assert process.poll() is not None
    with pytest.raises(SafetyViolation):
        client.fetch_ohlcv("BTC/USD", "1h")


def test_client_respawns_after_child_exit(make_client) -> None:
    client, calls = make_client(
        {"ohlcv": {"rows": [BAR]}, "exit_after": 1}
    )
    first = client.fetch_ohlcv("BTC/USD", "1h", limit=1)
    assert len(first) == 1
    second = client.fetch_ohlcv("BTC/USD", "1h", limit=1)
    assert len(second) == 1
    assert _call_count(calls) == 2


def test_supported_timeframes_are_explicit() -> None:
    assert SUPPORTED_TIMEFRAMES == ("1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w")


def test_default_gateway_child_starts_public_hello() -> None:
    client = PublicMarketDataClient()
    try:
        assert client.exchange_id == "binanceus"
        assert client.market_type == "spot"
    finally:
        client.close()


def test_memory_store_reuses_one_database_across_operations() -> None:
    store = LocalDataStore(":memory:")
    try:
        frame = pd.DataFrame(
            {
                "timestamp": [START, START + HOUR],
                "symbol": ["BTC/USD", "BTC/USD"],
                "timeframe": ["1h", "1h"],
                "open": [100.0, 101.0],
                "high": [102.0, 103.0],
                "low": [99.0, 100.0],
                "close": [101.0, 102.0],
                "volume": [10.0, 11.0],
                "source": ["binanceus.public", "binanceus.public"],
                "fetched_at": ["2024-01-01T00:00:00+00:00", "2024-01-01T00:00:00+00:00"],
            }
        )

        assert store.upsert(frame, "BTC/USD", "1h") == 2
        assert store.count("BTC/USD", "1h") == 2

        fetched = store.fetch("BTC/USD", "1h")
        assert len(fetched) == 2
        assert fetched["timestamp"].tolist() == [START, START + HOUR]
        assert store.count("BTC/USD", "1h", START, START + 2 * HOUR) == 2
    finally:
        store.close()


def test_load_range_rejects_gapped_local_range() -> None:
    rows = []
    for index in range(10):
        if index == 4:
            continue
        rows.append(
            {
                "timestamp": START + index * HOUR,
                "symbol": "BTC/USD",
                "timeframe": "1h",
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.5,
                "volume": 10.0,
                "source": "binanceus.public",
                "fetched_at": "2024-01-01T00:00:00+00:00",
            }
        )

    store = LocalDataStore(":memory:")
    try:
        assert store.upsert(pd.DataFrame(rows), "BTC/USD", "1h") == 9
        with pytest.raises(DataFetchError):
            load_range(store, "BTC/USD", "1h", START, START + 10 * HOUR)
    finally:
        store.close()


def test_monday_opened_1w_grid_is_complete() -> None:
    frame = _one_row(START, "1w")
    assert ensure_complete(frame, "BTC/USD", "1w", START, START + 7 * 24 * HOUR) is True


def test_load_range_accepts_monday_opened_1w() -> None:
    store = LocalDataStore(":memory:")
    try:
        assert store.upsert(_one_row(START, "1w"), "BTC/USD", "1w") == 1
        loaded = load_range(store, "BTC/USD", "1w", START, START + 7 * 24 * HOUR)
        assert len(loaded) == 1
        assert int(loaded["timestamp"].iloc[0]) == START
    finally:
        store.close()


def test_1w_grid_rejects_non_monday_timestamp() -> None:
    frame = _one_row(START + HOUR, "1w")
    assert ensure_complete(frame, "BTC/USD", "1w", START, START + 7 * 24 * HOUR) is False


def test_count_for_range_uses_monday_1w_grid() -> None:
    from apex.data.pipeline import _count_for_range

    assert _count_for_range(START, START + 7 * 24 * HOUR, 604_800_000, 1000) == 1


def test_bar_floor_handles_later_weeks() -> None:
    from apex.data.timeframes import bar_floor, is_aligned

    week = 604_800_000
    assert bar_floor(START + 7 * 24 * HOUR, week) == START + 7 * 24 * HOUR
    assert bar_floor(START + 8 * 24 * HOUR, week) == START + 7 * 24 * HOUR
    assert is_aligned(START + 7 * 24 * HOUR, week) is True


def test_file_store_persists_bars_across_reopen(tmp_path) -> None:
    path = tmp_path / "data.sqlite"
    frame = pd.DataFrame(
        {
            "timestamp": [START, START + HOUR],
            "symbol": ["BTC/USD", "BTC/USD"],
            "timeframe": ["1h", "1h"],
            "open": [100.0, 101.0],
            "high": [102.0, 103.0],
            "low": [99.0, 100.0],
            "close": [101.0, 102.0],
            "volume": [10.0, 11.0],
            "source": ["binanceus.public", "binanceus.public"],
            "fetched_at": ["2024-01-01T00:00:00+00:00", "2024-01-01T00:00:00+00:00"],
        }
    )

    with LocalDataStore(path) as store:
        assert store.upsert(frame, "BTC/USD", "1h") == 2

    with LocalDataStore(path) as reopened:
        assert reopened.count("BTC/USD", "1h") == 2
        assert len(reopened.fetch("BTC/USD", "1h")) == 2


def _full_rows(timestamps, timeframe: str = "1h") -> pd.DataFrame:
    """Build full bar rows for the local store / completeness checks."""
    return pd.DataFrame(
        [
            {
                "timestamp": ts,
                "symbol": "BTC/USD",
                "timeframe": timeframe,
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.5,
                "volume": 10.0,
                "source": "binanceus.public",
                "fetched_at": "2024-01-01T00:00:00+00:00",
            }
            for ts in timestamps
        ]
    )


def test_ensure_complete_rejects_duplicate_interior_bar() -> None:
    """A duplicated interior bar with a missing neighbour must not look complete."""
    duplicated = _full_rows([START, START, START + 2 * HOUR])
    assert ensure_complete(duplicated, "BTC/USD", "1h", START, START + 3 * HOUR) is False


def test_ensure_complete_rejects_non_contiguous_weekly_grid() -> None:
    duplicated_week = _full_rows(
        [START, START, START + 2 * 7 * 24 * HOUR], "1w"
    )
    assert (
        ensure_complete(
            duplicated_week,
            "BTC/USD",
            "1w",
            START,
            START + 3 * 7 * 24 * HOUR,
        )
        is False
    )


def test_load_range_rejects_leading_gap() -> None:
    store = LocalDataStore(":memory:")
    try:
        rows = _full_rows([START + HOUR + i * HOUR for i in range(9)])
        assert store.upsert(rows, "BTC/USD", "1h") == 9
        with pytest.raises(DataFetchError):
            load_range(store, "BTC/USD", "1h", START, START + 10 * HOUR)
    finally:
        store.close()


def test_load_range_rejects_trailing_gap() -> None:
    store = LocalDataStore(":memory:")
    try:
        rows = _full_rows([START + i * HOUR for i in range(9)])
        assert store.upsert(rows, "BTC/USD", "1h") == 9
        with pytest.raises(DataFetchError):
            load_range(store, "BTC/USD", "1h", START, START + 10 * HOUR)
    finally:
        store.close()


def test_load_range_rejects_inverted_range() -> None:
    store = LocalDataStore(":memory:")
    try:
        with pytest.raises(DataFetchError):
            load_range(store, "BTC/USD", "1h", START, START)
    finally:
        store.close()


def test_load_range_rejects_missing_week_1w() -> None:
    store = LocalDataStore(":memory:")
    try:
        rows = _full_rows([START, START + 2 * 7 * 24 * HOUR], "1w")
        assert store.upsert(rows, "BTC/USD", "1w") == 2
        with pytest.raises(DataFetchError):
            load_range(store, "BTC/USD", "1w", START, START + 3 * 7 * 24 * HOUR)
    finally:
        store.close()


def test_ensure_bars_fails_closed_on_partial_stub_response(make_client) -> None:
    """Integration: a stub one bar short must raise, never return a partial range."""
    client, calls = make_client({"ohlcv": {"rows": _rows(9)}})  # 9 hours for 10
    store = LocalDataStore(":memory:")
    try:
        # The adapter fails closed on the partial range with a typed
        # DataValidationError before ensure_bars can wrap it; either typed
        # error is acceptable, but a partial frame must never be returned.
        with pytest.raises((DataFetchError, DataValidationError)):
            ensure_bars(client, store, "BTC/USD", "1h", START, START + 10 * HOUR)
        # The failed fetch must not leave a partial or complete range behind;
        # load_range on the resulting store fails closed (empty/incomplete).
        stored = store.fetch("BTC/USD", "1h", START, START + 10 * HOUR)
        assert not ensure_complete(
            stored, "BTC/USD", "1h", START, START + 10 * HOUR
        )
        assert _call_count(calls) > 0
    finally:
        store.close()


def test_ensure_bars_accepts_complete_monday_opened_weekly_grid(make_client) -> None:
    """Integration: a complete Monday-opened 1w fixture is accepted and aligned."""
    week = 7 * 24 * HOUR
    # The gateway fake expects raw [ts, o, h, l, c, v] rows.
    rows = [
        [START + i * week, 100.0, 101.0, 99.0, 100.5, 10.0]
        for i in range(3)
    ]
    client, _ = make_client({"ohlcv": {"rows": rows}})
    store = LocalDataStore(":memory:")
    try:
        frame = ensure_bars(client, store, "BTC/USD", "1w", START, START + 3 * week)
        assert len(frame) == 3
        assert frame["timestamp"].tolist() == [START, START + week, START + 2 * week]
    finally:
        store.close()


def test_ensure_bars_uses_complete_store_without_network(make_client) -> None:
    """Integration: a complete local range is served without calling the exchange."""
    rows = _full_rows([START + i * HOUR for i in range(3)])
    store = LocalDataStore(":memory:")
    try:
        assert store.upsert(rows, "BTC/USD", "1h") == 3
        client, calls = make_client({"ohlcv": {"rows": []}})
        frame = ensure_bars(client, store, "BTC/USD", "1h", START, START + 3 * HOUR)
        assert len(frame) == 3
        assert _call_count(calls) == 0
    finally:
        store.close()
