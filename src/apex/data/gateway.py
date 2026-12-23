"""Process-isolated public Binance.US exchange gateway.

The child process owns the CCXT exchange and exposes only a strict JSON-RPC
allowlist. The parent process never receives the exchange object. All RPC
input is treated as untrusted: methods, parameters, duplicate keys, NaN/
Infinity, and oversized messages are rejected before execution.
"""

from __future__ import annotations

import json
import os
import re
import sys
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

from .timeframes import SUPPORTED_TIMEFRAMES

MAX_REQUEST_BYTES = 64 * 1024
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
_ALLOWED_PUBLIC_HOST = "api.binance.us"
_CREDENTIAL_KEY_RE = re.compile(
    r"(api[_-]?key|secret|password|passwd|private[_-]?key|token)", re.IGNORECASE
)

ALLOWED_METHODS = frozenset(
    {
        "hello",
        "fetch_ohlcv",
        "fetch_trades",
        "fetch_order_book",
        "fetch_markets",
        "fetch_timeserviceparams",
        "load_markets",
        "fetch_ticker",
    }
)


class GatewayError(RuntimeError):
    """Base class for gateway protocol/execution errors."""

    code = "gateway_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class GatewayRequestError(GatewayError):
    code = "invalid_request"


class GatewayMethodNotAllowed(GatewayError):
    code = "method_not_allowed"


class GatewayInvalidParams(GatewayError):
    code = "invalid_params"


class GatewayRemoteError(GatewayError):
    code = "exchange_error"


class GatewayTransientError(GatewayError):
    code = "network_error"


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON number not allowed: {value}")


def _no_duplicate_keys(pairs: Sequence[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def loads_strict(text: str) -> Any:
    """Parse JSON while rejecting duplicate keys and NaN/Infinity."""

    def reject_constant(value: str) -> None:
        _reject_constant(value)

    return json.loads(
        text,
        parse_constant=reject_constant,
        object_pairs_hook=_no_duplicate_keys,
    )


def _error(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}


def _validate_id(value: Any) -> str | int:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise GatewayRequestError("request id must be a string or integer")
    if isinstance(value, str) and not value:
        raise GatewayRequestError("request id must not be empty")
    return value


def _params_object(params: Any) -> dict[str, Any]:
    if params is None:
        return {}
    if not isinstance(params, dict):
        raise GatewayInvalidParams("params must be a JSON object")
    return params


def _require_string(params: dict[str, Any], key: str) -> str:
    value = params.get(key)
    if not isinstance(value, str) or not value.strip():
        raise GatewayInvalidParams(f"{key} must be a non-empty string")
    return value


def _optional_int(
    params: dict[str, Any],
    key: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    value = params.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise GatewayInvalidParams(f"{key} must be an integer")
    if not (minimum <= value <= maximum):
        raise GatewayInvalidParams(f"{key} must be in [{minimum}, {maximum}]")
    return value


def _optional_since(params: dict[str, Any]) -> int | None:
    value = params.get("since")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise GatewayInvalidParams("since must be a positive integer or null")
    return value


def _validate_params(method: str, params: Any) -> dict[str, Any]:
    params = _params_object(params)
    if method == "hello":
        if params:
            raise GatewayInvalidParams("hello takes no parameters")
        return {}
    if method == "fetch_ohlcv":
        allowed = {"symbol", "timeframe", "since", "limit"}
        if set(params) - allowed:
            raise GatewayInvalidParams(f"unexpected fetch_ohlcv parameters: {sorted(set(params) - allowed)}")
        _require_string(params, "symbol")
        timeframe = _require_string(params, "timeframe")
        if timeframe not in SUPPORTED_TIMEFRAMES:
            raise GatewayInvalidParams(f"unsupported timeframe: {timeframe!r}")
        _optional_since(params)
        _optional_int(params, "limit", 1000, 1, 1000)
        return params
    if method == "fetch_trades":
        allowed = {"symbol", "since", "limit"}
        if set(params) - allowed:
            raise GatewayInvalidParams(f"unexpected fetch_trades parameters: {sorted(set(params) - allowed)}")
        _require_string(params, "symbol")
        _optional_since(params)
        _optional_int(params, "limit", 1000, 1, 1000)
        return params
    if method == "fetch_order_book":
        allowed = {"symbol", "limit"}
        if set(params) - allowed:
            raise GatewayInvalidParams(f"unexpected fetch_order_book parameters: {sorted(set(params) - allowed)}")
        _require_string(params, "symbol")
        _optional_int(params, "limit", 100, 1, 5000)
        return params
    if method == "fetch_ticker":
        allowed = {"symbol"}
        if set(params) - allowed:
            raise GatewayInvalidParams(f"unexpected fetch_ticker parameters: {sorted(set(params) - allowed)}")
        _require_string(params, "symbol")
        return params
    if method in {"fetch_markets", "fetch_timeserviceparams", "load_markets"}:
        if params:
            raise GatewayInvalidParams(f"{method} takes no parameters")
        return {}
    raise GatewayMethodNotAllowed(f"method not allowed: {method!r}")


def _hello_result(exchange: Any) -> dict[str, Any]:
    return {
        "id": str(getattr(exchange, "id", "")),
        "market_type": str(getattr(exchange, "options", {}).get("defaultType", "spot")),
        "public_only": True,
    }


def _classify_exception(exc: BaseException) -> tuple[str, str]:
    try:
        import ccxt
    except ImportError:
        return "internal_error", "gateway execution dependency unavailable"
    if isinstance(
        exc,
        (
            ccxt.NetworkError,
            ccxt.RequestTimeout,
            ccxt.DDoSProtection,
            ccxt.ExchangeNotAvailable,
            ccxt.RateLimitExceeded,
            ccxt.InvalidNonce,
        ),
    ):
        return "network_error", "transient exchange/network failure"
    if isinstance(exc, ccxt.ExchangeError):
        return "exchange_error", "exchange rejected the request"
    return "internal_error", "gateway execution failed"


def _dispatch(exchange: Any, method: str, params: dict[str, Any]) -> Any:
    if method == "hello":
        return _hello_result(exchange)
    if method == "fetch_ohlcv":
        return exchange.fetch_ohlcv(
            params["symbol"],
            params["timeframe"],
            since=_optional_since(params),
            limit=_optional_int(params, "limit", 1000, 1, 1000),
        )
    if method == "fetch_trades":
        return exchange.fetch_trades(
            params["symbol"],
            since=_optional_since(params),
            limit=_optional_int(params, "limit", 1000, 1, 1000),
        )
    if method == "fetch_order_book":
        return exchange.fetch_order_book(
            params["symbol"],
            limit=_optional_int(params, "limit", 100, 1, 5000),
        )
    if method == "fetch_ticker":
        return exchange.fetch_ticker(params["symbol"])
    if method == "fetch_markets":
        return exchange.fetch_markets()
    if method == "fetch_timeserviceparams":
        return exchange.fetch_timeserviceparams()
    if method == "load_markets":
        return exchange.load_markets()
    raise GatewayMethodNotAllowed(f"method not allowed: {method!r}")


def handle_request(exchange: Any, request: Any) -> dict[str, Any]:
    """Handle one parsed JSON-RPC request without exposing the exchange."""

    if not isinstance(request, dict):
        return {"id": None, **_error("invalid_request", "request must be a JSON object")}
    if set(request) - {"id", "method", "params"}:
        return {"id": request.get("id"), **_error("invalid_request", "unexpected request fields")}
    if "id" not in request or "method" not in request:
        return {"id": request.get("id"), **_error("invalid_request", "missing id or method")}
    request_id: str | int | None
    try:
        request_id = _validate_id(request["id"])
        method = request["method"]
        if not isinstance(method, str) or method not in ALLOWED_METHODS:
            return {"id": request_id, **_error("method_not_allowed", "method is not allowed")}
        params = _validate_params(method, request.get("params"))
        result = _dispatch(exchange, method, params)
    except GatewayError as exc:
        return {"id": request.get("id"), **_error(exc.code, exc.message)}
    except Exception as exc:  # noqa: BLE001 - the parent receives a typed error
        code, message = _classify_exception(exc)
        return {"id": request.get("id"), **_error(code, message)}
    return {"id": request_id, "ok": True, "result": result}


def _read_line_limited(stream: Any, limit: int) -> str | None:
    line = stream.readline(limit + 1)
    if not line:
        return None
    if len(line) > limit or (len(line) == limit + 1 and not line.endswith("\n")):
        raise GatewayRequestError("request line exceeds maximum size")
    return line


def run_server(
    exchange: Any,
    *,
    max_request_bytes: int = MAX_REQUEST_BYTES,
    max_response_bytes: int = MAX_RESPONSE_BYTES,
) -> int:
    """Run the JSON-RPC child server until EOF/termination."""

    if max_request_bytes < 1:
        raise ValueError("max_request_bytes must be positive")
    if max_response_bytes < 1:
        raise ValueError("max_response_bytes must be positive")
    stdin = sys.stdin
    stdout = sys.stdout
    try:
        while True:
            try:
                line = _read_line_limited(stdin, max_request_bytes)
            except GatewayRequestError as exc:
                stdout.write(json.dumps({"id": None, **_error(exc.code, exc.message)}) + "\n")
                stdout.flush()
                return 2
            if line is None:
                return 0
            try:
                request = loads_strict(line)
                response = handle_request(exchange, request)
            except (ValueError, TypeError) as exc:
                response = {"id": None, **_error("invalid_request", str(exc))}
            payload = json.dumps(response, separators=(",", ":"), allow_nan=False)
            if len(payload) > max_response_bytes:
                response = {"id": None, **_error("internal_error", "response exceeds maximum size")}
                payload = json.dumps(response, separators=(",", ":"), allow_nan=False)
            stdout.write(payload + "\n")
            stdout.flush()
            if getattr(exchange, "_exit_after_response", False):
                os._exit(0)
    except (BrokenPipeError, KeyboardInterrupt):
        return 0


def _url_strings(value: Any) -> list[str]:
    """Flatten URL-like string values from a ccxt urls mapping."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        result: list[str] = []
        for item in value.values():
            result.extend(_url_strings(item))
        return result
    if isinstance(value, (list, tuple, set)):
        result = []
        for item in value:
            result.extend(_url_strings(item))
        return result
    return []


def _public_url_candidates(urls: Any) -> list[str]:
    """Return the public/private API URLs an exchange actually exposes.

    Only the ``api.public``/``api.private`` (or top-level ``public``/
    ``private``) endpoints are security-relevant to this gateway.  ccxt's
    binanceus urls map also contains futures/testnet/documentation URLs; those
    are not used by the gateway's spot public methods and must not cause the
    default exchange to be rejected.
    """
    if not isinstance(urls, Mapping):
        return []
    candidates: list[str] = []
    api = urls.get("api")
    sources: list[Mapping[str, Any]] = []
    if isinstance(api, Mapping):
        sources.append(api)
    sources.append(urls)
    for source in sources:
        for key in ("public", "private"):
            if key in source:
                candidates.extend(_url_strings(source[key]))
    return candidates


def _validate_public_urls(urls: Any) -> None:
    candidates = _public_url_candidates(urls)
    if not candidates:
        raise RuntimeError("gateway exchange does not expose a public API URL")
    foreign = [url for url in candidates if not _is_allowed_public_url(url)]
    if foreign:
        raise RuntimeError(
            "gateway exchange public/private URLs must all be https://api.binance.us "
            f"(exact host, no userinfo, port, or suffix confusion); "
            f"found foreign/mixed URL(s): {foreign!r}"
        )


def _is_allowed_public_url(url: str) -> bool:
    """Exact-match the public Binance.US API host.

    The check is on ``urllib.parse`` netloc/host, not a substring: a query
    string, path, userinfo, port, or suffix cannot satisfy it.  Anything
    ambiguous (unparsable, non-https, credentials, explicit port) fails closed.
    """
    try:
        parts = urlsplit(url)
        port = parts.port  # raises ValueError for malformed ports
    except ValueError:
        return False
    if parts.scheme.lower() != "https":
        return False
    if "\\" in url:
        # Parsing differentials: some clients treat '\' as a path separator.
        return False
    if parts.username is not None or parts.password is not None:
        return False
    if port is not None:
        return False
    # Exact authority match. netloc includes any userinfo or port, so those
    # cannot satisfy it; query/fragment are not part of the authority.
    return parts.netloc.lower() == _ALLOWED_PUBLIC_HOST


def build_exchange(enable_rate_limit: bool = True, options: Mapping[str, Any] | None = None) -> Any:
    """Build and validate a public Binance.US spot exchange."""

    import ccxt

    for key in (options or {}):
        if _CREDENTIAL_KEY_RE.search(str(key)):
            raise RuntimeError("gateway options must not contain credentials")

    exchange = ccxt.binanceus(
        {
            "enableRateLimit": enable_rate_limit,
            "options": {"defaultType": "spot", **(dict(options or {}))},
        }
    )
    if str(getattr(exchange, "id", "")).lower() != "binanceus":
        raise RuntimeError("gateway exchange must be binanceus")
    if str(getattr(exchange, "options", {}).get("defaultType", "spot")).lower() != "spot":
        raise RuntimeError("gateway exchange must be spot")
    urls = getattr(exchange, "urls", {}) or {}
    _validate_public_urls(urls)
    return exchange


def main() -> int:
    enable_rate_limit = True
    args = sys.argv[1:]
    if "--no-enable-rate-limit" in args:
        enable_rate_limit = False
    elif "--enable-rate-limit" in args:
        pass
    elif args:
        print("gateway usage: gateway.py [--enable-rate-limit | --no-enable-rate-limit]", file=sys.stderr)
        return 2
    try:
        exchange = build_exchange(enable_rate_limit=enable_rate_limit)
        return run_server(exchange)
    except Exception as exc:  # noqa: BLE001 - child startup failure
        print(f"gateway startup failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())