"""Regression tests for paginated/market-data integrity (C4)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from apex.data import DataValidationError, PublicMarketDataClient
from apex.data.pipeline import DataFetchError

START = 1_704_067_200_000
HOUR = 3_600_000
BAR = [START, 100.0, 101.0, 99.0, 100.5, 10.0]
CHILD = Path(__file__).parent / "gateway_fake_child.py"


def _bar(offset: int, *, o: float = 100.0, h: float = 101.0, l: float = 99.0, c: float = 100.5, v: float = 10.0):
    return [START + offset * HOUR, o, h, l, c, v]


def _rows(count: int) -> list[list[float]]:
    return [_bar(i) for i in range(count)]


@pytest.fixture()
def make_client(tmp_path):
    clients: list[PublicMarketDataClient] = []
    counter = 0

    def make(scenario: dict | None = None, **kwargs):
        nonlocal counter
        scenario = dict(scenario or {"ohlcv": {"rows": [BAR]}})
        scenario["calls_path"] = str(tmp_path / f"calls-{counter}.log")
        scenario_path = tmp_path / f"scenario-{counter}.json"
        scenario_path.write_text(json.dumps(scenario), encoding="utf-8")
        client = PublicMarketDataClient(
            gateway_command=[sys.executable, str(CHILD), str(scenario_path)],
            **kwargs,
        )
        clients.append(client)
        counter += 1
        return client, tmp_path / f"calls-{counter - 1}.log"

    yield make
    for client in clients:
        client.close()


def _call_count(calls_path: Path) -> int:
    return len(calls_path.read_text(encoding="utf-8").splitlines()) if calls_path.exists() else 0


def test_fetch_range_continues_past_short_page(make_client) -> None:
    client, calls = make_client({"ohlcv": {"rows": _rows(4)}})
    df = client.fetch_range("BTC/USD", "1h", START, START + 4 * HOUR, limit=2)

    assert len(df) == 4
    assert df["timestamp"].tolist() == [START + i * HOUR for i in range(4)]
    assert _call_count(calls) == 3


def test_fetch_range_gap_reports_and_can_raise(make_client) -> None:
    client, _ = make_client({"ohlcv": {"rows": _rows(9)}})
    reported = client.fetch_range(
        "BTC/USD",
        "1h",
        START,
        START + 10 * HOUR,
        limit=10,
        on_gap="report",
    )
    assert len(reported) == 9
    assert reported.attrs["gaps"]
    assert reported.attrs["complete"] is False

    with pytest.raises(DataValidationError):
        client.fetch_range(
            "BTC/USD",
            "1h",
            START,
            START + 10 * HOUR,
            limit=10,
            on_gap="raise",
        )


def test_fetch_ohlcv_internal_gap_is_reported(make_client) -> None:
    client, _ = make_client({"ohlcv": {"rows": [_bar(0), _bar(2)]}})
    df = client.fetch_ohlcv("BTC/USD", "1h", limit=2)

    assert len(df) == 2
    assert df.attrs["gaps"]
    assert df.attrs["complete"] is None

    strict, _ = make_client({"ohlcv": {"rows": [_bar(0), _bar(2)]}})
    with pytest.raises(DataValidationError):
        strict.fetch_ohlcv("BTC/USD", "1h", limit=2, on_gap="raise")


def test_fetch_ohlcv_rejects_misaligned_bar(make_client) -> None:
    client, _ = make_client(
        {"ohlcv": {"rows": [[START + HOUR // 2, 100.0, 101.0, 99.0, 100.5, 10.0]]}}
    )
    with pytest.raises(DataValidationError):
        client.fetch_ohlcv("BTC/USD", "1h", limit=1)


def test_fetch_ohlcv_rejects_boolean_numeric(make_client) -> None:
    client, _ = make_client({"ohlcv": {"rows": [[START, True, 101.0, 99.0, 100.5, 10.0]]}})
    with pytest.raises(DataValidationError):
        client.fetch_ohlcv("BTC/USD", "1h", limit=1)


def test_fetch_ohlcv_rejects_string_numeric(make_client) -> None:
    client, _ = make_client({"ohlcv": {"rows": [[START, "100.0", 101.0, 99.0, 100.5, 10.0]]}})
    with pytest.raises(DataValidationError):
        client.fetch_ohlcv("BTC/USD", "1h", limit=1)


def test_fetch_range_rejects_boolean_numeric(make_client) -> None:
    client, _ = make_client({"ohlcv": {"rows": [[START, True, 101.0, 99.0, 100.5, 10.0]]}})
    with pytest.raises(DataValidationError):
        client.fetch_range("BTC/USD", "1h", START, START + HOUR, limit=10)


def test_fetch_range_rejects_string_numeric(make_client) -> None:
    client, _ = make_client({"ohlcv": {"rows": [[START, "100.0", 101.0, 99.0, 100.5, 10.0]]}})
    with pytest.raises(DataValidationError):
        client.fetch_range("BTC/USD", "1h", START, START + HOUR, limit=10)


def test_fetch_range_rejects_malformed_timestamp_typed(make_client) -> None:
    client, _ = make_client({"ohlcv": {"rows": [["not-a-timestamp", 100.0, 101.0, 99.0, 100.5, 10.0]]}})
    with pytest.raises(DataValidationError):
        client.fetch_range("BTC/USD", "1h", START, START + HOUR, limit=10)


def test_fetch_range_rejects_identical_duplicates_across_pages(make_client) -> None:
    client, _ = make_client({"pages": [[BAR], [BAR]]})
    with pytest.raises(DataValidationError):
        client.fetch_range("BTC/USD", "1h", START, START + 2 * HOUR, limit=1)


def test_fetch_range_raises_on_repeated_page(make_client) -> None:
    client, _ = make_client({"pages": [[BAR]]})
    with pytest.raises(DataValidationError):
        client.fetch_range("BTC/USD", "1h", START, START + 2 * HOUR, limit=1)


def test_fetch_trades_rejects_missing_required_fields(make_client) -> None:
    client, _ = make_client({"trades": {"rows": [{"id": "t1", "timestamp": START, "price": 100.0}]}})
    with pytest.raises(DataValidationError):
        client.fetch_trades("BTC/USD", limit=10)


def test_fetch_trades_rejects_boolean_price(make_client) -> None:
    client, _ = make_client(
        {"trades": {"rows": [{"id": "t1", "timestamp": START, "price": True, "amount": 1.0}]}}
    )
    with pytest.raises(DataValidationError):
        client.fetch_trades("BTC/USD", limit=10)


def test_fetch_order_book_rejects_string_price(make_client) -> None:
    client, _ = make_client({"order_book": {"bids": [["100.0", 1.0]], "asks": []}})
    with pytest.raises(DataValidationError):
        client.fetch_order_book("BTC/USD", limit=10)


def test_fetch_order_book_rejects_unsorted_asks(make_client) -> None:
    client, _ = make_client(
        {"order_book": {"bids": [], "asks": [[101.0, 1.0], [100.0, 2.0]]}}
    )
    with pytest.raises(DataValidationError):
        client.fetch_order_book("BTC/USD", limit=10)