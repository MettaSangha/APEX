"""APEX-007 regression tests: A9 read-only GETs and A11 API containment."""

from __future__ import annotations

import hashlib
import http.client
import json
from argparse import Namespace
from pathlib import Path
from typing import Any

import pytest

from apex.api import APIServer, run_api
from apex.cli import build_parser, cmd_api, cmd_research, main
from apex.registry import ExperimentRegistry, RegistryError


@pytest.fixture
def serve(monkeypatch):
    # Undo the global socket guard for loopback-only servers (see test_api).
    monkeypatch.undo()
    servers: list[APIServer] = []

    def _serve(db: str, **kwargs: Any) -> tuple[APIServer, int]:
        server = APIServer(db, host="127.0.0.1", port=0, **kwargs).start()
        servers.append(server)
        return server, int(server._server.server_address[1])

    yield _serve
    for server in servers:
        server.stop()


def _request(
    port: int,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | list[tuple[str, str]] | None = None,
    host_header: str | None = None,
) -> tuple[int, dict[str, str], Any]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", host_header if host_header is not None else f"127.0.0.1:{port}")
        # A list of pairs allows duplicate headers (dict cannot).
        items = headers.items() if isinstance(headers, dict) else (headers or [])
        for name, value in items:
            conn.putheader(name, value)
        if body is not None:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        response = conn.getresponse()
        raw = response.read()
        response_headers = {k.lower(): v for k, v in response.getheaders()}
    finally:
        conn.close()
    try:
        return response.status, response_headers, json.loads(raw)
    except json.JSONDecodeError:
        return response.status, response_headers, raw.decode("utf-8")


def _post_backtest(
    port: int,
    headers: dict[str, str] | list[tuple[str, str]] | None = None,
    **kwargs: Any,
):
    body = json.dumps({"strategy": "equal_weight", "bars": 200}).encode("utf-8")
    items = list(headers.items()) if isinstance(headers, dict) else list(headers or [])
    if not any(name.lower() == "content-type" for name, _ in items):
        items.insert(0, ("Content-Type", "application/json"))
    return _request(port, "POST", "/api/backtest", body=body, headers=items, **kwargs)


# -- A9: GETs are genuinely read-only ------------------------------------


def test_missing_registry_gets_create_nothing(serve, tmp_path) -> None:
    db = tmp_path / "nested" / "reg" / "registry.sqlite3"
    _, port = serve(str(db))

    status, _, health = _request(port, "GET", "/api/health")
    assert status == 200
    assert health["registry_exists"] is False
    assert health["live_enabled"] is False

    status, _, payload = _request(port, "GET", "/api/runs?limit=20")
    assert status == 200
    assert payload == {"runs": [], "count": 0}

    status, _, _ = _request(port, "GET", "/api/runs/does-not-exist")
    assert status == 404

    status, _, _ = _request(port, "GET", "/")
    assert status == 200

    # No directory, database, WAL, journal, or schema was created.
    assert not (tmp_path / "nested").exists()
    assert list(tmp_path.iterdir()) == []


def test_existing_registry_gets_leave_bytes_and_sidecars_unchanged(serve, tmp_path) -> None:
    db = tmp_path / "registry.sqlite3"
    with ExperimentRegistry(str(db)) as registry:
        experiment = registry.create_experiment("<script>alert(1)</script>")
        run_id = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 1.0, "final_equity": 101.0},
            dataset={"source": "test", "fingerprint": "abc"},
            status="COMPLETED",
        )

    def snapshot() -> tuple[bytes, int, list[str]]:
        return (
            db.read_bytes(),
            db.stat().st_mtime_ns,
            sorted(p.name for p in tmp_path.iterdir()),
        )

    before = snapshot()
    assert hashlib.sha256(before[0]).hexdigest()
    _, port = serve(str(db))

    status, _, payload = _request(port, "GET", "/api/runs")
    assert status == 200
    assert payload["count"] == 1
    assert payload["runs"][0]["run_id"] == run_id

    status, _, payload = _request(port, "GET", f"/api/runs/{run_id}")
    assert status == 200
    assert payload["run_id"] == run_id

    status, _, _ = _request(port, "GET", "/api/health")
    assert status == 200

    # Bytes, mtime, and the directory listing (no -wal/-shm/-journal
    # sidecars) are exactly as before the GETs.
    assert snapshot() == before


def test_read_only_registry_refuses_missing_and_writes(tmp_path) -> None:
    missing = tmp_path / "missing.sqlite3"
    with pytest.raises(RegistryError):
        ExperimentRegistry(str(missing), read_only=True)
    assert not missing.exists()

    db = tmp_path / "registry.sqlite3"
    with ExperimentRegistry(str(db)):
        pass
    with ExperimentRegistry(str(db), read_only=True) as registry:
        assert registry.list_runs() == []
        # N4: read-only writes raise RegistryError, not a raw
        # sqlite3.OperationalError, and mutate nothing.
        with pytest.raises(RegistryError, match="read-only"):
            registry.create_experiment("nope")
        with pytest.raises(RegistryError, match="read-only"):
            registry.ensure_experiment("nope-2")
    with ExperimentRegistry(str(db), read_only=True) as registry:
        assert registry.list_runs() == []
        with pytest.raises(RegistryError):
            registry.get_experiment("nope")


def test_corrupt_registry_is_500_not_silently_empty(serve, tmp_path) -> None:
    db = tmp_path / "registry.sqlite3"
    db.write_bytes(b"this is not a sqlite database")
    _, port = serve(str(db))
    status, _, payload = _request(port, "GET", "/api/runs")
    assert status == 500
    assert "registry error" in payload["error"]
    assert db.read_bytes() == b"this is not a sqlite database"
    # registry_exists is existence only, not readability (documented
    # semantics): health stays 200/true, runs surface the 500 above.
    status, _, health = _request(port, "GET", "/api/health")
    assert status == 200
    assert health["registry_exists"] is True


# -- A11: bind containment ------------------------------------------------


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.10", "example.com", "evil.local"])
def test_non_loopback_bind_refused_without_opt_in(tmp_path, host) -> None:
    with pytest.raises(ValueError, match="allow-remote"):
        APIServer(str(tmp_path / "r.sqlite3"), host=host, port=0)


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.2", "localhost", "::1", "[::1]"])
def test_loopback_binds_accepted(tmp_path, host) -> None:
    server = APIServer(str(tmp_path / "r.sqlite3"), host=host, port=0)
    assert server.port == 0


def test_allow_remote_opt_in_binds(serve, tmp_path) -> None:
    del serve  # fixture undoes the socket guard; server built directly
    server = APIServer(
        str(tmp_path / "r.sqlite3"), host="0.0.0.0", port=0, allow_remote=True
    ).start()
    try:
        port = int(server._server.server_address[1])
        status, _, payload = _request(port, "GET", "/api/health")
        assert status == 200
        assert payload["live_enabled"] is False
    finally:
        server.stop()


@pytest.mark.parametrize(
    "host,port",
    [
        ("", 8000),
        ("  ", 8000),
        ("http://127.0.0.1", 8000),
        ("127.0.0.1/path", 8000),
        ("127.0.0.1:8000", 8000),
        ("bad host", 8000),
        (None, 8000),
        ("127.0.0.1", -1),
        ("127.0.0.1", 65536),
        ("127.0.0.1", "abc"),
        ("127.0.0.1", 8000.5),
        ("127.0.0.1", True),
        ("127.0.0.1", None),
    ],
)
def test_malformed_host_port_fail_closed(tmp_path, host, port) -> None:
    with pytest.raises(ValueError):
        APIServer(str(tmp_path / "r.sqlite3"), host=host, port=port)


def test_run_api_refuses_remote_without_opt_in(tmp_path) -> None:
    with pytest.raises(ValueError, match="allow-remote"):
        run_api(host="0.0.0.0", port=0, registry_path=str(tmp_path / "r.sqlite3"))


def test_cli_remote_bind_refused_and_flag_parsed(capsys) -> None:
    assert main(["api", "--host", "0.0.0.0", "--port", "0"]) == 2
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["ok"] is False
    assert "allow-remote" in payload["error"]

    args = build_parser().parse_args(["api", "--host", "0.0.0.0", "--allow-remote"])
    assert args.allow_remote is True
    args = build_parser().parse_args(["api"])
    assert args.allow_remote is False
    assert args.host == "127.0.0.1"


# -- A11: Host / Origin / Content-Type guards -----------------------------


def test_foreign_host_header_rejected(serve, tmp_path) -> None:
    _, port = serve(str(tmp_path / "r.sqlite3"))
    for host_header in ("evil.example", f"evil.example:{port}", "127.0.0.1:9999", ""):
        status, _, _ = _request(port, "GET", "/api/health", host_header=host_header)
        assert status in (400, 403), host_header
    # Loopback names for the bound server are accepted.
    for host_header in (f"127.0.0.1:{port}", f"localhost:{port}", "127.0.0.1"):
        status, _, _ = _request(port, "GET", "/api/health", host_header=host_header)
        assert status == 200, host_header


def test_foreign_origin_post_rejected(serve, tmp_path) -> None:
    _, port = serve(str(tmp_path / "r.sqlite3"))
    for origin in (
        "https://evil.example",
        "http://evil.example",
        f"http://evil.example:{port}",
        "http://127.0.0.1:9999",
        "null",
        "not a url",
    ):
        status, _, payload = _post_backtest(port, {"Origin": origin})
        assert status == 403, origin
        assert "error" in payload


def test_same_origin_and_absent_origin_post_still_work(serve, tmp_path) -> None:
    _, port = serve(str(tmp_path / "r.sqlite3"))
    # Dashboard shape: same-origin Origin + JSON content type.
    status, _, payload = _post_backtest(
        port, {"Origin": f"http://127.0.0.1:{port}", "Sec-Fetch-Site": "same-origin"}
    )
    assert status == 200
    assert payload["ok"] is True
    assert payload["synthetic"] is True

    status, _, payload = _post_backtest(port, {"Origin": f"http://localhost:{port}"})
    assert status == 200

    # Non-browser client (curl): no Origin, JSON content type.
    status, _, payload = _post_backtest(port)
    assert status == 200
    assert payload["ok"] is True


def test_cross_site_fetch_metadata_rejected(serve, tmp_path) -> None:
    _, port = serve(str(tmp_path / "r.sqlite3"))
    status, _, _ = _post_backtest(port, {"Sec-Fetch-Site": "cross-site"})
    assert status == 403
    status, _, _ = _request(
        port, "GET", "/api/runs", headers={"Origin": "https://evil.example"}
    )
    assert status == 403


@pytest.mark.parametrize(
    "content_type", ["text/plain", "application/x-www-form-urlencoded", "multipart/form-data"]
)
def test_non_json_content_type_post_rejected(serve, tmp_path, content_type) -> None:
    _, port = serve(str(tmp_path / "r.sqlite3"))
    status, _, payload = _post_backtest(port, {"Content-Type": content_type})
    assert status == 415
    assert "application/json" in payload["error"]


def test_json_content_type_with_charset_accepted(serve, tmp_path) -> None:
    _, port = serve(str(tmp_path / "r.sqlite3"))
    status, _, payload = _post_backtest(
        port, {"Content-Type": "application/json; charset=utf-8"}
    )
    assert status == 200
    assert payload["ok"] is True


def test_other_methods_rejected(serve, tmp_path) -> None:
    _, port = serve(str(tmp_path / "r.sqlite3"))
    for method in ("PUT", "PATCH", "DELETE", "OPTIONS"):
        status, _, _ = _request(port, method, "/api/backtest")
        assert status == 405, method


def test_dashboard_escapes_registry_strings_and_sets_csp(serve, tmp_path) -> None:
    _, port = serve(str(tmp_path / "r.sqlite3"))
    status, headers, body = _request(port, "GET", "/")
    assert status == 200
    # Registry-derived strings go through esc() before innerHTML.
    assert "esc(r.experiment_name)" in body
    assert "esc(r.run_id)" in body
    assert "esc(JSON.stringify(out.metrics" in body
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert headers["x-content-type-options"] == "nosniff"


def test_handler_has_socket_timeout(serve, tmp_path) -> None:
    server, _ = serve(str(tmp_path / "r.sqlite3"))
    handler = server.make_handler()
    assert handler.timeout is not None and 0 < handler.timeout <= 60
    assert Path(server.registry_path).exists() is False


# -- H2: strict-bool opt-ins ----------------------------------------------


@pytest.mark.parametrize(
    "allow_remote", ["false", "no", "true", "1", 1, 0, 1.0, None, [], ["yes"]]
)
def test_allow_remote_must_be_strict_bool(tmp_path, allow_remote) -> None:
    # Any truthy non-bool ("false" above all) must fail closed, on a
    # remote host and on loopback alike; never read as consent.
    for host in ("0.0.0.0", "127.0.0.1"):
        with pytest.raises(ValueError, match="allow_remote must be a bool"):
            APIServer(
                str(tmp_path / "r.sqlite3"),
                host=host,
                port=0,
                allow_remote=allow_remote,
            )
    with pytest.raises(ValueError, match="allow_remote must be a bool"):
        run_api(
            host="0.0.0.0",
            port=0,
            registry_path=str(tmp_path / "r.sqlite3"),
            allow_remote=allow_remote,
        )


def test_allow_remote_real_bools_unchanged(tmp_path) -> None:
    server = APIServer(str(tmp_path / "r.sqlite3"), host="127.0.0.1", port=0)
    assert server.allow_remote is False
    server = APIServer(
        str(tmp_path / "r.sqlite3"), host="0.0.0.0", port=0, allow_remote=True
    )
    assert server.allow_remote is True


def test_cli_cmd_api_rejects_non_bool_allow_remote(capsys) -> None:
    for host in ("0.0.0.0", "127.0.0.1"):
        args = Namespace(host=host, port=0, db=None, allow_remote="false")
        assert cmd_api(args) == 2
        payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert payload["ok"] is False
        assert "allow_remote must be a bool" in payload["error"]


def test_cmd_research_rejects_non_bool_synthetic(capsys) -> None:
    assert cmd_research(Namespace(synthetic="false")) == 2
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["ok"] is False
    assert "synthetic must be a bool" in payload["error"]


def test_registry_read_only_flags_must_be_bool(tmp_path) -> None:
    missing = tmp_path / "missing.sqlite3"
    for read_only in ("false", "true", 1, 0, None):
        with pytest.raises(RegistryError, match="read_only must be a bool"):
            ExperimentRegistry(str(missing), read_only=read_only)
    assert not missing.exists()

    db = tmp_path / "registry.sqlite3"
    with ExperimentRegistry(str(db)):
        pass
    for immutable in ("false", "true", 1, 0):
        with pytest.raises(RegistryError, match="immutable must be a bool"):
            ExperimentRegistry(str(db), read_only=True, immutable=immutable)


# -- M1: symlinked registry with hot WAL -----------------------------------


def test_symlinked_registry_hot_wal_serves_current_data(serve, tmp_path) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    link_dir = tmp_path / "link"
    link_dir.mkdir()
    real = real_dir / "registry.sqlite3"

    writer = ExperimentRegistry(str(real))
    try:
        experiment = writer.create_experiment("hot-wal")
        run_id = writer.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 1.0},
            dataset={"source": "test", "fingerprint": "abc"},
            status="COMPLETED",
        )
        # Writer still open: the committed run lives in an
        # uncheckpointed (hot) WAL beside the real file.
        wal = Path(f"{real}-wal")
        assert wal.is_file() and wal.stat().st_size > 0

        link = link_dir / "link.sqlite3"
        link.symlink_to(real)

        # Direct read-only open through the link must see the hot WAL
        # beside the resolved target and not select immutable=1
        # (which would silently serve the stale main file).
        with ExperimentRegistry(str(link), read_only=True) as registry:
            assert registry.opened_immutable is False
            assert [run.run_id for run in registry.list_runs()] == [run_id]

        _, port = serve(str(link))
        status, _, payload = _request(port, "GET", "/api/runs")
        assert status == 200
        assert payload["count"] == 1
        assert payload["runs"][0]["run_id"] == run_id

        status, _, payload = _request(port, "GET", f"/api/runs/{run_id}")
        assert status == 200
        assert payload["run_id"] == run_id

        # Nothing was created beside the link (no -wal/-shm/-journal
        # named after it); sidecars belong beside the resolved target.
        assert sorted(p.name for p in link_dir.iterdir()) == ["link.sqlite3"]
    finally:
        writer.close()


# -- L2: duplicate Sec-Fetch-Site, strict port strings, trailing dots ------


def test_duplicate_sec_fetch_site_rejected(serve, tmp_path) -> None:
    _, port = serve(str(tmp_path / "r.sqlite3"))
    for values in (
        ("same-origin", "cross-site"),
        ("cross-site", "same-origin"),
        ("same-origin", "same-origin"),
    ):
        headers = [("Sec-Fetch-Site", value) for value in values]
        status, _, payload = _post_backtest(port, headers)
        assert status == 400, values
        assert "Sec-Fetch-Site" in payload["error"]
        status, _, _ = _request(port, "GET", "/api/health", headers=headers)
        assert status == 400, values
    # A single same-origin value still passes.
    status, _, payload = _post_backtest(port, {"Sec-Fetch-Site": "same-origin"})
    assert status == 200
    assert payload["ok"] is True


@pytest.mark.parametrize(
    "port", ["8_000", " 8000", "8000 ", "+8000", "-8000", "", "8000.0", "0x1f40", "٨٠٠٠"]
)
def test_port_string_must_be_digits_only(tmp_path, port) -> None:
    with pytest.raises(ValueError, match="malformed port"):
        APIServer(str(tmp_path / "r.sqlite3"), host="127.0.0.1", port=port)


@pytest.mark.parametrize("port,expected", [("0", 0), ("08000", 8000), ("65535", 65535)])
def test_port_digit_string_accepted(tmp_path, port, expected) -> None:
    server = APIServer(str(tmp_path / "r.sqlite3"), host="127.0.0.1", port=port)
    assert server.port == expected


def test_cli_port_argument_digits_only() -> None:
    for bad in ("8_000", "+8000", " 8000", "8000.0"):
        with pytest.raises(SystemExit) as excinfo:
            build_parser().parse_args(["api", "--port", bad])
        assert excinfo.value.code == 2
    args = build_parser().parse_args(["api", "--port", "8000"])
    assert args.port == 8000


@pytest.mark.parametrize(
    "host,normalized", [("localhost.", "localhost"), ("127.0.0.1.", "127.0.0.1")]
)
def test_trailing_root_dot_bind_normalized(tmp_path, host, normalized) -> None:
    # One trailing root dot is the same loopback host, normalized at
    # bind time so the socket binds the canonical name/literal.
    server = APIServer(str(tmp_path / "r.sqlite3"), host=host, port=0)
    assert server.host == normalized


@pytest.mark.parametrize("host", ["localhost..", "127.0.0.1..", ".", ".."])
def test_multiple_trailing_dots_bind_rejected(tmp_path, host) -> None:
    with pytest.raises(ValueError):
        APIServer(str(tmp_path / "r.sqlite3"), host=host, port=0)
    with pytest.raises(ValueError):
        APIServer(str(tmp_path / "r.sqlite3"), host=host, port=0, allow_remote=True)


def test_trailing_root_dot_host_and_origin_consistent(serve, tmp_path) -> None:
    _, port = serve(str(tmp_path / "r.sqlite3"))
    for host_header in (f"localhost.:{port}", f"127.0.0.1.:{port}"):
        status, _, _ = _request(port, "GET", "/api/health", host_header=host_header)
        assert status == 200, host_header
    for host_header in (f"localhost..:{port}", f"127.0.0.1..:{port}"):
        status, _, _ = _request(port, "GET", "/api/health", host_header=host_header)
        assert status in (400, 403), host_header

    status, _, payload = _post_backtest(port, {"Origin": f"http://localhost.:{port}"})
    assert status == 200
    assert payload["ok"] is True
    status, _, _ = _post_backtest(port, {"Origin": f"http://localhost..:{port}"})
    assert status == 403


def test_health_registry_exists_is_existence_only(serve, tmp_path) -> None:
    db = tmp_path / "dir.sqlite3"
    db.mkdir()
    _, port = serve(str(db))
    status, _, health = _request(port, "GET", "/api/health")
    assert status == 200
    assert health["registry_exists"] is True
    status, _, payload = _request(port, "GET", "/api/runs")
    assert status == 500
    assert "registry error" in payload["error"]
    assert list(db.iterdir()) == []
