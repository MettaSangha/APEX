"""Hard safety boundaries for APEX v2.

The module enforces the four contract edges that matter most:
- Binance.US spot only.
- Public market data only.
- No credentials.
- Paper trading only.
"""

from __future__ import annotations

import re
from dataclasses import asdict, is_dataclass
from typing import Any

ALLOWED_PUBLIC_METHODS = frozenset(
    {
        "fetch_ohlcv",
        "fetch_ticker",
        "fetch_trades",
        "fetch_markets",
        "fetch_order_book",
        "fetch_timeserviceparams",
        "load_markets",
    }
)

_FORBIDDEN_KEY = re.compile(r"(api[_-]?key|apikey|secret|password|passwd|private[_-]?key|token)", re.I)


class SafetyViolation(RuntimeError):
    """Raised when a safety boundary is crossed."""


class PublicExchangeView:
    """Expose only the public market-data methods on an exchange object.

    Attribute access for anything outside ALLOWED_PUBLIC_METHODS raises
    SafetyViolation. This is the object-level boundary used by tests and by
    the rest of the application; callers must not retain the raw exchange.
    """

    def __init__(self, exchange: Any) -> None:
        self._exchange = exchange

    def __getattr__(self, name: str) -> Any:
        if name in ALLOWED_PUBLIC_METHODS:
            return getattr(self._exchange, name)
        raise SafetyViolation(
            f"Exchange method '{name}' is not allowed. "
            f"APEX permits only public market-data methods: {sorted(ALLOWED_PUBLIC_METHODS)}"
        )

    def __repr__(self) -> str:
        return f"PublicExchangeView({getattr(self._exchange, 'id', 'unknown')})"


def _public_url_candidates(urls: Any) -> list[str]:
    if not isinstance(urls, dict):
        return []

    def flatten(value: Any) -> list[str]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, dict):
            return [item for nested in value.values() for item in flatten(nested)]
        if isinstance(value, list):
            return [item for nested in value for item in flatten(nested)]
        return []

    # ccxt has used both a top-level "public" URL map and a nested
    # "api" -> "public" URL map depending on version. Prefer the nested api
    # public map when present so a stale or foreign top-level URL cannot
    # satisfy the check; otherwise fall back to the top-level map.
    api = urls.get("api")
    if isinstance(api, dict) and "public" in api:
        return flatten(api["public"])
    return flatten(urls.get("public"))


def enforce_public_only(exchange: Any) -> PublicExchangeView:
    """Return a public-only view, failing closed on non-binanceus or non-spot."""
    exchange_id = str(getattr(exchange, "id", "")).lower()
    if exchange_id != "binanceus":
        raise SafetyViolation(f"Only Binance.US spot is allowed; got exchange id {exchange_id!r}")
    options = getattr(exchange, "options", {}) or {}
    default_type = str(options.get("defaultType", "spot")).lower()
    if default_type != "spot":
        raise SafetyViolation(f"Only Binance.US spot is allowed; got defaultType={default_type!r}")
    candidates = _public_url_candidates(getattr(exchange, "urls", {}) or {})
    if not any("api.binance.us" in candidate for candidate in candidates):
        raise SafetyViolation(
            "Exchange does not expose an api.binance.us public URL; refusing to use it"
        )
    return PublicExchangeView(exchange)


def scan_for_credentials(value: Any) -> list[str]:
    """Return paths to keys that look like credentials."""
    findings: list[str] = []

    def walk(obj: Any, path: str) -> None:
        if is_dataclass(obj) and not isinstance(obj, type):
            obj = asdict(obj)
        if isinstance(obj, dict):
            for key, item in obj.items():
                key_text = str(key)
                child = f"{path}.{key_text}" if path else key_text
                if _FORBIDDEN_KEY.search(key_text):
                    findings.append(child)
                walk(item, child)
        elif isinstance(obj, (list, tuple, set)):
            for index, item in enumerate(obj):
                walk(item, f"{path}[{index}]")

    walk(value, "")
    return findings


def assert_no_credentials(value: Any) -> None:
    findings = scan_for_credentials(value)
    if findings:
        raise SafetyViolation(f"Credential-like configuration keys are forbidden: {findings}")


def assert_binanceus_spot(config: Any) -> None:
    exchange = getattr(config, "exchange", None)
    if exchange is None:
        raise SafetyViolation("Configuration is missing [exchange]")
    if str(getattr(exchange, "id", "")).lower() != "binanceus":
        raise SafetyViolation(f"Exchange must be binanceus; got {getattr(exchange, 'id', None)!r}")
    if str(getattr(exchange, "market_type", "")).lower() != "spot":
        raise SafetyViolation(f"Market type must be spot; got {getattr(exchange, 'market_type', None)!r}")
    if getattr(exchange, "public_only", False) is not True:
        raise SafetyViolation("public_only must be true")


def assert_paper_only(config: Any) -> None:
    paper = getattr(config, "paper", None)
    if paper is None:
        raise SafetyViolation("Configuration is missing [paper]")
    if str(getattr(paper, "mode", "")).lower() != "paper":
        raise SafetyViolation(f"Paper mode required; got {getattr(paper, 'mode', None)!r}")
    if getattr(paper, "live_enabled", True) is not False:
        raise SafetyViolation("live_enabled must be false")


def assert_safety(config: Any) -> None:
    assert_binanceus_spot(config)
    assert_paper_only(config)
    assert_no_credentials(config)


__all__ = [
    "ALLOWED_PUBLIC_METHODS",
    "PublicExchangeView",
    "SafetyViolation",
    "assert_binanceus_spot",
    "assert_no_credentials",
    "assert_paper_only",
    "assert_safety",
    "enforce_public_only",
    "scan_for_credentials",
]
