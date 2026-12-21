"""Regression tests for the local read-only API and embedded dashboard."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from apex.api import APIServer
from apex.backtest.panel import build_panel, synthetic_bars
from apex.registry import ExperimentRegistry


@pytest.fixture
def api(monkeypatch, tmp_path):
    # The global unit-test fixture blocks sockets, including loopback. These
    # tests exercise only the server's own 127.0.0.1 listener; undo the guard
    # for the duration of this test so the local HTTP path is actually covered.
    monkeypatch.undo()
    db = tmp_path / "registry.sqlite3"
    server = APIServer(str(db), host="127.0.0.1", port=0).start()
    base = f"http://127.0.0.1:{server._server.server_address[1]}"
    try:
        yield base, str(db)
    finally:
        server.stop()


def _get(base: str, path: str) -> tuple[int, Any]:
    status = 200
    try:
        with urllib.request.urlopen(base + path, timeout=5) as response:
            status = response.status
            raw = response.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        raw = exc.read()
    try:
        return status, json.loads(raw)
    except json.JSONDecodeError:
        return status, raw.decode("utf-8")


def _post(base: str, body: object) -> tuple[int, Any]:
    data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        base + "/api/backtest",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def _snapshot(root: Path) -> dict[str, str]:
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.iterdir()
        if path.is_file()
    }


def test_health_is_paper_only(api) -> None:
    base, db = api
    status, payload = _get(base, "/api/health")
    assert status == 200
    assert payload["mode"] == "paper"
    assert payload["live_enabled"] is False
    assert payload["registry_path"] == db
    assert payload["registry_exists"] is False


def test_dashboard_is_served_from_root(api) -> None:
    base, _ = api
    status, body = _get(base, "/")
    assert status == 200
    assert "APEX local research" in body
    assert "Synthetic backtest" in body


def test_missing_registry_lists_404_and_creates_nothing(api) -> None:
    base, db = api
    root = Path(db).parent
    before = _snapshot(root)

    status, payload = _get(base, "/api/runs?limit=20")

    assert status == 404
    assert "registry not found" in payload["error"].lower()
    assert _snapshot(root) == before
    assert not Path(db).exists()
    assert not Path(str(db) + "-wal").exists()
    assert not Path(str(db) + "-shm").exists()


def test_existing_empty_registry_lists_no_runs(api) -> None:
    base, db = api
    with ExperimentRegistry(db) as registry:
        registry.ensure_experiment("existing-empty")

    root = Path(db).parent
    before = _snapshot(root)

    status, payload = _get(base, "/api/runs?limit=20")

    assert status == 200
    assert payload == {"runs": [], "count": 0}
    assert _snapshot(root) == before


def test_existing_run_is_read_without_creating_files(api) -> None:
    base, db = api
    bars = synthetic_bars(bars=120, symbol="BTC/USD", timeframe="1h", seed=7)
    panel = build_panel(bars)
    with ExperimentRegistry(db) as registry:
        experiment_id = registry.ensure_experiment("read-only")
        run_id = registry.record_run(
            experiment_id,
            config={"lookback": 20},
            metrics={"sharpe": 1.25},
            dataset=panel,
            seed=7,
        )

    root = Path(db).parent
    before = _snapshot(root)

    status, payload = _get(base, "/api/runs?limit=20")
    assert status == 200
    assert payload["count"] == 1
    assert payload["runs"][0]["run_id"] == run_id

    status, detail = _get(base, f"/api/runs/{run_id}")
    assert status == 200
    assert detail["run_id"] == run_id
    assert _snapshot(root) == before


def test_incomplete_wal_pair_is_rejected_without_creation(api) -> None:
    base, db = api
    with ExperimentRegistry(db) as registry:
        registry.ensure_experiment("incomplete-wal")

    Path(str(db) + "-wal").write_bytes(b"")
    Path(str(db) + "-shm").unlink(missing_ok=True)
    root = Path(db).parent
    before = _snapshot(root)

    status, payload = _get(base, "/api/runs?limit=20")

    assert status == 409
    assert "incomplete WAL/SHM" in payload["error"]
    assert _snapshot(root) == before
    assert not Path(str(db) + "-shm").exists()


def test_readonly_registry_file_is_not_modified(api) -> None:
    base, db = api
    with ExperimentRegistry(db) as registry:
        registry.ensure_experiment("readonly-file")

    os.chmod(db, stat.S_IREAD)
    root = Path(db).parent
    before = _snapshot(root)
    try:
        status, payload = _get(base, "/api/runs?limit=20")
        assert status == 200
        assert payload == {"runs": [], "count": 0}
        assert _snapshot(root) == before
    finally:
        os.chmod(db, stat.S_IWRITE)


@pytest.mark.skipif(
    os.name == "nt",
    reason="Windows directory permissions do not reliably enforce this test",
)
def test_readonly_directory_does_not_create_files(api) -> None:
    base, db = api
    with ExperimentRegistry(db) as registry:
        registry.ensure_experiment("readonly-dir")

    root = Path(db).parent
    before = _snapshot(root)
    os.chmod(root, 0o555)
    try:
        status, payload = _get(base, "/api/runs?limit=20")
        assert status == 200
        assert payload == {"runs": [], "count": 0}
        assert _snapshot(root) == before
    finally:
        os.chmod(root, 0o755)


def test_complete_wal_pair_is_read_without_new_files(api) -> None:
    base, db = api
    bars = synthetic_bars(bars=120, symbol="BTC/USD", timeframe="1h", seed=7)
    panel = build_panel(bars)
    registry = ExperimentRegistry(db)
    try:
        experiment_id = registry.ensure_experiment("wal-pair")
        run_id = registry.record_run(
            experiment_id,
            config={"lookback": 20},
            metrics={"sharpe": 1.5},
            dataset=panel,
            seed=7,
        )
        root = Path(db).parent
        before_names = {path.name for path in root.iterdir()}
        before_db_hash = hashlib.sha256(Path(db).read_bytes()).hexdigest()
        assert Path(str(db) + "-wal").is_file()
        assert Path(str(db) + "-shm").is_file()

        status, payload = _get(base, "/api/runs?limit=20")

        assert status == 200
        assert payload["count"] == 1
        assert payload["runs"][0]["run_id"] == run_id
        assert {path.name for path in root.iterdir()} == before_names
        assert hashlib.sha256(Path(db).read_bytes()).hexdigest() == before_db_hash
    finally:
        registry.close()


def test_health_missing_registry_creates_nothing(api) -> None:
    base, db = api
    root = Path(db).parent
    before = _snapshot(root)

    status, payload = _get(base, "/api/health")

    assert status == 200
    assert payload["registry_exists"] is False
    assert _snapshot(root) == before
    assert not Path(db).exists()


def test_invalid_limit_is_rejected(api) -> None:
    base, _ = api
    status, payload = _get(base, "/api/runs?limit=abc")
    assert status == 400
    assert "limit must be an integer" in payload["error"]


def test_backtest_is_synthetic_and_writes_no_registry_rows(api) -> None:
    base, db = api
    status, payload = _post(
        base,
        {
            "strategy": "momentum",
            "lookback": 20,
            "bars": 300,
            "timeframe": "1h",
            "symbol": "BTC/USD",
            "initial_equity": 10000,
        },
    )
    assert status == 200
    assert payload["ok"] is True
    assert payload["synthetic"] is True
    assert payload["run_id"]
    assert payload["strategy_name"] == "momentum"
    assert payload["final_equity"] > 0
    assert len(payload["equity"]["timestamps"]) == len(payload["equity"]["values"])

    with ExperimentRegistry(db) as registry:
        assert registry.list_runs() == []


def test_backtest_accepts_equal_weight(api) -> None:
    base, _ = api
    status, payload = _post(base, {"strategy": "equal_weight", "bars": 200})
    assert status == 200
    assert payload["synthetic"] is True
    assert payload["strategy_name"] == "equal_weight"
    assert payload["final_equity"] > 0


@pytest.mark.parametrize(
    "payload",
    [
        {"strategy": "unknown", "bars": 200},
        {"strategy": "momentum", "bars": 10},
        {"strategy": "momentum", "bars": 200, "lookback": 0},
        {"strategy": "momentum", "bars": 200, "initial_equity": -1},
        {"strategy": "momentum", "bars": 200, "timeframe": "2h"},
        [],
    ],
)
def test_backtest_rejects_invalid_payloads(api, payload) -> None:
    base, _ = api
    status, response = _post(base, payload)
    assert status == 400
    assert "error" in response


def test_backtest_rejects_malformed_json(api) -> None:
    base, _ = api
    status, response = _post(base, b"{not-json")
    assert status == 400
    assert "invalid JSON body" in response["error"]


def test_unknown_run_is_404_without_creating_registry(api) -> None:
    base, db = api
    before = _snapshot(Path(db).parent)

    status, payload = _get(base, "/api/runs/does-not-exist")

    assert status == 404
    assert "registry not found" in payload["error"].lower()
    assert _snapshot(Path(db).parent) == before
    assert not Path(db).exists()


def test_get_backtest_is_405(api) -> None:
    base, _ = api
    status, _ = _get(base, "/api/backtest")
    assert status == 405


def test_api_bind_guard_refuses_non_loopback(monkeypatch, tmp_path) -> None:
    """A11: run_api refuses non-loopback binds before constructing a server."""
    import apex.api as api

    class Boom:
        def __init__(self, *args, **kwargs):
            raise AssertionError("API server constructed despite bind guard")

    monkeypatch.setattr(api, "APIServer", Boom)
    with pytest.raises(ValueError, match="non-loopback"):
        api.run_api("0.0.0.0", port=0, registry_path=str(tmp_path / "r.sqlite3"))


def test_api_bind_opt_in_and_loopback_detection() -> None:
    """A11: loopback is allowed by default; opt-in permits non-loopback."""
    from apex.api import _ensure_allowed_bind, _is_loopback

    assert _is_loopback("127.0.0.1")
    assert _is_loopback("localhost")
    assert _is_loopback("::1")
    assert not _is_loopback("0.0.0.0")
    assert not _is_loopback("192.168.1.10")
    _ensure_allowed_bind("127.0.0.1", False)  # must not raise
    _ensure_allowed_bind("0.0.0.0", True)     # explicit opt-in
