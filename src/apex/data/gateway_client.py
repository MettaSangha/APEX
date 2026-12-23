"""Parent-side JSON-RPC client for the process-isolated exchange gateway.

The parent holds a subprocess/connection, never the exchange object. Responses
are parsed strictly, schema-checked, size-limited, and timeout-guarded. Failures
close the connection; callers must retry at a higher level or create a new
client.
"""

from __future__ import annotations

import ctypes
import json
import os
import signal
import subprocess
import sys
import threading
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import Any, Sequence

from .gateway import loads_strict

if os.name == "nt":
    import ctypes.wintypes as _wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _PROCESS_ALL_ACCESS = 0x1F0FFF
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    _JobObjectExtendedLimitInformation = 9

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", _wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", _wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", _wintypes.DWORD),
            ("SchedulingClass", _wintypes.DWORD),
        ]

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32.CreateJobObjectW.restype = _wintypes.HANDLE
    _kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _kernel32.SetInformationJobObject.argtypes = [
        _wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_ulong,
    ]
    _kernel32.SetInformationJobObject.restype = _wintypes.BOOL
    _kernel32.AssignProcessToJobObject.argtypes = [
        _wintypes.HANDLE,
        _wintypes.HANDLE,
    ]
    _kernel32.AssignProcessToJobObject.restype = _wintypes.BOOL
    _kernel32.OpenProcess.argtypes = [
        ctypes.c_ulong,
        _wintypes.BOOL,
        ctypes.c_ulong,
    ]
    _kernel32.OpenProcess.restype = _wintypes.HANDLE
    _kernel32.TerminateJobObject.argtypes = [_wintypes.HANDLE, ctypes.c_uint]
    _kernel32.TerminateJobObject.restype = _wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [_wintypes.HANDLE]
    _kernel32.CloseHandle.restype = _wintypes.BOOL
else:
    _kernel32 = None


_ALLOWED_CHILD_ENV = frozenset(
    {
        "SYSTEMROOT",
        "SystemRoot",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "APPDATA",
        "LOCALAPPDATA",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
    }
)


def _normalize_trusted_paths(paths: Sequence[str]) -> list[str]:
    """Normalize trusted PYTHONPATH entries.

    Relative, empty, and duplicate entries are dropped. A relative entry is
    unsafe because it resolves against the child's working directory, which is
    not part of the trusted set.
    """
    out: list[str] = []
    seen: set[str] = set()
    for raw in paths:
        text = str(raw)
        if not text:
            continue
        path = Path(text)
        if not path.is_absolute():
            continue
        key = os.path.normcase(str(path))
        if key not in seen:
            seen.add(key)
            out.append(str(path))
    return out


def _derive_trusted_pythonpath() -> list[str]:
    """Return the directory containing the imported apex package, if known."""
    for entry in sys.path:
        if not entry:
            continue
        candidate = Path(entry)
        if (candidate / "apex" / "__init__.py").is_file():
            return _normalize_trusted_paths([str(candidate)])
    return []


def _child_environment(
    trusted_pythonpath: Sequence[str] | None = None,
) -> dict[str, str]:
    """Build the explicit child environment allowlist.

    Inherited PYTHONPATH is never copied. The default trusted list is the
    directory containing the imported apex package (or an entry on sys.path
    that contains one). Pass ``trusted_pythonpath`` for external/extension
    child commands that need additional trusted directories. Empty, relative,
    and duplicate entries are dropped; the key is omitted when no trusted path
    remains, rather than set to an empty string (which would mean cwd).
    """
    source = os.environ
    env = {key: source[key] for key in _ALLOWED_CHILD_ENV if key in source}
    env.pop("PYTHONPATH", None)
    if trusted_pythonpath is None:
        trusted_pythonpath = _derive_trusted_pythonpath()
    entries = _normalize_trusted_paths(trusted_pythonpath)
    if entries:
        env["PYTHONPATH"] = os.pathsep.join(entries)
    executable_dir = os.path.dirname(sys.executable)
    system_root = source.get("SYSTEMROOT") or source.get("SystemRoot") or r"C:\Windows"
    if os.name == "nt":
        path_parts = [executable_dir, os.path.join(system_root, "System32"), system_root]
    else:
        path_parts = [executable_dir, "/usr/bin", "/bin"]
    env["PATH"] = os.pathsep.join(path_parts)
    return env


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
        max_response_bytes: int = 64 * 1024 * 1024,
        max_request_bytes: int = 64 * 1024,
        trusted_pythonpath: Sequence[str] | None = None,
    ) -> None:
        if request_timeout <= 0:
            raise ValueError("request_timeout must be > 0")
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be > 0")
        if max_request_bytes < 1:
            raise ValueError("max_request_bytes must be > 0")
        self._command = list(command)
        self._request_timeout = float(request_timeout)
        self._max_response_bytes = int(max_response_bytes)
        self._max_request_bytes = int(max_request_bytes)
        self._trusted_pythonpath = trusted_pythonpath
        self._pending: dict[str | int, Future[Any]] = {}
        self._pending_lock = threading.Lock()
        self._request_lock = threading.Lock()
        self._id_lock = threading.Lock()
        self._next_id = 0
        self._closed = threading.Event()
        self._broken = threading.Event()
        self._job_handle = None
        self._process_group_id: int | None = None
        popen_kwargs: dict[str, object] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.DEVNULL,
            "bufsize": 0,
            "env": _child_environment(trusted_pythonpath=self._trusted_pythonpath),
        }
        if os.name == "nt":
            self._job_handle = _kernel32.CreateJobObjectW(None, None)
            if not self._job_handle:
                raise OSError("CreateJobObjectW failed")
            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not _kernel32.SetInformationJobObject(
                self._job_handle,
                _JobObjectExtendedLimitInformation,
                ctypes.byref(info),
                ctypes.sizeof(info),
            ):
                error = ctypes.get_last_error()
                _kernel32.CloseHandle(self._job_handle)
                self._job_handle = None
                raise OSError(f"SetInformationJobObject failed: {error}")
            popen_kwargs["creationflags"] = 0
        else:
            # New session/process group: the child and its descendants share a
            # group that can be terminated as a tree on POSIX.
            popen_kwargs["start_new_session"] = True
        self._proc = subprocess.Popen(self._command, **popen_kwargs)
        if os.name == "nt":
            process_handle = _kernel32.OpenProcess(
                _PROCESS_ALL_ACCESS, False, self._proc.pid
            )
            if not process_handle:
                self._kill_direct_child()
                _kernel32.CloseHandle(self._job_handle)
                self._job_handle = None
                raise OSError("OpenProcess failed for gateway child")
            try:
                if not _kernel32.AssignProcessToJobObject(
                    self._job_handle, process_handle
                ):
                    error = ctypes.get_last_error()
                    self._kill_direct_child()
                    _kernel32.CloseHandle(self._job_handle)
                    self._job_handle = None
                    raise OSError(f"AssignProcessToJobObject failed: {error}")
            finally:
                _kernel32.CloseHandle(process_handle)
        else:
            self._process_group_id = self._proc.pid
        if self._proc.stdin is None or self._proc.stdout is None:
            self.close()
            raise GatewayConnectionError("gateway pipes are unavailable")
        self._reader = threading.Thread(
            target=self._read_loop,
            name="apex-gateway-reader",
            daemon=True,
        )
        self._reader.start()

    def _kill_direct_child(self) -> None:
        process = self._proc
        if process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def _terminate_tree(self) -> None:
        if os.name == "nt" and self._job_handle:
            _kernel32.TerminateJobObject(self._job_handle, 1)
        elif self._process_group_id is not None:
            try:
                os.killpg(self._process_group_id, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        try:
            self._proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            if os.name == "nt" and self._job_handle:
                _kernel32.TerminateJobObject(self._job_handle, 1)
            elif self._process_group_id is not None:
                try:
                    os.killpg(self._process_group_id, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            self._proc.wait()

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
        self._terminate_tree()
        process = self._proc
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
        if os.name == "nt" and self._job_handle:
            _kernel32.CloseHandle(self._job_handle)
            self._job_handle = None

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
            if len(data) > self._max_request_bytes:
                raise GatewayProtocolError("request exceeds maximum size")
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