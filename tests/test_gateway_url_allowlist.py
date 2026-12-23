"""Regression tests for exact host matching in the gateway URL allowlist.

The allowlist must be an exact ``https://api.binance.us`` host match.  A
substring check accepts attacker-controlled hosts that merely mention the
allowlisted string (query strings, suffixes, userinfo, ports), so these tests
pin the fail-closed behavior.
"""

from __future__ import annotations

import pytest


class _FakeExchange:
    def __init__(self, *, urls: dict) -> None:
        self.id = "binanceus"
        self.options = {"defaultType": "spot"}
        self.urls = urls


def _patch_binanceus(monkeypatch, exchange: _FakeExchange) -> None:
    import ccxt

    monkeypatch.setattr(ccxt, "binanceus", lambda config: exchange)


def _build_with_urls(monkeypatch, urls: dict) -> None:
    from apex.data.gateway import build_exchange

    _patch_binanceus(monkeypatch, _FakeExchange(urls=urls))
    build_exchange()


@pytest.mark.parametrize(
    "evil_url",
    [
        # Query string carrying the allowlisted token.
        "https://evil.example/api?ref=api.binance.us",
        # Suffix confusion: allowlisted host is a suffix of the real host.
        "https://api.binance.us.evil.com/api/v3",
        # Userinfo plus a foreign host.
        "https://user:pass@evil.com/api/v3",
        "https://api.binance.us@evil.com/api/v3",
        # Foreign host with the allowlisted token in the path.
        "https://evil.com/api.binance.us",
        # Explicit non-default port.
        "https://api.binance.us:8443/api/v3",
        # Plain HTTP is not an acceptable public endpoint.
        "http://api.binance.us/api/v3",
        # Backslash parsing differential.
        "https://evil.com\\\\@api.binance.us/api/v3",
        # Malformed port.
        "https://api.binance.us:not-a-port/api/v3",
        # Empty host.
        "https:///api/v3",
    ],
)
def test_rejects_ambiguous_or_foreign_public_urls(
    monkeypatch, evil_url: str
) -> None:
    with pytest.raises(RuntimeError, match="foreign/mixed"):
        _build_with_urls(
            monkeypatch,
            {"api": {"public": evil_url, "private": "https://api.binance.us/api/v3"}},
        )


def test_rejects_mixed_allowed_and_evil_urls(monkeypatch) -> None:
    with pytest.raises(RuntimeError, match="foreign/mixed"):
        _build_with_urls(
            monkeypatch,
            {
                "api": {
                    "public": [
                        "https://api.binance.us/api/v3",
                        "https://api.binance.us.evil.com/api/v3",
                    ],
                    "private": "https://api.binance.us/api/v3",
                }
            },
        )


def test_accepts_exact_allowed_host_including_uppercase(monkeypatch) -> None:
    _build_with_urls(
        monkeypatch,
        {
            "api": {
                "public": "https://api.binance.us/api/v3",
                "private": "https://API.BINANCE.US/sapi/v1/spot/balance",
            }
        },
    )


def test_accepts_allowlisted_url_with_query_or_fragment(monkeypatch) -> None:
    # Query/fragment are not part of the authority; they must not make the
    # URL foreign, and they must not be the only thing carrying the token.
    _build_with_urls(
        monkeypatch,
        {
            "api": {
                "public": "https://api.binance.us/api/v3?symbol=BTCUSDT",
                "private": "https://api.binance.us/api/v3#frag",
            }
        },
    )