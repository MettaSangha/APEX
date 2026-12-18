"""Object-level public-only boundary tests."""

from __future__ import annotations

import pytest

from apex.safety import (
    PublicExchangeView,
    SafetyViolation,
    assert_binanceus_spot,
    enforce_public_only,
    scan_for_credentials,
)


class FakeExchange:
    id = "binanceus"
    options = {"defaultType": "spot"}

    def __init__(self) -> None:
        self.calls: list[str] = []

    def fetch_ohlcv(self, *args, **kwargs):
        self.calls.append("fetch_ohlcv")
        return [[1704067200000, 1.0, 1.1, 0.9, 1.05, 10.0]]

    def create_order(self, *args, **kwargs):
        raise AssertionError("create_order must never be called through the public view")

    def fetch_balance(self, *args, **kwargs):
        raise AssertionError("fetch_balance must never be called through the public view")


def test_public_view_allows_only_whitelisted_methods() -> None:
    raw = FakeExchange()
    view = PublicExchangeView(raw)
    df = view.fetch_ohlcv("BTC/USD", "1h")
    assert len(df) == 1
    with pytest.raises(SafetyViolation):
        view.create_order("BTC/USD", "market", "buy", 1.0)
    with pytest.raises(SafetyViolation):
        view.fetch_balance()


def test_enforce_rejects_non_binanceus() -> None:
    class Other:
        id = "binance"
        options = {"defaultType": "spot"}

    with pytest.raises(SafetyViolation):
        enforce_public_only(Other())


def test_enforce_rejects_futures() -> None:
    class Futures:
        id = "binanceus"
        options = {"defaultType": "future"}

    with pytest.raises(SafetyViolation):
        enforce_public_only(Futures())


def test_enforce_accepts_nested_ccxt_api_public_url() -> None:
    class Nested:
        id = "binanceus"
        options = {"defaultType": "spot"}
        urls = {"api": {"public": "https://api.binance.us/api/v3"}}

    view = enforce_public_only(Nested())
    assert isinstance(view, PublicExchangeView)


def test_enforce_rejects_nested_foreign_public_url() -> None:
    class Nested:
        id = "binanceus"
        options = {"defaultType": "spot"}
        urls = {"api": {"public": "https://api.binance.com/api/v3"}}

    with pytest.raises(SafetyViolation, match="api.binance.us"):
        enforce_public_only(Nested())


def test_scan_for_credentials() -> None:
    assert scan_for_credentials({"exchange": {"id": "binanceus"}}) == []
    assert scan_for_credentials({"api_key": "x"})


def test_assert_binanceus_spot_rejects_other() -> None:
    class Cfg:
        class exchange:
            id = "binance"
            market_type = "spot"
            public_only = True

    with pytest.raises(SafetyViolation):
        assert_binanceus_spot(Cfg())


def test_assert_safety_rejects_coerced_booleans() -> None:
    """A10: safety checks use identity, not bool() coercion.

    public_only="false" and live_enabled=0 previously passed assert_safety
    because bool("false") is True and bool(0) is False.
    """
    from apex.safety import assert_paper_only, assert_safety

    class Cfg:
        class exchange:
            id = "binanceus"
            market_type = "spot"
            public_only = "false"

        class paper:
            mode = "paper"
            live_enabled = 0

    with pytest.raises(SafetyViolation):
        assert_binanceus_spot(Cfg())
    with pytest.raises(SafetyViolation):
        assert_paper_only(Cfg())
    with pytest.raises(SafetyViolation):
        assert_safety(Cfg())

    class GoodCfg:
        class exchange:
            id = "binanceus"
            market_type = "spot"
            public_only = True

        class paper:
            mode = "paper"
            live_enabled = False

    assert_safety(GoodCfg())
