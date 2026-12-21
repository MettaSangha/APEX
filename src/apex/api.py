"""Local read-only API and embedded dashboard for APEX.

The API is deliberately small and safe by construction:

* GET endpoints never modify registry data (APEX-007/A9): the registry
  is opened through a SQLite ``mode=ro`` URI (``immutable=1`` when no
  hot WAL/journal sidecar exists beside the resolved target path, so
  not even ``-shm``/``-wal`` sidecars are created), and a missing
  registry is reported, never created. Residual (L1): when a hot
  WAL/journal sidecar does exist, the WAL-aware ``mode=ro`` open may
  create or recreate the ``-shm`` sidecar (and, beside a stray
  ``-journal``, an empty ``-wal``) next to the resolved registry file
  — never next to a symlink pointing at it. The database and WAL bytes
  (and mtimes) are unchanged, but "read-only" is not filesystem-pure
  in exactly the states a crashed writer leaves behind, and such a
  read may fail where that directory is not writable;
* its only mutation-free computation endpoint runs a synthetic backtest in
  memory and never creates orders, positions, or a paper ledger;
* it binds to loopback only unless the operator explicitly opts in with
  ``allow_remote``/``--allow-remote`` (APEX-007/A11), validates the
  ``Host`` header against the bound host/loopback names (DNS-rebinding
  defence), and rejects foreign ``Origin``/``Sec-Fetch-Site`` and
  non-JSON ``Content-Type`` on POST (CSRF defence). It never starts a
  live-trading path; ``live_enabled`` stays ``False``.

Residual risk: there is no authentication. Anyone who can reach the
bound interface can read registry summaries and run synthetic backtests
(CPU use). Loopback binding plus the Host/Origin checks contain that to
local processes and same-origin browser pages; ``--allow-remote``
removes the network containment and must only be used on a trusted
network. Origin-absent POSTs are accepted (with JSON content type)
because browsers always send ``Origin`` on POST, so an absent Origin
identifies a non-browser local client (e.g. curl), which already has
local access; see ``_check_origin``.

A plain :mod:`http.server` implementation is used so the package has no web
framework dependency.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import math
import os
import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, TypeVar
from urllib.parse import parse_qs, urlparse, urlsplit

import pandas as pd

from .backtest.engine import run_backtest
from .backtest.panel import build_panel, synthetic_bars
from .backtest.signals import make_strategy
from .registry import ExperimentRegistry, RegistryError, RunNotFound

DEFAULT_REGISTRY = os.environ.get("APEX_REGISTRY_PATH", "data/apex_registry.sqlite3")

_DASHBOARD = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>APEX local research</title>
<style>
  :root { color-scheme: light dark; }
  body { font: 15px/1.45 system-ui, -apple-system, Segoe UI, sans-serif; margin: 0; }
  main { max-width: 1080px; margin: 0 auto; padding: 28px 20px 60px; }
  h1 { margin: 0 0 4px; font-size: 1.65rem; }
  h2 { margin: 32px 0 10px; font-size: 1.12rem; }
  .muted { color: #667; font-size: .92rem; }
  .card { border: 1px solid #ccc; border-radius: 10px; padding: 16px; margin: 16px 0; }
  table { border-collapse: collapse; width: 100%; font-size: .9rem; }
  th, td { text-align: left; padding: 7px 8px; border-bottom: 1px solid #ddd; vertical-align: top; }
  th { color: #667; font-weight: 600; }
  .pill { display: inline-block; border: 1px solid #888; border-radius: 999px; padding: 1px 8px; font-size: .78rem; }
  form { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 10px; }
  label { display: grid; gap: 4px; font-size: .85rem; color: #556; }
  input, select, button { font: inherit; padding: 7px 9px; }
  button { cursor: pointer; border: 1px solid #888; border-radius: 7px; background: #eee; }
  button:hover { background: #e2e2e2; }
  pre { overflow: auto; max-height: 340px; padding: 12px; background: #f4f4f4; border-radius: 8px; font-size: .82rem; }
  .error { color: #b00; }
</style>
</head>
<body>
<main>
  <h1>APEX local research</h1>
  <p class="muted">Synthetic and registry data only. This dashboard never places live orders.</p>

  <section class="card">
    <h2>Status</h2>
    <div id="status" class="muted">Loading&hellip;</div>
  </section>

  <section>
    <h2>Registry runs</h2>
    <div class="card">
      <table>
        <thead><tr><th>Run</th><th>Experiment</th><th>Status</th><th>Final equity</th><th>Sharpe</th><th>Max DD</th><th>Created</th></tr></thead>
        <tbody id="runs"><tr><td colspan="7" class="muted">Loading&hellip;</td></tr></tbody>
      </table>
    </div>
  </section>

  <section>
    <h2>Synthetic backtest</h2>
    <div class="card">
      <form id="bt">
        <label>Strategy<select name="strategy"><option value="momentum">momentum</option><option value="equal_weight">equal_weight</option></select></label>
        <label>Lookback<input name="lookback" type="number" min="1" value="20"></label>
        <label>Bars<input name="bars" type="number" min="100" max="2000" value="600"></label>
        <label>Timeframe<select name="timeframe"><option value="1h">1h</option><option value="1d">1d</option></select></label>
        <label>Symbol<input name="symbol" value="BTC/USD"></label>
        <label>Initial equity<input name="initial_equity" type="number" min="1" step="100" value="10000"></label>
        <button type="submit">Run synthetic backtest</button>
      </form>
      <div id="bt-result" class="muted" style="margin-top:12px">No run yet.</div>
    </div>
  </section>
</main>
<script>
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const money = (x) => x == null ? "-" : Number(x).toLocaleString(undefined, {maximumFractionDigits: 2});
const pct = (x) => x == null ? "-" : (Number(x) >= 0 ? "+" : "") + (Number(x) * 100).toFixed(2) + "%";
async function json(url, options) {
  const r = await fetch(url, options);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.error || r.status + " " + r.statusText);
  return body;
}
async function load() {
  try {
    const [health, listed] = await Promise.all([json("/api/health"), json("/api/runs?limit=20")]);
    document.getElementById("status").innerHTML =
      `<span class="pill">paper only</span> ` + esc(health.mode || "") +
      ` &middot; registry: ` + (health.registry_exists ? "found" : "missing") +
      ` &middot; runs: ` + listed.count;
    document.getElementById("runs").innerHTML = listed.runs.length
      ? listed.runs.map((r) => `<tr><td>${esc(r.run_id)}</td><td>${esc(r.experiment_name)}</td><td>${esc(r.status)}</td>` +
        `<td>${money(r.final_equity)}</td><td>${r.sharpe == null ? "-" : Number(r.sharpe).toFixed(2)}</td>` +
        `<td>${r.max_drawdown == null ? "-" : Number(r.max_drawdown).toFixed(2)}</td><td>${esc(r.created_at || "")}</td></tr>`).join("")
      : `<tr><td colspan="7" class="muted">No recorded runs yet.</td></tr>`;
  } catch (e) {
    document.getElementById("status").textContent = "API error: " + e.message;
    document.getElementById("runs").innerHTML = `<tr><td colspan="7" class="muted">${esc(e.message)}</td></tr>`;
  }
}
document.getElementById("bt").addEventListener("submit", async (event) => {
  event.preventDefault();
  const f = new FormData(event.target);
  const payload = Object.fromEntries(f.entries());
  const el = document.getElementById("bt-result");
  el.className = "muted"; el.textContent = "Running synthetic backtest\u2026";
  try {
    const out = await json("/api/backtest", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)
    });
    el.innerHTML = `Run ${esc(out.run_id)} &middot; final equity ${money(out.final_equity)}` +
      ` &middot; return ${pct(out.total_return)} &middot; sharpe ${out.sharpe == null ? "-" : Number(out.sharpe).toFixed(2)}` +
      ` &middot; max DD ${out.max_drawdown == null ? "-" : Number(out.max_drawdown).toFixed(2)}` +
      ` &middot; trades ${out.trade_count} &middot; <span class="pill">synthetic</span>` +
      `<pre style="margin-top:10px">${esc(JSON.stringify(out.metrics, null, 2))}</pre>`;
  } catch (e) {
    el.className = "error"; el.textContent = "Backtest failed: " + e.message;
  }
});
load();
</script>
</body>
</html>
"""


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v) for v in value]
    if isinstance(value, bool) or value is None or isinstance(value, (str, int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return value
    if hasattr(value, "item"):
        try:
            return _jsonable(value.item())
        except Exception:
            pass
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _summary(run: Any) -> dict[str, Any]:
    metrics = run.metrics or {}
    return {
        "run_id": run.run_id,
        "experiment_id": run.experiment_id,
        "experiment_name": run.experiment_name,
        "created_at": run.created_at,
        "status": run.status,
        "seed": run.seed,
        "parent_run_id": run.parent_run_id,
        "attempt": run.attempt,
        "config_hash": run.config_hash,
        "metrics_hash": run.metrics_hash,
        "dataset_fingerprint": run.dataset_fingerprint,
        "code_version": run.code_version,
        "final_equity": metrics.get("final_equity"),
        "total_return": metrics.get("total_return"),
        "sharpe": metrics.get("sharpe"),
        "max_drawdown": metrics.get("max_drawdown"),
        "trade_count": metrics.get("trade_count"),
        "metrics": metrics,
    }


_T = TypeVar("_T")

_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$")


def _strip_root_dot(name: str) -> str:
    """Strip at most one trailing DNS root dot (``localhost.``).

    A single trailing dot is the same host, consistently at bind time
    and in Host/Origin checks. Two or more trailing dots are malformed
    (empty label) and are left in place so every check rejects them.
    """
    return name[:-1] if name.endswith(".") else name


def _is_loopback_host(host: str) -> bool:
    """True only for ``localhost`` and loopback IP literals.

    Hostnames are never resolved: a name that happens to resolve to
    loopback today could resolve elsewhere tomorrow (DNS rebinding /
    TOCTOU), so anything that is not literally loopback is treated as
    remote and requires the explicit opt-in. One trailing root dot is
    accepted (``localhost.``/``127.0.0.1.``); more are malformed.
    """
    name = _strip_root_dot(host.strip().lower())
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name.strip("[]")).is_loopback
    except ValueError:
        return False


def _validate_bind(host: Any, port: Any, allow_remote: Any) -> tuple[str, int]:
    """Validate bind configuration, failing closed on malformed values."""
    if not isinstance(allow_remote, bool):
        # A config/env string such as "false" must never read as consent
        # to bind remotely (H2); only a real bool opts in.
        raise ValueError(
            f"allow_remote must be a bool, got {allow_remote!r}; "
            "pass allow_remote=True explicitly to bind a non-loopback host"
        )
    if not isinstance(host, str) or not host.strip():
        raise ValueError("host must be a non-empty string")
    host = host.strip()
    bare = host[1:-1] if host.startswith("[") and host.endswith("]") else host
    # Normalize one trailing root dot so the socket binds the literal /
    # canonical name (``127.0.0.1.`` -> ``127.0.0.1``), matching the
    # Host/Origin checks; ``localhost..`` stays malformed below.
    bare = _strip_root_dot(bare)
    try:
        ipaddress.ip_address(bare)
        is_ip = True
    except ValueError:
        is_ip = False
    if not is_ip and not _HOSTNAME_RE.match(bare):
        raise ValueError(f"malformed host: {host!r}")
    if isinstance(port, bool) or not isinstance(port, (int, str)):
        raise ValueError(f"malformed port: {port!r}")
    if isinstance(port, str):
        # Digits only: int() would also accept "8_000", " 8000 ",
        # "+8000", and non-ASCII digits, none of which are a port an
        # operator should be able to smuggle past validation.
        if not re.fullmatch(r"[0-9]+", port):
            raise ValueError(f"malformed port: {port!r}")
        port_int = int(port, 10)
    else:
        port_int = port
    if not 0 <= port_int <= 65535:
        raise ValueError(f"port out of range (0-65535): {port_int}")
    if not _is_loopback_host(bare) and not allow_remote:
        raise ValueError(
            f"refusing to bind non-loopback host {host!r}: the APEX API has no "
            "authentication; pass --allow-remote (allow_remote=True) only on a "
            "trusted network"
        )
    return bare, port_int


def _port_argument(value: str) -> int:
    """argparse ``type=`` for ``--port``: ASCII digits only (see above)."""
    if not re.fullmatch(r"[0-9]+", value):
        raise argparse.ArgumentTypeError(
            f"malformed port: {value!r} (expected decimal digits only)"
        )
    return int(value, 10)


def _hostname_allowed(name: str, bound_host: str) -> bool:
    """Host/Origin hostname must be the bound host or a loopback name."""
    if _strip_root_dot(name.strip().lower()) == _strip_root_dot(
        bound_host.strip().lower()
    ):
        return True
    # Pass the raw name: _is_loopback_host strips its own single root
    # dot, and stripping here first would let "localhost.." through.
    return _is_loopback_host(name)


def _parse_authority(value: str) -> tuple[str, int | None] | None:
    """Parse a Host-header authority; ``None`` if malformed."""
    if not value or any(c in value for c in " \t\r\n/@?#\\"):
        return None
    try:
        parts = urlsplit(f"//{value}")
        hostname, port = parts.hostname, parts.port
    except ValueError:
        return None
    if not hostname:
        return None
    return hostname, port


def _fingerprint(path: Path) -> tuple[tuple[bool, int, int], ...]:
    marks = []
    for candidate in (path, Path(f"{path}-wal"), Path(f"{path}-journal")):
        try:
            stat = candidate.stat()
            marks.append((True, stat.st_size, stat.st_mtime_ns))
        except OSError:
            marks.append((False, 0, 0))
    return tuple(marks)


def _registry_read(path: str, operation: Callable[[ExperimentRegistry], _T]) -> tuple[bool, _T | None]:
    """Run ``operation`` against a genuinely read-only registry.

    Returns ``(False, None)`` when the registry file does not exist;
    callers map that to the existing API contract (empty run list /
    404) and nothing is created. An existing but unreadable/corrupt
    registry raises, so it surfaces as a 500 rather than silently
    looking empty.

    If a writer raced an ``immutable=1`` read (file/sidecar fingerprint
    changed underneath it), the read is repeated once with a WAL-aware
    ``mode=ro`` open so the result is a consistent snapshot.

    The path is resolved once up front (M1): the fingerprint, the
    hot-sidecar check inside :class:`ExperimentRegistry`, and the open
    itself must all look beside the resolved target, never beside a
    symlink — otherwise a symlinked registry with a hot WAL would be
    read ``immutable=1`` and silently serve stale data. Residual (L1):
    the WAL-aware open may create/recreate ``-shm`` (and an empty
    ``-wal`` beside a stray ``-journal``) next to the resolved file;
    database/WAL bytes are never modified.
    """
    registry_path = Path(path).resolve()
    if not registry_path.exists():
        return False, None
    if not registry_path.is_file():
        raise RegistryError(f"registry path is not a file: {path}")
    before = _fingerprint(registry_path)
    with ExperimentRegistry(registry_path, read_only=True) as registry:
        result = operation(registry)
        was_immutable = registry.opened_immutable
    if was_immutable and _fingerprint(registry_path) != before:
        with ExperimentRegistry(registry_path, read_only=True, immutable=False) as registry:
            result = operation(registry)
    return True, result


class _Server(ThreadingHTTPServer):
    daemon_threads = True


class _ServerV6(_Server):
    address_family = socket.AF_INET6


class APIServer:
    """Configurable local server wrapper around the HTTP handler.

    Non-loopback binds are refused unless ``allow_remote=True`` is
    passed explicitly; malformed host/port values raise ``ValueError``
    before any socket is opened (fail closed). ``allow_remote`` must
    be a real ``bool``: a truthy non-bool such as the string
    ``"false"`` (the classic config/env plumbing accident) raises
    ``ValueError`` instead of reading as consent (H2).
    """

    def __init__(
        self,
        registry_path: str = DEFAULT_REGISTRY,
        host: str = "127.0.0.1",
        port: int = 8000,
        *,
        allow_remote: bool = False,
    ):
        self.registry_path = str(registry_path)
        # _validate_bind enforces the strict-bool opt-in (H2) before
        # any socket exists; store the validated value, never bool(x).
        self.host, self.port = _validate_bind(host, port, allow_remote)
        self.allow_remote = allow_remote
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def make_handler(self) -> type[BaseHTTPRequestHandler]:
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            # Idle/slow clients are dropped instead of holding a thread
            # (and its socket) forever.
            timeout = 10

            def _send(
                self,
                status: int,
                body: bytes,
                content_type: str = "application/json",
                extra_headers: dict[str, str] | None = None,
            ) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                for name, value in (extra_headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def _json(self, status: int, payload: Any) -> None:
                self._send(status, json.dumps(_jsonable(payload), indent=2).encode("utf-8"))

            def _error(self, status: int, message: str) -> None:
                # The request body may be unread; do not let keep-alive
                # parsing reinterpret it as the next request.
                self.close_connection = True
                self._json(status, {"error": message})

            # -- APEX-007/A11 request guards --------------------------
            def _bound_host(self) -> str:
                return str(self.server.bound_host)  # type: ignore[attr-defined]

            def _bound_port(self) -> int:
                return int(self.server.server_address[1])

            def _check_host(self) -> bool:
                hosts = self.headers.get_all("Host") or []
                if len(hosts) != 1:
                    self._error(400, "exactly one Host header is required")
                    return False
                parsed = _parse_authority(hosts[0].strip())
                if parsed is None:
                    self._error(400, "malformed Host header")
                    return False
                hostname, port = parsed
                if not _hostname_allowed(hostname, self._bound_host()):
                    self._error(403, "Host header does not match the bound host")
                    return False
                if port is not None and port != self._bound_port():
                    self._error(403, "Host header port does not match the bound port")
                    return False
                return True

            def _check_origin(self) -> bool:
                """Reject foreign browser origins.

                Browsers always send ``Origin`` on POST (and on
                cross-origin fetches), so a present-but-foreign Origin
                is a CSRF/rebinding attempt and is refused. An absent
                Origin means a non-browser client (curl, tests), which
                already has local access; POSTs from such clients are
                still required to use ``application/json`` (a
                non-simple content type a cross-origin form cannot
                produce), and no CORS headers are ever emitted.
                """
                origins = self.headers.get_all("Origin") or []
                if len(origins) > 1:
                    self._error(400, "multiple Origin headers are not accepted")
                    return False
                fetch_sites = self.headers.get_all("Sec-Fetch-Site") or []
                if len(fetch_sites) > 1:
                    # Like duplicate Host/Origin: first-value-wins would
                    # let "same-origin" shadow a later "cross-site".
                    self._error(400, "multiple Sec-Fetch-Site headers are not accepted")
                    return False
                fetch_site = (fetch_sites[0] if fetch_sites else "").strip().lower()
                if fetch_site and fetch_site not in {"same-origin", "none"}:
                    self._error(403, "cross-site requests are not accepted")
                    return False
                if not origins:
                    return True
                origin = origins[0].strip()
                try:
                    parts = urlsplit(origin)
                    hostname, port = parts.hostname, parts.port
                except ValueError:
                    parts, hostname, port = None, None, None
                if (
                    parts is None
                    or parts.scheme != "http"
                    or not hostname
                    or parts.username
                    or parts.password
                    or parts.path not in ("", "/")
                    or parts.query
                    or parts.fragment
                    or not _hostname_allowed(hostname, self._bound_host())
                    or (port if port is not None else 80) != self._bound_port()
                ):
                    self._error(403, "foreign Origin is not accepted")
                    return False
                return True

            def _guard(self) -> bool:
                return self._check_host() and self._check_origin()

            def _path(self) -> str:
                return urlparse(self.path).path.rstrip("/") or "/"

            def _query(self) -> dict[str, list[str]]:
                return parse_qs(urlparse(self.path).query)

            def do_GET(self) -> None:
                if not self._guard():
                    return
                path = self._path()
                if path == "/":
                    self._send(
                        200,
                        _DASHBOARD.encode("utf-8"),
                        "text/html; charset=utf-8",
                        {
                            "Content-Security-Policy": (
                                "default-src 'self'; script-src 'unsafe-inline'; "
                                "style-src 'unsafe-inline'; img-src 'none'; "
                                "frame-ancestors 'none'; base-uri 'none'; "
                                "form-action 'self'"
                            )
                        },
                    )
                    return
                if path == "/api/health":
                    # Existence only, deliberately: probing readability
                    # would open the registry on every health check
                    # (and could create -shm beside a hot WAL, L1).
                    # A corrupt/directory registry therefore reports
                    # registry_exists=true here while the runs
                    # endpoints surface the real error as 500.
                    exists = Path(self.server.registry_path).exists()  # type: ignore[attr-defined]
                    self._json(200, {
                        "status": "ok",
                        "mode": "paper",
                        "live_enabled": False,
                        "registry_path": self.server.registry_path,  # type: ignore[attr-defined]
                        "registry_exists": exists,
                    })
                    return
                if path == "/api/runs":
                    try:
                        limit = int(self._query().get("limit", ["50"])[0])
                    except ValueError:
                        self._error(400, "limit must be an integer")
                        return
                    limit = max(1, min(1000, limit))
                    try:
                        # Missing registry -> empty list (existing
                        # contract; /api/health distinguishes missing
                        # via registry_exists). Nothing is created.
                        found, runs = _registry_read(
                            self.server.registry_path,  # type: ignore[attr-defined]
                            lambda registry: registry.list_runs(limit=limit),
                        )
                    except Exception as exc:
                        if not Path(self.server.registry_path).exists():  # type: ignore[attr-defined]
                            found, runs = False, None
                        else:
                            self._error(500, f"registry error: {exc}")
                            return
                    runs = runs or []
                    self._json(200, {"runs": [_summary(run) for run in runs], "count": len(runs)})
                    return
                if path.startswith("/api/runs/"):
                    run_id = path.split("/", 3)[-1]
                    try:
                        found, run = _registry_read(
                            self.server.registry_path,  # type: ignore[attr-defined]
                            lambda registry: registry.get_run(run_id),
                        )
                    except RunNotFound as exc:
                        self._error(404, str(exc))
                        return
                    except Exception as exc:
                        if not Path(self.server.registry_path).exists():  # type: ignore[attr-defined]
                            found, run = False, None
                        else:
                            self._error(500, f"registry error: {exc}")
                            return
                    if not found or run is None:
                        self._error(404, f"unknown run: {run_id}")
                        return
                    self._json(200, run.to_dict())
                    return
                if path == "/api/backtest":
                    self._error(405, "POST /api/backtest is required")
                    return
                self._error(404, "not found")

            def do_POST(self) -> None:
                if not self._guard():
                    return
                if self._path() != "/api/backtest":
                    self._error(404, "not found")
                    return
                content_types = self.headers.get_all("Content-Type") or []
                media_type = (
                    content_types[0].split(";", 1)[0].strip().lower()
                    if len(content_types) == 1
                    else ""
                )
                if media_type != "application/json":
                    # Also a CSRF barrier: a cross-origin HTML form can
                    # only send urlencoded/multipart/text-plain bodies.
                    self._error(415, "Content-Type must be application/json")
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self._error(400, "invalid Content-Length")
                    return
                if length <= 0 or length > 200_000:
                    self._error(400, "request body must be between 1 and 200000 bytes")
                    return
                try:
                    payload = json.loads(self.rfile.read(length).decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._error(400, "invalid JSON body")
                    return
                if not isinstance(payload, dict):
                    self._error(400, "JSON body must be an object")
                    return
                try:
                    bars = int(payload.get("bars", 600))
                    if bars < 50 or bars > 5000:
                        raise ValueError("bars must be between 50 and 5000")
                    strategy = str(payload.get("strategy", "momentum")).lower()
                    if strategy not in {"momentum", "equal_weight"}:
                        raise ValueError("strategy must be 'momentum' or 'equal_weight'")
                    lookback = int(payload.get("lookback", 20))
                    if not 1 <= lookback <= 1000:
                        raise ValueError("lookback must be between 1 and 1000")
                    initial_equity = float(payload.get("initial_equity", 10_000))
                    if not math.isfinite(initial_equity) or initial_equity <= 0:
                        raise ValueError("initial_equity must be positive and finite")
                    symbol = str(payload.get("symbol", "BTC/USD")) or "BTC/USD"
                    timeframe = str(payload.get("timeframe", "1h"))
                    if timeframe not in {"1m", "5m", "15m", "1h", "4h", "1d"}:
                        raise ValueError("unsupported timeframe")
                    bars_frame = synthetic_bars(
                        bars=bars, symbol=symbol, timeframe=timeframe, seed=7
                    )
                    panel = build_panel(bars_frame)
                    fn = make_strategy(strategy, lookback=lookback if strategy == "momentum" else 0)
                    result = run_backtest(
                        panel,
                        fn,
                        initial_equity=initial_equity,
                        strategy_name=strategy,
                        strategy_version="1.0.0",
                        min_bars=lookback if strategy == "momentum" else 0,
                    )
                    self._json(200, {
                        "ok": True,
                        "synthetic": True,
                        "run_id": result.run_id,
                        "strategy_name": result.strategy_name,
                        "strategy_version": result.strategy_version,
                        "initial_equity": result.initial_equity,
                        "final_equity": result.final_equity,
                        "total_return": result.total_return,
                        "sharpe": result.metrics.get("sharpe"),
                        "max_drawdown": result.metrics.get("max_drawdown"),
                        "trade_count": len(result.trades),
                        "metrics": result.metrics,
                        "data_quality": result.data_quality,
                        "validation": result.validation,
                        "equity": {
                            "timestamps": [int(v) for v in result.equity.index],
                            "values": [
                                float(v)
                                for v in (
                                    result.equity["equity"].tolist()
                                    if isinstance(result.equity, pd.DataFrame)
                                    else result.equity.tolist()
                                )
                            ],
                        },
                        "trades": len(result.trades),
                    })
                except Exception as exc:
                    self._error(400, str(exc))
                return

            def _method_not_allowed(self) -> None:
                if self._guard():
                    self._error(405, "method not allowed")

            do_PUT = _method_not_allowed
            do_PATCH = _method_not_allowed
            do_DELETE = _method_not_allowed
            do_OPTIONS = _method_not_allowed
            do_HEAD = _method_not_allowed

            def log_message(self, format: str, *args: Any) -> None:
                return

        Handler.registry_path = self.registry_path  # type: ignore[attr-defined]
        return Handler

    def start(self) -> APIServer:
        if self._server is not None:
            raise RuntimeError("server is already running")
        handler = self.make_handler()
        try:
            is_v6 = ipaddress.ip_address(self.host).version == 6
        except ValueError:
            is_v6 = False
        server_cls = _ServerV6 if is_v6 else _Server
        self._server = server_cls((self.host, self.port), handler)
        self._server.registry_path = self.registry_path  # type: ignore[attr-defined]
        self._server.bound_host = self.host  # type: ignore[attr-defined]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        self._thread = None

    def __enter__(self) -> APIServer:
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()


def run_api(
    host: str = "127.0.0.1",
    port: int = 8000,
    registry_path: str = DEFAULT_REGISTRY,
    *,
    allow_remote: bool = False,
) -> int:
    # APIServer validates host/port and refuses non-loopback binds
    # without allow_remote before opening any socket (ValueError).
    server = APIServer(registry_path, host, port, allow_remote=allow_remote).start()
    display_host = f"[{server.host}]" if ":" in server.host else server.host
    print(json.dumps({
        "ok": True,
        "mode": "paper",
        "live_enabled": False,
        "allow_remote": server.allow_remote,
        "url": f"http://{display_host}:{server._server.server_address[1]}",
        "registry_path": registry_path,
    }, sort_keys=True))
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


def _cli() -> int:
    parser = argparse.ArgumentParser(prog="apex api", description="Run the local APEX API and dashboard")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=_port_argument, default=8000)
    parser.add_argument("--db", default=DEFAULT_REGISTRY)
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="allow binding a non-loopback host (no authentication; trusted networks only)",
    )
    args = parser.parse_args()
    try:
        return run_api(args.host, args.port, args.db, allow_remote=args.allow_remote)
    except (ValueError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
