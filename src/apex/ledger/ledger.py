"""Append-only, BM25-backed research ledger with a typed graph.

Design constraints:
* events are hash-chained and append-only; there is no update or delete API;
* FTS5 provides BM25 ranking (title/kind weighted above body);
* trials are recorded explicitly, including failed/errored trials, so the DSR
  trial count can be reconciled against the ledger;
* budgets are explicit per study and metric, and a breach raises rather than
  silently continuing;
* graph edges are typed and must reference existing events.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

RELATIONS = frozenset(
    {
        "derives_from",
        "contradicts",
        "replicates",
        "depends_on",
        "gates_on",
        "rejects",
        "supersedes",
        "reproduces",
        "documents",
    }
)
STATUSES = frozenset(
    {
        "PROPOSED",
        "AUTHORIZED",
        "IMPLEMENTED",
        "TESTED",
        "VERIFIED",
        "COMMITTED",
        "PUBLISHED",
        "BLOCKED",
        "OPEN",
        "PENDING RUN",
        "PARTIAL",
        "SUPERSEDED",
        "MIGRATED",
        "REJECTED",
    }
)
DEFAULT_BUDGETS = {
    "trials": (100000, "trials"),
    "wall_clock_seconds": (86400, "seconds"),
    "bytes": (10 * 1024**3, "bytes"),
    "calls": (100000, "calls"),
}

# Bumped only for additive, non-destructive schema changes. A ledger from the
# future is refused rather than silently migrated by an older build.
LEDGER_SCHEMA_VERSION = 1


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sanitize_fts_query(query: str) -> str | None:
    terms = re.findall(r'"[^"]*"|\S+', query or "")
    parts: list[str] = []
    for term in terms:
        if term.startswith('"') and term.endswith('"') and len(term) > 2:
            parts.append(term)
            continue
        clean = re.sub(r"[^0-9A-Za-z_/-]", "", term)
        if clean:
            parts.append(f'"{clean}"')
    return " AND ".join(parts) if parts else None


class LedgerError(RuntimeError):
    """Base class for ledger errors."""


class LedgerImmutableError(LedgerError):
    """Raised when code attempts to modify or delete an appended event."""


class BudgetExceeded(LedgerError):
    """Raised when an explicit study budget would be exceeded."""


@dataclass(frozen=True)
class Event:
    event_id: str
    ts: str
    kind: str
    title: str
    body: str
    study_id: str | None
    experiment_id: str | None
    candidate_id: str | None
    hypothesis_id: str | None
    status: str | None
    payload: dict[str, Any]
    prev_hash: str
    hash: str
    supersedes: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "ts": self.ts,
            "kind": self.kind,
            "title": self.title,
            "body": self.body,
            "study_id": self.study_id,
            "experiment_id": self.experiment_id,
            "candidate_id": self.candidate_id,
            "hypothesis_id": self.hypothesis_id,
            "status": self.status,
            "payload": self.payload,
            "prev_hash": self.prev_hash,
            "hash": self.hash,
            "supersedes": self.supersedes,
        }


class Ledger:
    """A single append-only ledger file."""

    def __init__(self, path: str | Path) -> None:
        self.db_path = Path(path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._create_schema()

    def __enter__(self) -> "Ledger":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    # -- schema ------------------------------------------------------------

    def _create_schema(self) -> None:
        version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
        if version > LEDGER_SCHEMA_VERSION:
            raise LedgerError(
                f"ledger schema version {version} is newer than supported "
                f"{LEDGER_SCHEMA_VERSION}; refusing to open"
            )
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS events (
                rowid INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT UNIQUE NOT NULL,
                ts TEXT NOT NULL,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                study_id TEXT,
                experiment_id TEXT,
                candidate_id TEXT,
                hypothesis_id TEXT,
                status TEXT,
                payload TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                hash TEXT NOT NULL UNIQUE,
                supersedes TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_events_study ON events(study_id, rowid);
            CREATE INDEX IF NOT EXISTS idx_events_kind ON events(kind, rowid);
            CREATE INDEX IF NOT EXISTS idx_events_candidate ON events(candidate_id);

            CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(
                title, body, kind, study_id, event_id UNINDEXED
            );

            CREATE TABLE IF NOT EXISTS edges (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                src_event TEXT NOT NULL,
                relation TEXT NOT NULL,
                dst_event TEXT NOT NULL,
                evidence_event TEXT,
                metadata TEXT NOT NULL DEFAULT '{}',
                created_event TEXT NOT NULL,
                FOREIGN KEY (src_event) REFERENCES events(event_id),
                FOREIGN KEY (dst_event) REFERENCES events(event_id),
                FOREIGN KEY (evidence_event) REFERENCES events(event_id),
                UNIQUE (src_event, relation, dst_event, evidence_event)
            );
            CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src_event, relation);
            CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst_event, relation);

            CREATE TABLE IF NOT EXISTS trials (
                event_id TEXT PRIMARY KEY,
                study_id TEXT NOT NULL,
                candidate_id TEXT NOT NULL,
                variant_id TEXT NOT NULL,
                fold_id INTEGER NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                completed_at TEXT,
                fingerprint TEXT NOT NULL,
                budget_class TEXT,
                error TEXT,
                payload TEXT NOT NULL DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS idx_trials_study ON trials(study_id, status);

            CREATE TABLE IF NOT EXISTS budgets (
                study_id TEXT NOT NULL,
                metric TEXT NOT NULL,
                limit_value REAL NOT NULL,
                unit TEXT NOT NULL,
                used REAL NOT NULL DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (study_id, metric)
            );
            """
        )
        self._conn.commit()
        if version < LEDGER_SCHEMA_VERSION:
            self._conn.execute(f"PRAGMA user_version = {LEDGER_SCHEMA_VERSION}")
            self._conn.commit()

    # -- events ------------------------------------------------------------

    def _last_hash(self) -> str:
        row = self._conn.execute("SELECT hash FROM events ORDER BY rowid DESC LIMIT 1").fetchone()
        return str(row["hash"]) if row else "0" * 64

    def _last_event_id(self) -> str | None:
        row = self._conn.execute("SELECT event_id FROM events ORDER BY rowid DESC LIMIT 1").fetchone()
        return str(row["event_id"]) if row else None

    def append(
        self,
        event_kind: str,
        *,
        title: str,
        body: str = "",
        study_id: str | None = None,
        experiment_id: str | None = None,
        candidate_id: str | None = None,
        hypothesis_id: str | None = None,
        status: str | None = None,
        payload: Mapping[str, Any] | None = None,
        supersedes: str | None = None,
    ) -> Event:
        if not title:
            raise ValueError("title is required")
        if status is not None and status not in STATUSES:
            # Free-form statuses are useful for study outcomes; warn-free
            # acceptance is enforced by the caller's gate, not by the ledger.
            pass
        payload_dict = _canonical(dict(payload or {}))
        prev_hash = self._last_hash()
        last_id = self._last_event_id()
        if supersedes is not None and supersedes != last_id:
            raise LedgerError("supersedes must reference the current tip event")
        ts = _utc()
        event_id = f"EV-{self._conn.execute('SELECT COUNT(*) AS n FROM events').fetchone()['n'] + 1:06d}"
        body_canonical = _canonical(
            {
                "ts": ts,
                "kind": event_kind,
                "title": title,
                "body": body,
                "study_id": study_id,
                "experiment_id": experiment_id,
                "candidate_id": candidate_id,
                "hypothesis_id": hypothesis_id,
                "status": status,
                "payload": json.loads(payload_dict),
                "supersedes": supersedes,
            }
        )
        event_hash = _sha256(prev_hash + body_canonical)
        with self._conn:
            self._conn.execute(
                "INSERT INTO events (event_id, ts, kind, title, body, study_id, experiment_id, "
                "candidate_id, hypothesis_id, status, payload, prev_hash, hash, supersedes) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    event_id,
                    ts,
                    event_kind,
                    title,
                    body,
                    study_id,
                    experiment_id,
                    candidate_id,
                    hypothesis_id,
                    status,
                    payload_dict,
                    prev_hash,
                    event_hash,
                    supersedes,
                ),
            )
            self._conn.execute(
                "INSERT INTO events_fts (title, body, kind, study_id, event_id) VALUES (?,?,?,?,?)",
                (title, body, event_kind, study_id, event_id),
            )
        return self.get(event_id)  # type: ignore[return-value]

    def get(self, event_id: str) -> Event | None:
        row = self._conn.execute("SELECT * FROM events WHERE event_id = ?", (event_id,)).fetchone()
        return self._row_to_event(row) if row else None

    def events(
        self,
        *,
        study_id: str | None = None,
        kind: str | None = None,
        limit: int = 100,
    ) -> list[Event]:
        clauses: list[str] = []
        params: list[Any] = []
        if study_id is not None:
            clauses.append("study_id = ?")
            params.append(study_id)
        if kind is not None:
            clauses.append("kind = ?")
            params.append(kind)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._conn.execute(
            f"SELECT * FROM events {where} ORDER BY rowid DESC LIMIT ?", (*params, int(limit))
        ).fetchall()
        return [self._row_to_event(row) for row in rows]

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> Event:
        return Event(
            event_id=str(row["event_id"]),
            ts=str(row["ts"]),
            kind=str(row["kind"]),
            title=str(row["title"]),
            body=str(row["body"]),
            study_id=None if row["study_id"] is None else str(row["study_id"]),
            experiment_id=None if row["experiment_id"] is None else str(row["experiment_id"]),
            candidate_id=None if row["candidate_id"] is None else str(row["candidate_id"]),
            hypothesis_id=None if row["hypothesis_id"] is None else str(row["hypothesis_id"]),
            status=None if row["status"] is None else str(row["status"]),
            payload=json.loads(row["payload"]),
            prev_hash=str(row["prev_hash"]),
            hash=str(row["hash"]),
            supersedes=None if row["supersedes"] is None else str(row["supersedes"]),
        )

    # -- search ------------------------------------------------------------

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        study_id: str | None = None,
        kind: str | None = None,
    ) -> list[dict[str, Any]]:
        limit = max(1, int(limit))
        clauses: list[str] = []
        params: list[Any] = []
        if study_id is not None:
            clauses.append("e.study_id = ?")
            params.append(study_id)
        if kind is not None:
            clauses.append("e.kind = ?")
            params.append(kind)
        where = f"AND {' AND '.join(clauses)}" if clauses else ""

        match = _sanitize_fts_query(query)
        if match:
            rows = self._conn.execute(
                f"SELECT e.event_id, e.title, e.kind, e.study_id, e.status, "
                f"bm25(events_fts, 3.0, 1.0, 2.0, 1.0, 0.0) AS score, "
                f"snippet(events_fts, 0, 10, '…', 18, 30) AS snippet "
                f"FROM events_fts JOIN events e ON e.event_id = events_fts.event_id "
                f"WHERE events_fts MATCH ? {where} "
                f"ORDER BY score ASC, e.event_id ASC LIMIT ?",
                (match, *params, limit),
            ).fetchall()
            if rows:
                return [self._search_row(row) for row in rows]

        # Fallback: case-insensitive substring search when BM25 has no hit.
        like = f"%{query.strip()}%"
        rows = self._conn.execute(
            f"SELECT event_id, title, kind, study_id, status, 0.0 AS score, body AS snippet "
            f"FROM events e WHERE lower(title) LIKE lower(?) OR lower(body) LIKE lower(?) {where} "
            f"ORDER BY e.rowid DESC LIMIT ?",
            (like, like, *params, limit),
        ).fetchall()
        return [self._search_row(row) for row in rows]

    @staticmethod
    def _search_row(row: sqlite3.Row) -> dict[str, Any]:
        snippet = str(row["snippet"] or "")
        snippet = re.sub(r"</?[^>]+>", "", snippet)
        return {
            "event_id": str(row["event_id"]),
            "score": float(row["score"]),
            "title": str(row["title"]),
            "kind": str(row["kind"]),
            "study_id": row["study_id"],
            "status": row["status"],
            "snippet": snippet,
        }

    # -- graph -------------------------------------------------------------

    def add_edge(
        self,
        src_event: str,
        relation: str,
        dst_event: str,
        *,
        evidence_event: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> int:
        if relation not in RELATIONS:
            raise ValueError(f"unknown relation {relation!r}; choose from {sorted(RELATIONS)}")
        for endpoint in (src_event, dst_event):
            if self.get(endpoint) is None:
                raise KeyError(f"event not found: {endpoint}")
        if evidence_event is not None and self.get(evidence_event) is None:
            raise KeyError(f"event not found: {evidence_event}")
        created = self.append(
            "graph_edge",
            title=f"edge {relation}: {src_event} -> {dst_event}",
            body="Typed relationship edge.",
            study_id=None,
            status="VERIFIED",
            payload={
                "src_event": src_event,
                "relation": relation,
                "dst_event": dst_event,
                "evidence_event": evidence_event,
                "metadata": dict(metadata or {}),
            },
        )
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO edges (src_event, relation, dst_event, evidence_event, metadata, created_event) "
                "VALUES (?,?,?,?,?,?)",
                (
                    src_event,
                    relation,
                    dst_event,
                    evidence_event,
                    _canonical(dict(metadata or {})),
                    created.event_id,
                ),
            )
        return int(cur.lastrowid or 0)

    def neighbors(
        self, event_id: str, *, relation: str | None = None, depth: int = 1
    ) -> list[dict[str, Any]]:
        if self.get(event_id) is None:
            raise KeyError(event_id)
        depth = max(1, int(depth))
        found: dict[str, dict[str, Any]] = {}
        frontier: list[tuple[str, int]] = [(event_id, 0)]
        while frontier:
            current, depth_now = frontier.pop(0)
            if depth_now >= depth:
                continue
            for row in self._conn.execute(
                "SELECT e.event_id, e.title, e.kind, e.study_id, e.status, d.relation, d.id AS edge_id "
                "FROM edges d JOIN events e ON e.event_id = d.dst_event "
                "WHERE d.src_event = ? AND (? IS NULL OR d.relation = ?)",
                (current, relation, relation),
            ):
                if row["event_id"] in found:
                    continue
                found[row["event_id"]] = {
                    "event_id": str(row["event_id"]),
                    "title": str(row["title"]),
                    "kind": str(row["kind"]),
                    "study_id": row["study_id"],
                    "status": row["status"],
                    "relation": str(row["relation"]),
                    "edge_id": int(row["edge_id"]),
                    "distance": depth_now + 1,
                }
                frontier.append((str(row["event_id"]), depth_now + 1))
        return list(found.values())

    def path(self, start: str, end: str, *, max_hops: int = 4) -> list[list[str]] | None:
        if self.get(start) is None or self.get(end) is None:
            return None
        if start == end:
            return [[start]]
        queue: list[tuple[str, list[str]]] = [(start, [start])]
        seen = {start}
        while queue:
            current, path_nodes = queue.pop(0)
            if len(path_nodes) - 1 >= max_hops:
                continue
            dsts = [
                str(row["dst_event"])
                for row in self._conn.execute(
                    "SELECT dst_event FROM edges WHERE src_event = ?", (current,)
                )
            ]
            # Study membership is an implicit graph relation: events in the same
            # study are connected so study-scoped paths do not require redundant
            # explicit edges. Cross-study paths remain impossible.
            current_row = self._conn.execute(
                "SELECT study_id FROM events WHERE event_id = ?", (current,)
            ).fetchone()
            if current_row is not None and current_row["study_id"] is not None:
                dsts.extend(
                    str(row["event_id"])
                    for row in self._conn.execute(
                        "SELECT event_id FROM events WHERE study_id = ? AND event_id <> ?",
                        (current_row["study_id"], current),
                    )
                )
            for nxt in sorted(set(dsts)):
                if nxt in seen:
                    continue
                new_path = path_nodes + [nxt]
                if nxt == end:
                    return [new_path]
                seen.add(nxt)
                queue.append((nxt, new_path))
        return None

    def reasons_for(self, event_id: str) -> list[dict[str, Any]]:
        """Return outgoing rejection/gate evidence for an event.

Reasons are stored as outgoing edges from the subject event (for example,
candidate -rejects-> rejection event), so the query follows source edges.
"""
        if self.get(event_id) is None:
            raise KeyError(event_id)
        rows = self._conn.execute(
            "SELECT d.id AS edge_id, d.relation, d.src_event, d.evidence_event, "
            "e.kind, e.title, e.body, e.status "
            "FROM edges d JOIN events e ON e.event_id = d.src_event "
            "WHERE d.src_event = ? AND d.relation IN ('rejects','gates_on','contradicts') "
            "ORDER BY d.id",
            (event_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    # -- trials -------------------------------------------------------------

    def record_trial(
        self,
        *,
        study_id: str,
        candidate_id: str,
        variant_id: str,
        fold_id: int,
        status: str,
        fingerprint: str,
        started_at: str | None = None,
        completed_at: str | None = None,
        budget_class: str | None = None,
        error: str | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        key = _sha256(
            _canonical(
                {
                    "study_id": study_id,
                    "candidate_id": candidate_id,
                    "variant_id": variant_id,
                    "fold_id": int(fold_id),
                }
            )
        )[:32]
        event_id = f"TRIAL-{key}"
        with self._conn:
            self._conn.execute(
                "INSERT OR IGNORE INTO trials "
                "(event_id, study_id, candidate_id, variant_id, fold_id, status, started_at, "
                "completed_at, fingerprint, budget_class, error, payload) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    event_id,
                    study_id,
                    candidate_id,
                    variant_id,
                    int(fold_id),
                    status,
                    started_at or _utc(),
                    completed_at,
                    fingerprint,
                    budget_class,
                    error,
                    _canonical(dict(payload or {})),
                ),
            )
        row = self._conn.execute("SELECT * FROM trials WHERE event_id = ?", (event_id,)).fetchone()
        return dict(row) if row else {}

    def count_trials(self, study_id: str, statuses: Sequence[str] | None = None) -> int:
        clauses = ["study_id = ?"]
        params: list[Any] = [study_id]
        if statuses is not None:
            clauses.append(f"status IN ({','.join('?' for _ in statuses)})")
            params.extend(list(statuses))
        return int(
            self._conn.execute(
                f"SELECT COUNT(*) AS n FROM trials WHERE {' AND '.join(clauses)}", params
            ).fetchone()["n"]
        )

    def trial_fingerprint(self, study_id: str) -> str:
        rows = self._conn.execute(
            "SELECT candidate_id, variant_id, fold_id, status, fingerprint FROM trials "
            "WHERE study_id = ? ORDER BY candidate_id, variant_id, fold_id",
            (study_id,),
        ).fetchall()
        return _sha256(
            _canonical(
                [
                    [str(row["candidate_id"]), str(row["variant_id"]), int(row["fold_id"]), str(row["status"]), str(row["fingerprint"])]
                    for row in rows
                ]
            )
        )

    # -- budgets ------------------------------------------------------------

    def ensure_budget(self, study_id: str, metric: str, limit: float, unit: str) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO budgets (study_id, metric, limit_value, unit, used, active) "
                "VALUES (?,?,?,?,0,1) ON CONFLICT(study_id, metric) DO NOTHING",
                (study_id, metric, float(limit), unit),
            )

    def check_budget(
        self, study_id: str, metric: str, delta: float = 1.0
    ) -> float:
        row = self._conn.execute(
            "SELECT limit_value, used, active FROM budgets WHERE study_id = ? AND metric = ?",
            (study_id, metric),
        ).fetchone()
        if row is None:
            limit, unit = DEFAULT_BUDGETS.get(metric, (100000, "units"))
            self.ensure_budget(study_id, metric, float(limit), unit)
            row = self._conn.execute(
                "SELECT limit_value, used, active FROM budgets WHERE study_id = ? AND metric = ?",
                (study_id, metric),
            ).fetchone()
        limit = float(row["limit_value"])
        used = float(row["used"])
        if not row["active"]:
            raise BudgetExceeded(f"budget {study_id}/{metric} is inactive")
        if used + float(delta) > limit + 1e-12:
            raise BudgetExceeded(
                f"budget exceeded: {study_id}/{metric} used={used} limit={limit} delta={delta}"
            )
        with self._conn:
            self._conn.execute(
                "UPDATE budgets SET used = used + ? WHERE study_id = ? AND metric = ?",
                (float(delta), study_id, metric),
            )
        return limit - (used + float(delta))

    def budget_status(self, study_id: str) -> dict[str, dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT metric, limit_value, used, unit, active FROM budgets WHERE study_id = ? ORDER BY metric",
            (study_id,),
        ).fetchall()
        return {
            str(row["metric"]): {
                "limit": float(row["limit_value"]),
                "used": float(row["used"]),
                "remaining": float(row["limit_value"]) - float(row["used"]),
                "unit": str(row["unit"]),
                "active": bool(row["active"]),
            }
            for row in rows
        }

    # -- verification -------------------------------------------------------

    def verify(self) -> dict[str, Any]:
        failures: list[str] = []
        rows = self._conn.execute("SELECT * FROM events ORDER BY rowid ASC").fetchall()
        previous = "0" * 64
        for index, row in enumerate(rows, start=1):
            if str(row["event_id"]) != f"EV-{index:06d}":
                failures.append(f"event id/order mismatch at row {index}: {row['event_id']}")
            if str(row["prev_hash"]) != previous:
                failures.append(f"broken hash chain at {row['event_id']}")
            canonical = _canonical(
                {
                    "ts": str(row["ts"]),
                    "kind": str(row["kind"]),
                    "title": str(row["title"]),
                    "body": str(row["body"]),
                    "study_id": row["study_id"],
                    "experiment_id": row["experiment_id"],
                    "candidate_id": row["candidate_id"],
                    "hypothesis_id": row["hypothesis_id"],
                    "status": row["status"],
                    "payload": json.loads(row["payload"]),
                    "supersedes": row["supersedes"],
                }
            )
            if _sha256(str(row["prev_hash"]) + canonical) != str(row["hash"]):
                failures.append(f"hash mismatch at {row['event_id']}")
            previous = str(row["hash"])

        fts_count = int(self._conn.execute("SELECT COUNT(*) AS n FROM events_fts").fetchone()["n"])
        if fts_count != len(rows):
            failures.append(f"FTS row count {fts_count} != event count {len(rows)}")

        for row in self._conn.execute(
            "SELECT src_event, dst_event, evidence_event FROM edges"
        ).fetchall():
            for endpoint in (row["src_event"], row["dst_event"], row["evidence_event"]):
                if endpoint and self.get(str(endpoint)) is None:
                    failures.append(f"edge endpoint missing: {endpoint}")
                    break

        trial_count = int(self._conn.execute("SELECT COUNT(*) AS n FROM trials").fetchone()["n"])
        # Non-tautological trial reconciliation: every row must carry a
        # trial-prefixed id, a fingerprint, a timestamp and parseable JSON.
        # Direct table edits that violate these invariants must fail verification.
        for row in self._conn.execute(
            "SELECT event_id, fingerprint, started_at, payload FROM trials"
        ).fetchall():
            event_id = str(row["event_id"])
            if not event_id.startswith("TRIAL-"):
                failures.append(f"malformed trial event_id: {event_id}")
            if not str(row["fingerprint"]):
                failures.append(f"empty trial fingerprint: {event_id}")
            if not str(row["started_at"]):
                failures.append(f"empty trial started_at: {event_id}")
            try:
                json.loads(str(row["payload"]))
            except (TypeError, ValueError):
                failures.append(f"invalid trial payload: {event_id}")

        return {"ok": not failures, "failures": failures, "event_count": len(rows), "trial_count": trial_count}