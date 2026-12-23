from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

CHILD = Path(__file__).parent / "gateway_fake_child.py"
START = 1_704_067_200_000
BAR = [START, 100.0, 101.0, 99.0, 100.5, 10.0]


class GatewayChild:
    def __init__(self, scenario: dict) -> None:
        self._tmp = tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        )
        json.dump(scenario, self._tmp)
        self._tmp.close()
        self.proc = subprocess.Popen(
            [sys.executable, str(CHILD), self._tmp.name],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

    def request(self, payload: object, *, raw: str | None = None) -> dict:
        line = raw if raw is not None else json.dumps(payload, separators=(",", ":"))
        assert self.proc.stdin is not None
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()
        assert self.proc.stdout is not None
        line = self.proc.stdout.readline()
        if not line:
            return {"id": None, "ok": False, "error": {"code": "closed", "message": "child closed"}}
        return json.loads(line)

    def close(self) -> None:
        if self.proc.poll() is None:
            assert self.proc.stdin is not None
            self.proc.stdin.close()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        Path(self._tmp.name).unlink(missing_ok=True)


@pytest.fixture()
def child_factory():
    children: list[GatewayChild] = []

    def make(scenario: dict | None = None) -> GatewayChild:
        child = GatewayChild(scenario or {"ohlcv": {"rows": [BAR]}})
        children.append(child)
        return child

    yield make
    for child in children:
        child.close()


def test_child_hello_metadata(child_factory) -> None:
    child = child_factory()
    response = child.request({"id": 1, "method": "hello"})
    assert response["ok"] is True
    assert response["result"] == {
        "id": "binanceus",
        "market_type": "spot",
        "public_only": True,
    }


def test_child_fetch_ohlcv(child_factory) -> None:
    child = child_factory({"ohlcv": {"rows": [BAR]}})
    response = child.request(
        {
            "id": 2,
            "method": "fetch_ohlcv",
            "params": {"symbol": "BTC/USD", "timeframe": "1h", "limit": 10},
        }
    )
    assert response["ok"] is True
    assert response["result"] == [BAR]


def test_child_fetch_ticker(child_factory) -> None:
    child = child_factory({"ticker": {"symbol": "BTC/USD", "last": 100.0}})
    response = child.request(
        {"id": 7, "method": "fetch_ticker", "params": {"symbol": "BTC/USD"}}
    )
    assert response["ok"] is True
    assert response["result"] == {"symbol": "BTC/USD", "last": 100.0}


def test_build_exchange_rejects_credential_options() -> None:
    from apex.data.gateway import build_exchange

    with pytest.raises(RuntimeError, match="credentials"):
        build_exchange(options={"apiKey": "test-only-value"})


@pytest.mark.parametrize(
    "key",
    [
        "apiKey",
        "api_key",
        "api_secret",
        "secret",
        "password",
        "passwd",
        "privateKey",
        "token",
    ],
)
def test_build_exchange_rejects_credential_options_by_key(key: str) -> None:
    from apex.data.gateway import build_exchange

    with pytest.raises(RuntimeError, match="credentials"):
        build_exchange(options={key: "test-only-value"})


class _FakeExchange:
    def __init__(
        self,
        *,
        exchange_id: str = "binanceus",
        default_type: str = "spot",
        urls: dict | None = None,
    ) -> None:
        self.id = exchange_id
        self.options = {"defaultType": default_type}
        self.urls = urls or {}


def _patch_binanceus(monkeypatch, exchange: _FakeExchange) -> None:
    import ccxt

    monkeypatch.setattr(ccxt, "binanceus", lambda config: exchange)


def test_build_exchange_accepts_binanceus_public_urls(monkeypatch) -> None:
    from apex.data.gateway import build_exchange

    exchange = _FakeExchange(
        urls={
            "api": {
                "public": "https://api.binance.us/api/v3",
                "private": "https://api.binance.us/api/v3",
            }
        }
    )
    _patch_binanceus(monkeypatch, exchange)
    assert build_exchange() is exchange


def test_build_exchange_accepts_real_ccxt_binanceus_urls() -> None:
    from apex.data.gateway import build_exchange

    exchange = build_exchange()
    try:
        assert exchange.id == "binanceus"
        assert exchange.options["defaultType"] == "spot"
    finally:
        closer = getattr(exchange, "close", None)
        if callable(closer):
            closer()
        else:
            session = getattr(exchange, "session", None)
            session_close = getattr(session, "close", None)
            if callable(session_close):
                session_close()


@pytest.mark.parametrize(
    "urls",
    [
        {
            "api": {
                "public": "https://api.binance.com/api/v3",
                "private": "https://api.binance.us/api/v3",
            }
        },
        {
            "api": {
                "public": [
                    "https://api.binance.us/api/v3",
                    "https://api.binance.com/api/v3",
                ],
                "private": "https://api.binance.us/api/v3",
            }
        },
        {
            "public": "https://api.binance.com/api/v3",
            "private": "https://api.binance.us/api/v3",
        },
    ],
)
def test_build_exchange_rejects_foreign_or_mixed_public_urls(monkeypatch, urls) -> None:
    from apex.data.gateway import build_exchange

    _patch_binanceus(monkeypatch, _FakeExchange(urls=urls))
    with pytest.raises(RuntimeError, match="foreign/mixed"):
        build_exchange()


def test_build_exchange_rejects_non_binanceus_identity(monkeypatch) -> None:
    from apex.data.gateway import build_exchange

    _patch_binanceus(
        monkeypatch,
        _FakeExchange(
            exchange_id="binance",
            urls={
                "api": {
                    "public": "https://api.binance.us/api/v3",
                    "private": "https://api.binance.us/api/v3",
                }
            },
        ),
    )
    with pytest.raises(RuntimeError, match="binanceus"):
        build_exchange()


def test_build_exchange_rejects_non_spot_market(monkeypatch) -> None:
    from apex.data.gateway import build_exchange

    _patch_binanceus(
        monkeypatch,
        _FakeExchange(
            default_type="future",
            urls={
                "api": {
                    "public": "https://api.binance.us/api/v3",
                    "private": "https://api.binance.us/api/v3",
                }
            },
        ),
    )
    with pytest.raises(RuntimeError, match="spot"):
        build_exchange()


def test_child_rejects_unauthorized_method(child_factory) -> None:
    child = child_factory()
    response = child.request({"id": 3, "method": "create_order", "params": {}})
    assert response["ok"] is False
    assert response["error"]["code"] == "method_not_allowed"


def test_child_rejects_private_balance_method(child_factory) -> None:
    child = child_factory()
    response = child.request({"id": 8, "method": "fetch_balance", "params": {}})
    assert response["ok"] is False
    assert response["error"]["code"] == "method_not_allowed"


@pytest.mark.parametrize(
    "params",
    [
        {"symbol": "BTC/USD", "timeframe": "1M"},
        {"symbol": "BTC/USD", "timeframe": "1h", "limit": 0},
        {"symbol": "BTC/USD", "timeframe": "1h", "limit": 1001},
        {"symbol": "BTC/USD", "timeframe": "1h", "limit": "10"},
        {"symbol": "BTC/USD", "timeframe": "1h", "limit": True},
        {"symbol": "BTC/USD", "timeframe": "1h", "since": 0},
        {"symbol": "BTC/USD", "timeframe": "1h", "unknown": 1},
        {"timeframe": "1h", "limit": 10},
        {"symbol": "", "timeframe": "1h", "limit": 10},
    ],
)
def test_child_rejects_invalid_fetch_params(child_factory, params) -> None:
    child = child_factory()
    response = child.request({"id": 4, "method": "fetch_ohlcv", "params": params})
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_params"


def test_child_rejects_extra_request_fields(child_factory) -> None:
    child = child_factory()
    response = child.request({"id": 5, "method": "hello", "extra": True})
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"


def test_child_rejects_missing_id_or_method(child_factory) -> None:
    child = child_factory()
    assert child.request({"method": "hello"})["error"]["code"] == "invalid_request"
    assert child.request({"id": 6})["error"]["code"] == "invalid_request"


def test_child_rejects_boolean_id(child_factory) -> None:
    child = child_factory()
    response = child.request({"id": True, "method": "hello"})
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"


@pytest.mark.parametrize(
    "raw",
    [
        "{not json",
        '{"id": 1, "method": "hello", "id": 2}',
        '{"id": 1, "method": "hello", "params": {"x": NaN}}',
        '{"id": 1, "method": "hello", "params": {"x": Infinity}}',
    ],
)
def test_child_rejects_malformed_json(child_factory, raw: str) -> None:
    child = child_factory()
    response = child.request(None, raw=raw)
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"


def test_child_rejects_oversized_request(child_factory) -> None:
    child = child_factory()
    raw = '{"id": 7, "method": "hello", "padding": "' + ("a" * 70_000) + '"}'
    response = child.request(None, raw=raw)
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"
    assert child.proc.wait(timeout=5) == 2