"""Adversarial lifecycle, process-tree, environment, and size-limit tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from apex.data import PublicMarketDataClient
from apex.data.circuit_breaker import CircuitOpenError, SpawnRateLimitedError
from apex.data.gateway_client import GatewayConnection, GatewayProtocolError
from apex.safety import SafetyViolation

ROOT = Path(__file__).resolve().parents[1]
CHILD = Path(__file__).parent / "gateway_fake_child.py"
TREE_CHILD = Path(__file__).parent / "gateway_tree_child.py"
ABRUPT_PARENT = Path(__file__).parent / "abrupt_parent.py"
START = 1_704_067_200_000
BAR = [START, 100.0, 101.0, 99.0, 100.5, 10.0]
HELLO = {
    "id": "binanceus",
    "market_type": "spot",
    "public_only": True,
}


def _write_scenario(tmp_path: Path, scenario: dict) -> Path:
    path = tmp_path / "scenario.json"
    path.write_text(json.dumps(scenario), encoding="utf-8")
    return path


def _pid(path: Path) -> int:
    return int(path.read_text(encoding="utf-8").strip())


def _pids(path: Path) -> list[int]:
    if not path.exists():
        return []
    return [int(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        ]
        kernel32.GetExitCodeProcess.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            # STILL_ACTIVE (259) means the process has not exited; any other
            # value is the real exit code.
            return code.value == 259
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_until(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def _make_client(tmp_path: Path, scenario: dict, **kwargs):
    scenario_path = _write_scenario(tmp_path, scenario)
    return PublicMarketDataClient(
        gateway_command=[sys.executable, str(CHILD), str(scenario_path)],
        **kwargs,
    )


def test_concurrent_calls_use_one_child_and_close_has_no_orphan(tmp_path) -> None:
    pid_path = tmp_path / "child.pid"
    client = _make_client(
        tmp_path,
        {"ohlcv": {"rows": [BAR]}, "delay_ms": 150, "pid_path": str(pid_path)},
        max_attempts=2,
        base_delay=0.001,
        request_timeout=10.0,
    )
    results: list[int] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def work(index: int) -> None:
        try:
            frame = client.fetch_ohlcv("BTC/USD", "1h", limit=1)
            with lock:
                results.append(len(frame))
        except BaseException as exc:  # noqa: BLE001 - test assertion below
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)

    assert not any(thread.is_alive() for thread in threads)
    assert errors == []
    assert sorted(results) == [1] * 8
    assert len(_pids(pid_path)) == 1
    proc = client._connection._proc
    client.close()
    assert proc.poll() is not None


def test_close_during_inflight_call_does_not_leak_or_respawn(tmp_path) -> None:
    pid_path = tmp_path / "child.pid"
    client = _make_client(
        tmp_path,
        {"ohlcv": {"rows": [BAR]}, "delay_ms": 1000, "pid_path": str(pid_path)},
        max_attempts=3,
        base_delay=0.001,
        request_timeout=10.0,
    )
    errors: list[BaseException] = []

    def work() -> None:
        try:
            client.fetch_ohlcv("BTC/USD", "1h", limit=1)
        except BaseException as exc:  # noqa: BLE001 - expected fail-closed
            errors.append(exc)

    thread = threading.Thread(target=work)
    thread.start()
    assert _wait_until(lambda: _pids(pid_path), timeout=5)
    time.sleep(0.2)
    proc = client._connection._proc
    client.close()
    thread.join(timeout=10)

    assert not thread.is_alive()
    assert errors, "in-flight call must fail closed when the client is closed"
    assert len(_pids(pid_path)) == 1
    assert proc.poll() is not None
    with pytest.raises(SafetyViolation):
        client.fetch_ohlcv("BTC/USD", "1h", limit=1)
    assert len(_pids(pid_path)) == 1


def test_respawn_after_child_exit_uses_new_child_and_closes_old(tmp_path) -> None:
    pid_path = tmp_path / "child.pid"
    client = _make_client(
        tmp_path,
        {"ohlcv": {"rows": [BAR]}, "pid_path": str(pid_path)},
        max_attempts=3,
        base_delay=0.001,
        request_timeout=15.0,
    )
    first = client.fetch_ohlcv("BTC/USD", "1h", limit=1)
    assert len(first) == 1
    old_proc = client._connection._proc
    old_pid = old_proc.pid
    # Kill the current child out-of-band: the client must detect the broken
    # connection, respawn, and keep serving without leaking the old process.
    os.kill(old_pid, 15)  # SIGTERM on POSIX; TerminateProcess on Windows
    second = client.fetch_ohlcv("BTC/USD", "1h", limit=1)
    assert len(second) == 1
    new_connection = client._connection
    assert new_connection is not None
    new_pid = new_connection._proc.pid
    assert new_pid != old_pid
    assert _wait_until(lambda: len(_pids(pid_path)) >= 2, timeout=5)
    pids = _pids(pid_path)
    assert old_pid in pids and new_pid in pids
    assert old_proc.poll() is not None
    assert new_connection._proc.poll() is None
    client.close()
    assert new_connection._proc.poll() is not None


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object kill-on-job-close")
def test_abrupt_parent_death_terminates_gateway_child(tmp_path) -> None:
    pid_path = tmp_path / "child.pid"
    scenario_path = _write_scenario(
        tmp_path,
        {"ohlcv": {"rows": [BAR]}, "pid_path": str(pid_path)},
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    helper = subprocess.Popen(
        [sys.executable, str(ABRUPT_PARENT), str(scenario_path), str(CHILD)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    assert _wait_until(lambda: pid_path.exists(), timeout=20)
    child_pid = _pid(pid_path)
    assert helper.wait(timeout=30) == 0
    assert _wait_until(lambda: not _pid_alive(child_pid), timeout=10)


def test_gateway_connection_terminates_child_process_tree(tmp_path) -> None:
    pid_path = tmp_path / "gateway.pid"
    grandchild_path = tmp_path / "grandchild.pid"
    scenario_path = _write_scenario(
        tmp_path,
        {
            "ohlcv": {"rows": [BAR]},
            "pid_path": str(pid_path),
            "grandchild_path": str(grandchild_path),
        },
    )
    connection = GatewayConnection(
        [sys.executable, str(TREE_CHILD), str(scenario_path)],
        request_timeout=5.0,
        max_response_bytes=1024 * 1024,
    )
    try:
        assert connection.request("hello") == HELLO
        assert _wait_until(lambda: grandchild_path.exists(), timeout=5)
        grandchild_pid = _pid(grandchild_path)
        assert _pid_alive(grandchild_pid)
    finally:
        connection.close()
    # The Popen handle is authoritative for the direct child; the PID lookup
    # can be ambiguous after exit on Windows (PID reuse), so the grandchild
    # is checked separately by its own PID.
    assert connection._proc.poll() is not None
    assert _wait_until(lambda: not _pid_alive(grandchild_pid), timeout=5)


def test_child_environment_is_allowlisted(tmp_path, monkeypatch) -> None:
    env_path = tmp_path / "child-env.json"
    monkeypatch.setenv("APEX_CHILD_SECRET", "do-not-inherit")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "do-not-inherit")
    # 30s bound: a 15s cold-start flake was observed, but the security
    # assertions and max_attempts remain unchanged.
    client = _make_client(
        tmp_path,
        {"ohlcv": {"rows": [BAR]}, "env_path": str(env_path)},
        max_attempts=1,
        request_timeout=30.0,
    )
    try:
        assert len(client.fetch_ohlcv("BTC/USD", "1h", limit=1)) == 1
    finally:
        client.close()

    child_env = json.loads(env_path.read_text(encoding="utf-8"))
    assert "APEX_CHILD_SECRET" not in child_env
    assert "AWS_ACCESS_KEY_ID" not in child_env
    # SYSTEMROOT/SystemRoot is Windows-specific; the POSIX allowlist is
    # platform-specific. The security assertions are platform-neutral: no
    # inherited secrets and rebuilt PATH/PYTHONPATH.
    if os.name == "nt":
        assert "SYSTEMROOT" in child_env or "SystemRoot" in child_env
    assert "PATH" in child_env
    assert "PYTHONPATH" in child_env


def test_child_does_not_inherit_untrusted_pythonpath(tmp_path, monkeypatch) -> None:
    evil = tmp_path / "evil"
    evil.mkdir()
    marker = tmp_path / "untrusted-executed.txt"
    (evil / "sitecustomize.py").write_text(
        f"open({str(marker)!r}, 'w', encoding='utf-8').write('executed')\n",
        encoding="utf-8",
    )
    env_path = tmp_path / "child-env.json"
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(evil), str(ROOT / "src")]))
    client = _make_client(
        tmp_path,
        {"ohlcv": {"rows": [BAR]}, "env_path": str(env_path)},
        max_attempts=1,
        request_timeout=15.0,
    )
    try:
        assert len(client.fetch_ohlcv("BTC/USD", "1h", limit=1)) == 1
    finally:
        client.close()
    assert not marker.exists(), "untrusted PYTHONPATH entry executed in the gateway child"
    child_pythonpath = json.loads(env_path.read_text(encoding="utf-8")).get("PYTHONPATH") or ""
    assert str(evil) not in child_pythonpath
    assert str(ROOT / "src") in child_pythonpath


def test_child_environment_trusted_pythonpath(tmp_path, monkeypatch) -> None:
    from apex.data.gateway_client import _child_environment

    evil = tmp_path / "evil"
    evil.mkdir()
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(evil), str(ROOT / "src")]))
    env = _child_environment([str(ROOT / "src"), str(plugin)])
    child_pythonpath = env.get("PYTHONPATH", "")
    assert str(evil) not in child_pythonpath
    assert str(ROOT / "src") in child_pythonpath
    assert str(plugin) in child_pythonpath


def test_connection_rejects_oversized_request_before_write(tmp_path) -> None:
    calls_path = tmp_path / "calls.log"
    scenario_path = _write_scenario(
        tmp_path,
        {"ohlcv": {"rows": [BAR]}, "calls_path": str(calls_path)},
    )
    connection = GatewayConnection(
        [sys.executable, str(CHILD), str(scenario_path)],
        request_timeout=5.0,
        max_response_bytes=1024 * 1024,
        max_request_bytes=1024,
    )
    try:
        with pytest.raises(GatewayProtocolError):
            connection.request(
                "fetch_ohlcv",
                {"symbol": "BTC/USD", "padding": "x" * 2000},
            )
        assert not calls_path.exists() or calls_path.read_text(encoding="utf-8") == ""
        assert connection.request("hello") == HELLO
    finally:
        connection.close()


def test_repeated_child_crashes_open_circuit_and_stop_respawning(tmp_path) -> None:
    pid_path = tmp_path / "child.pid"
    client = _make_client(
        tmp_path,
        {"ohlcv": {"rows": [BAR]}, "pid_path": str(pid_path)},
        max_attempts=2,
        base_delay=0.001,
        request_timeout=15.0,
        circuit_failure_threshold=2,
        circuit_cooldown=0.2,
        circuit_max_cooldown=1.0,
        spawn_rate_limit=100,
        spawn_rate_window=60.0,
    )
    try:
        assert len(client.fetch_ohlcv("BTC/USD", "1h", limit=1)) == 1
        errors: list[BaseException] = []
        for _ in range(6):
            proc = client._connection._proc
            os.kill(proc.pid, 15)
            assert _wait_until(lambda: proc.poll() is not None, timeout=5)
            try:
                client.fetch_ohlcv("BTC/USD", "1h", limit=1)
            except BaseException as exc:
                errors.append(exc)
                if isinstance(exc, CircuitOpenError):
                    break
        assert errors, "expected the circuit to open after repeated child crashes"
        assert isinstance(errors[-1], CircuitOpenError)
        # Bounded: the initial child plus one respawn before the circuit opens.
        assert len(_pids(pid_path)) <= 3
    finally:
        client.close()


def test_default_gateway_command_uses_dash_p() -> None:
    from apex.data.adapter import _default_gateway_command

    command = _default_gateway_command(True)
    assert command[:3] == [sys.executable, "-P", "-m"]


def test_dash_p_prevents_hostile_cwd_shadowing(tmp_path) -> None:
    hostile = tmp_path / "hostile"
    hostile.mkdir()
    module_name = "hostile_shadow_module"
    marker = tmp_path / "hostile-shadow-executed.txt"
    (hostile / f"{module_name}.py").write_text(
        f"open({str(marker)!r}, 'w', encoding='utf-8').write('executed')\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = ""

    def run(extra_args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, *extra_args, "-c", f"import {module_name}"],
            cwd=hostile,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )

    # Negative control: without -P, cwd is on sys.path and the hostile module
    # is imported, proving this test can detect working-directory shadowing.
    control = run([])
    assert control.returncode == 0, control.stderr
    assert marker.exists(), "negative control did not execute the hostile module"
    marker.unlink()

    # Under -P, the cwd/script directory is not on sys.path; the hostile
    # module must not be imported and the process must fail closed.
    result = run(["-P"])
    assert result.returncode != 0, result.stdout
    assert not marker.exists(), "hostile cwd module was imported despite -P"


def test_spawn_rate_limit_bounds_respawn_storm(tmp_path) -> None:
    pid_path = tmp_path / "child.pid"
    client = _make_client(
        tmp_path,
        {"ohlcv": {"rows": [BAR]}, "pid_path": str(pid_path)},
        max_attempts=1,
        base_delay=0.001,
        request_timeout=15.0,
        circuit_failure_threshold=1000,
        circuit_cooldown=0.2,
        circuit_max_cooldown=1.0,
        spawn_rate_limit=3,
        spawn_rate_window=60.0,
    )
    try:
        assert len(client.fetch_ohlcv("BTC/USD", "1h", limit=1)) == 1
        successes = 1
        error: BaseException | None = None
        for _ in range(6):
            proc = client._connection._proc
            os.kill(proc.pid, 15)
            assert _wait_until(lambda: proc.poll() is not None, timeout=5)
            try:
                assert len(client.fetch_ohlcv("BTC/USD", "1h", limit=1)) == 1
                successes += 1
            except BaseException as exc:
                error = exc
                break
        assert isinstance(error, SpawnRateLimitedError)
        assert successes == 3
        # Three children (initial plus two respawns) may exist; the fourth
        # spawn is rejected before it is created.
        assert len(_pids(pid_path)) == 3
    finally:
        client.close()