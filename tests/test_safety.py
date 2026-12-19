"""Object-level public-only boundary tests."""

from __future__ import annotations

import pytest

from apex.safety import (
    SafetyViolation,
    assert_binanceus_spot,
    scan_for_credentials,
)


def test_leaky_public_view_api_is_removed() -> None:
    import apex.safety as safety

    assert not hasattr(safety, "PublicExchangeView")
    assert not hasattr(safety, "enforce_public_only")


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
