"""Parent-side JSON-RPC client for the process-isolated exchange gateway.

The parent holds a subprocess/connection, never the exchange object. Responses
are parsed strictly, schema-checked, size-limited, and timeout-guarded. Failures
close the connection; callers must retry at a higher level or create a new
client.
"""

from __future__ import annotations

import json
import subprocess
import threading
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

from .gateway import loads_strict


class GatewayError(RuntimeError):
    """Base class for gateway transport/protocol errors."""


class GatewayConnectionError(GatewayError):
    """The gateway process exited, the pipe broke, or the connection is unusable."""


class GatewayTimeoutError(GatewayConnectionError):
    """The gateway did not answer within the configured request timeout."""


class GatewayProtocolError(GatewayConnectionError):
    """The gateway violated the JSON-RPC/response contract."""


class GatewayRemoteError(RuntimeError):
    """The gateway returned a typed application error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class GatewayTransientError(GatewayRemoteError):
    """A retryable remote gateway error."""


class GatewayPermanentError(GatewayRemoteError):
    """A non-retryable remote gateway error."""


_TRANSIENT_CODES = frozenset(
    {
        "network_error",
        "request_timeout",
        "rate_limit",
        "exchange_unavailable",
        "invalid_nonce",
    }
)


def _remote_error(code: str, message: str) -> GatewayRemoteError:
    if code in _TRANSIENT_CODES:
        return GatewayTransientError(code, message)
    return GatewayPermanentError(code, message)


def _parse_response_line(line: bytes, max_response_bytes: int) -> dict[str, Any]:
    if len(line) > max_response_bytes or (
        len(line) == max_response_bytes + 1 and not line.endswith(b"\n")
    ):
        raise GatewayProtocolError("response line exceeds maximum size")
    try:
        text = line.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise GatewayProtocolError("response is not valid UTF-8") from exc
    try:
        response = loads_strict(text)
    except (ValueError, TypeError) as exc:
        raise GatewayProtocolError("malformed JSON response") from exc
    if not isinstance(response, dict):
        raise GatewayProtocolError("response must be a JSON object")
    if set(response) - {"id", "ok", "result", "error"}:
        raise GatewayProtocolError("response contains unexpected fields")
    if "id" not in response or "ok" not in response:
        raise GatewayProtocolError("response missing id or ok")
    request_id = response["id"]
    if isinstance(request_id, bool) or not isinstance(request_id, (str, int)):
        raise GatewayProtocolError("response id must be a string or integer")
    if not isinstance(response["ok"], bool):
        raise GatewayProtocolError("response ok must be a boolean")
    if response["ok"]:
        if "result" not in response or "error" in response:
            raise GatewayProtocolError("successful response missing result or containing error")
        return response
    if "result" in response or "error" not in response:
        raise GatewayProtocolError("failed response missing error or containing result")
    error = response["error"]
    if not isinstance(error, dict) or set(error) - {"code", "message"}:
        raise GatewayProtocolError("error must be an object with code and message")
    if not isinstance(error["code"], str) or not isinstance(error["message"], str):
        raise GatewayProtocolError("error code/message must be strings")
    return response


class GatewayConnection:
    """A subprocess gateway connection with a reader thread and request futures."""

    def __init__(
        self,
        command: list[str],
        *,
        request_timeout: float = 30.0,
        max_response_bytes: int = 32 * 1024 * 1024,
    ) -> None:
        if request_timeout <= 0:
            raise ValueError("request_timeout must be > 0")
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be > 0")
        self._command = list(command)
        self._request_timeout = float(request_timeout)
        self._max_response_bytes = int(max_response_bytes)
        self._pending: dict[str | int, Future[Any]] = {}
        self._pending_lock = threading.Lock()
        self._request_lock = threading.Lock()
        self._id_lock = threading.Lock()
        self._next_id = 0
        self._closed = threading.Event()
        self._broken = threading.Event()
        self._proc = subprocess.Popen(
            self._command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        if self._proc.stdin is None or self._proc.stdout is None:
            self.close()
            raise GatewayConnectionError("gateway pipes are unavailable")
        self._reader = threading.Thread(
            target=self._read_loop,
            name="apex-gateway-reader",
            daemon=True,
        )
        self._reader.start()

    @property
    def is_broken(self) -> bool:
        return self._closed.is_set() or self._broken.is_set()

    def _fail_pending(self, exc: BaseException) -> None:
        with self._pending_lock:
            self._broken.set()
            pending = list(self._pending.values())
            self._pending.clear()
        for future in pending:
            if not future.done():
                future.set_exception(exc)

    def _read_loop(self) -> None:
        try:
            while not self._closed.is_set():
                assert self._proc.stdout is not None
                line = self._proc.stdout.readline(self._max_response_bytes + 1)
                if not line:
                    raise GatewayConnectionError("gateway closed the connection")
                response = _parse_response_line(line, self._max_response_bytes)
                with self._pending_lock:
                    future = self._pending.pop(response["id"], None)
                    if future is None:
                        raise GatewayProtocolError(
                            f"response for unknown request id {response['id']!r}"
                        )
                if response["ok"]:
                    future.set_result(response["result"])
                else:
                    error = response["error"]
                    future.set_exception(_remote_error(error["code"], error["message"]))
        except BaseException as exc:
            if not isinstance(exc, GatewayError):
                exc = GatewayConnectionError(str(exc))
            self._fail_pending(exc)

    def _terminate(self) -> None:
        self._closed.set()
        self._broken.set()
        process = self._proc
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if process.stdin is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
        if process.stdout is not None:
            try:
                process.stdout.close()
            except OSError:
                pass
        if self._reader.is_alive():
            self._reader.join(timeout=1)

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        if self._closed.is_set() or self._broken.is_set():
            raise GatewayConnectionError("gateway connection is closed or broken")
        if not isinstance(method, str) or not method:
            raise GatewayProtocolError("method must be a non-empty string")
        if params is not None and not isinstance(params, dict):
            raise GatewayProtocolError("params must be a JSON object or null")

        with self._request_lock:
            if self._closed.is_set() or self._broken.is_set():
                raise GatewayConnectionError("gateway connection is closed or broken")
            with self._id_lock:
                self._next_id += 1
                request_id = self._next_id
            future: Future[Any] = Future()
            with self._pending_lock:
                self._pending[request_id] = future
            payload: dict[str, Any] = {"id": request_id, "method": method}
            if params is not None:
                payload["params"] = params
            try:
                data = (
                    json.dumps(payload, separators=(",", ":"), allow_nan=False)
                    .encode("utf-8")
                    + b"\n"
                )
            except (TypeError, ValueError) as exc:
                raise GatewayProtocolError("request is not JSON-serializable") from exc
            try:
                assert self._proc.stdin is not None
                self._proc.stdin.write(data)
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                self._terminate()
                raise GatewayConnectionError("failed to write gateway request") from exc
            try:
                return future.result(timeout=self._request_timeout)
            except FutureTimeout as exc:
                self._terminate()
                raise GatewayTimeoutError("gateway request timed out") from exc
            except GatewayConnectionError:
                self._terminate()
                raise
            except GatewayRemoteError:
                raise
            finally:
                with self._pending_lock:
                    self._pending.pop(request_id, None)

    def close(self) -> None:
        if self._closed.is_set() and self._broken.is_set():
            return
        self._terminate()


def _close_connection(connection: GatewayConnection | None) -> None:
    if connection is not None:
        connection.close()