"""Adversarial tests for the parent-side gateway connection."""

from __future__ import annotations

import json
import pickle
import sys
from pathlib import Path

import pytest

from apex.data import PublicMarketDataClient
from apex.data.adapter import DataFetchError
from apex.data.gateway_client import (
    GatewayConnection,
    GatewayConnectionError,
    GatewayProtocolError,
    GatewayTimeoutError,
)
from apex.safety import SafetyViolation

MALICIOUS = Path(__file__).parent / "gateway_malicious_child.py"
CHILD = Path(__file__).parent / "gateway_fake_child.py"
HELLO = {
    "id": "binanceus",
    "market_type": "spot",
    "public_only": True,
}
FETCH_PARAMS = {"symbol": "BTC/USD", "timeframe": "1h", "limit": 1}


def _connection(mode: str, *, timeout: float = 2.0, max_response: int = 1024) -> GatewayConnection:
    return GatewayConnection(
        [sys.executable, str(MALICIOUS), mode],
        request_timeout=timeout,
        max_response_bytes=max_response,
    )


@pytest.mark.parametrize(
    "mode",
    ["malformed", "duplicate", "nan", "unknown_id", "oversized"],
)
def test_connection_rejects_protocol_violations(mode: str) -> None:
    connection = _connection(mode)
    try:
        assert connection.request("hello") == HELLO
        with pytest.raises(GatewayProtocolError):
            connection.request("fetch_ohlcv", FETCH_PARAMS)
        assert connection.is_broken
    finally:
        connection.close()


def test_connection_times_out_and_terminates_hung_child() -> None:
    connection = _connection("hang", timeout=0.5)
    try:
        assert connection.request("hello") == HELLO
        with pytest.raises(GatewayTimeoutError):
            connection.request("fetch_ohlcv", FETCH_PARAMS)
        assert connection.is_broken
    finally:
        connection.close()


def test_connection_survives_child_exit_and_reports_failure() -> None:
    connection = _connection("exit")
    try:
        assert connection.request("hello") == HELLO
        with pytest.raises(GatewayConnectionError):
            connection.request("fetch_ohlcv", FETCH_PARAMS)
        assert connection.is_broken
    finally:
        connection.close()


def test_close_is_idempotent_and_blocks_later_requests() -> None:
    connection = _connection("malformed")
    try:
        assert connection.request("hello") == HELLO
        connection.close()
        with pytest.raises(GatewayConnectionError):
            connection.request("hello")
        connection.close()
    finally:
        connection.close()


def test_connection_rejects_non_string_method_and_params() -> None:
    connection = _connection("malformed")
    try:
        assert connection.request("hello") == HELLO
        with pytest.raises(GatewayProtocolError):
            connection.request("", {})
        with pytest.raises(GatewayProtocolError):
            connection.request("hello", [])  # type: ignore[arg-type]
    finally:
        connection.close()


def test_connection_rejects_boolean_response_id() -> None:
    connection = _connection("bool_id")
    try:
        with pytest.raises(GatewayProtocolError):
            connection.request("hello")
        assert connection.is_broken
    finally:
        connection.close()


def test_connection_rejects_unserializable_params() -> None:
    connection = _connection("malformed")
    try:
        assert connection.request("hello") == HELLO
        with pytest.raises(GatewayProtocolError):
            connection.request("hello", {"x": float("nan")})
    finally:
        connection.close()


def test_client_rejects_non_public_hello() -> None:
    with pytest.raises(SafetyViolation):
        PublicMarketDataClient(
            gateway_command=[sys.executable, str(MALICIOUS), "bad_hello"]
        )


def test_client_pickle_does_not_expose_marker(tmp_path) -> None:
    import pickle

    scenario = tmp_path / "scenario.json"
    scenario.write_text(
        json.dumps(
            {
                "marker": "fake-gateway-marker",
                "ohlcv": {"rows": [[1_704_067_200_000, 100.0, 101.0, 99.0, 100.5, 10.0]]},
            }
        ),
        encoding="utf-8",
    )
    client = PublicMarketDataClient(
        gateway_command=[sys.executable, str(CHILD), str(scenario)]
    )
    try:
        with pytest.raises(Exception):
            pickle.dumps(client)
        assert "fake-gateway-marker" not in repr(client)
    finally:
        client.close()


def test_client_fails_closed_on_malformed_response() -> None:
    client = PublicMarketDataClient(
        gateway_command=[sys.executable, str(MALICIOUS), "malformed"],
        max_attempts=2,
        base_delay=0.001,
    )
    try:
        with pytest.raises(DataFetchError):
            client.fetch_ohlcv("BTC/USD", "1h", limit=1)
    finally:
        client.close()


def test_client_fails_closed_on_timeout() -> None:
    client = PublicMarketDataClient(
        gateway_command=[sys.executable, str(MALICIOUS), "hang"],
        max_attempts=2,
        base_delay=0.001,
        request_timeout=0.5,
    )
    try:
        with pytest.raises(DataFetchError):
            client.fetch_ohlcv("BTC/USD", "1h", limit=1)
    finally:
        client.close()