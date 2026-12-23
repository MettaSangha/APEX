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


class SafetyViolation(RuntimeError):
    """Raised when a safety boundary is crossed."""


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
    if not bool(getattr(exchange, "public_only", False)):
        raise SafetyViolation("public_only must be true")


def assert_paper_only(config: Any) -> None:
    paper = getattr(config, "paper", None)
    if paper is None:
        raise SafetyViolation("Configuration is missing [paper]")
    if str(getattr(paper, "mode", "")).lower() != "paper":
        raise SafetyViolation(f"Paper mode required; got {getattr(paper, 'mode', None)!r}")
    if bool(getattr(paper, "live_enabled", True)):
        raise SafetyViolation("live_enabled must be false")


def assert_safety(config: Any) -> None:
    assert_binanceus_spot(config)
    assert_paper_only(config)
    assert_no_credentials(config)


__all__ = [
    "ALLOWED_PUBLIC_METHODS",
    "SafetyViolation",
    "assert_binanceus_spot",
    "assert_no_credentials",
    "assert_paper_only",
    "assert_safety",
    "scan_for_credentials",
]
