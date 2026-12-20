"""Append-only experiment and run registry.

The registry is intentionally boring and local: SQLite plus canonical JSON. A
run record captures the exact configuration, dataset provenance, code version,
metrics, and attempt number. Records are never updated in place; a new attempt
gets a new run id. Promotion is a separate, explicit, approved action.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import sqlite3
import subprocess
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


class RegistryError(RuntimeError):
    """Base class for registry failures."""


class ExperimentExists(RegistryError):
    """Raised when an experiment with that name already exists."""


class ExperimentNotFound(RegistryError):
    """Raised when an experiment does not exist."""


class RunNotFound(RegistryError):
    """Raised when a run does not exist."""


class RunAlreadyExists(RegistryError):
    """Raised when an explicit run id already exists."""


class InvalidPromotion(RegistryError):
    """Raised when a promotion violates the registry's explicit rules."""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _json_default(value: Any) -> Any:
    if isinstance(value, (Path,)):
        return str(value)
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=str)
    if hasattr(value, "tolist"):
        try:
            return value.tolist()
        except Exception:
            pass
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    return str(value)


def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=_json_default,
        allow_nan=False,
    )


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def detect_code_version() -> str:
    """Return a human/code traceable version string.

    ``APEX_CODE_VERSION`` wins for packaging or CI builds. Otherwise the package
    version is used and, when this checkout is a git repository, the short commit
    is appended so a run can be traced to a source revision.
    """

    override = os.environ.get("APEX_CODE_VERSION")
    if override:
        return override
    try:
        from .version import __version__

        version = str(__version__)
    except Exception:
        version = "unknown"
    repo = Path(__file__).resolve().parent.parent.parent
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--short=8", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if proc.returncode == 0:
            commit = proc.stdout.strip()
            if commit:
                return f"{version}+{commit}"
    except (OSError, subprocess.SubprocessError):
        pass
    return version


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return _json_default(value)


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    experiment_id: str
    experiment_name: str
    created_at: str
    status: str
    config: dict[str, Any]
    config_hash: str
    dataset: dict[str, Any]
    dataset_fingerprint: str
    code_version: str
    metrics: dict[str, Any]
    metrics_hash: str
    notes: str
    seed: int | None
    parent_run_id: str | None
    attempt: int
    identity_hash: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "experiment_id": self.experiment_id,
            "experiment_name": self.experiment_name,
            "created_at": self.created_at,
            "status": self.status,
            "config": self.config,
            "config_hash": self.config_hash,
            "dataset": self.dataset,
            "dataset_fingerprint": self.dataset_fingerprint,
            "code_version": self.code_version,
            "metrics": self.metrics,
            "metrics_hash": self.metrics_hash,
            "notes": self.notes,
            "seed": self.seed,
            "parent_run_id": self.parent_run_id,
            "attempt": self.attempt,
            "identity_hash": self.identity_hash,
        }

    def __getitem__(self, key: str) -> Any:
        return self.to_dict()[key]


@dataclass(frozen=True)
class Promotion:
    run_id: str
    approved_by: str
    approval_ref: str
    reason: str
    created_at: str


def _normalize_dataset(value: Any) -> tuple[dict[str, Any], str]:
    provenance = None
    if hasattr(value, "provenance"):
        provenance = value.provenance
    elif hasattr(value, "to_provenance"):
        provenance = value.to_provenance()
    elif isinstance(value, Mapping):
        provenance = value

    if provenance is None:
        raise RegistryError("dataset provenance must include a panel mapping or Panel.provenance")
    if hasattr(provenance, "to_dict"):
        provenance = provenance.to_dict()
    if not isinstance(provenance, Mapping):
        raise RegistryError("dataset provenance must be a mapping")

    dataset = _jsonable(dict(provenance))
    fingerprint = str(dataset.get("fingerprint") or "").strip()
    if not fingerprint:
        fingerprint = _sha256(
            _canonical(
                {
                    key: dataset.get(key)
                    for key in (
                        "source",
                        "symbols",
                        "timeframe",
                        "start_ms",
                        "end_ms",
                        "rows",
                        "alignment",
                    )
                }
            )
        )
        dataset["fingerprint"] = fingerprint
    return dataset, fingerprint


def _validate_metrics(metrics: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(metrics, Mapping):
        raise RegistryError("metrics must be a mapping")
    result = _jsonable(dict(metrics))
    try:
        _canonical(result)
    except (TypeError, ValueError) as exc:
        raise RegistryError(f"metrics are not JSON serializable: {exc}") from exc
    return result


class ExperimentRegistry:
    """SQLite-backed experiment registry with append-only run records."""

    def __init__(self, path: str | os.PathLike[str] = "data/apex_registry.sqlite3") -> None:
        self.path = Path(path)
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if str(self.path) != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self._create_schema()

    @classmethod
    @contextmanager
    def open_readonly(cls, path: str | os.PathLike[str]):
        """Open an existing registry read-only without creating it or changing its journal mode.

        A clean registry is opened with SQLite's immutable mode. A complete
        WAL/SHM pair is opened read-only so committed WAL data remains visible.
        An incomplete pair is rejected instead of allowing SQLite to create a
        missing sidecar file. The schema is never created or modified.
        """
        registry_path = Path(path)
        if str(registry_path) == ":memory:":
            raise RegistryError("in-memory registry has no read-only file form")
        if not registry_path.exists():
            raise RegistryError(f"registry not found: {registry_path}")

        wal_path = Path(str(registry_path) + "-wal")
        shm_path = Path(str(registry_path) + "-shm")
        wal_exists = wal_path.is_file()
        shm_exists = shm_path.is_file()
        if wal_exists and shm_exists:
            uri = registry_path.resolve().as_uri() + "?mode=ro"
        elif not wal_exists and not shm_exists:
            uri = registry_path.resolve().as_uri() + "?mode=ro&immutable=1"
        else:
            raise RegistryError(
                "registry has an incomplete WAL/SHM pair; refusing read-only access"
            )

        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        try:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            if not {"runs", "experiments"}.issubset(tables):
                raise RegistryError(f"registry schema not found: {registry_path}")
            registry = cls.__new__(cls)
            registry.path = registry_path
            registry._conn = conn
            yield registry
        finally:
            conn.close()

    def _create_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS experiments (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL DEFAULT '',
                owner TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL,
                config_json TEXT NOT NULL,
                config_hash TEXT NOT NULL,
                dataset_json TEXT NOT NULL,
                dataset_fingerprint TEXT NOT NULL,
                code_version TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                metrics_hash TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                seed INTEGER,
                parent_run_id TEXT REFERENCES runs(run_id),
                attempt INTEGER NOT NULL,
                identity_hash TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_runs_experiment
                ON runs(experiment_id, created_at, attempt);
            CREATE INDEX IF NOT EXISTS idx_runs_identity
                ON runs(identity_hash, attempt);

            CREATE TABLE IF NOT EXISTS promotions (
                run_id TEXT PRIMARY KEY REFERENCES runs(run_id) ON DELETE CASCADE,
                approved_by TEXT NOT NULL,
                approval_ref TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT REFERENCES runs(run_id) ON DELETE CASCADE,
                event TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "ExperimentRegistry":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Experiments
    # ------------------------------------------------------------------
    def create_experiment(
        self,
        name: str,
        description: str = "",
        owner: str = "",
    ) -> str:
        if not name or not name.strip():
            raise RegistryError("experiment name must be non-empty")
        try:
            experiment_id = str(uuid.uuid4())
            self._conn.execute(
                "INSERT INTO experiments(id, name, description, owner, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (experiment_id, name.strip(), description, owner, utcnow()),
            )
            self._conn.commit()
            return experiment_id
        except sqlite3.IntegrityError as exc:
            raise ExperimentExists(f"experiment already exists: {name}") from exc

    def ensure_experiment(
        self,
        name: str,
        description: str = "",
        owner: str = "",
    ) -> str:
        row = self._conn.execute(
            "SELECT id FROM experiments WHERE name = ?", (name.strip(),)
        ).fetchone()
        if row is not None:
            return str(row["id"])
        return self.create_experiment(name, description=description, owner=owner)

    def experiment_id(self, name: str) -> str:
        row = self._conn.execute(
            "SELECT id FROM experiments WHERE name = ?", (name.strip(),)
        ).fetchone()
        if row is None:
            raise ExperimentNotFound(f"unknown experiment: {name}")
        return str(row["id"])

    def get_experiment(self, name_or_id: str) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT * FROM experiments WHERE id = ? OR name = ?",
            (name_or_id, name_or_id),
        ).fetchone()
        if row is None:
            raise ExperimentNotFound(f"unknown experiment: {name_or_id}")
        return dict(row)

    # ------------------------------------------------------------------
    # Runs
    # ------------------------------------------------------------------
    def record_run(
        self,
        experiment_id: str,
        *,
        config: Mapping[str, Any],
        metrics: Mapping[str, Any],
        dataset: Any,
        status: str = "COMPLETED",
        notes: str = "",
        code_version: str | None = None,
        seed: int | None = None,
        parent_run_id: str | None = None,
        run_id: str | None = None,
        created_at: str | None = None,
    ) -> str:
        """Record an immutable run and return its run id.

        If ``run_id`` is omitted, the id is derived from the experiment,
        canonical configuration hash, dataset fingerprint, code version, seed,
        parent run, and the next attempt number. Repeating the same record
        therefore creates a new immutable attempt rather than overwriting the
        prior one. An explicit ``run_id`` that already exists is rejected.
        """

        if not isinstance(config, Mapping):
            raise RegistryError("config must be a mapping")
        if run_id is not None and not str(run_id).strip():
            raise RegistryError("run_id must be non-empty when provided")
        experiment = self.get_experiment(experiment_id)
        experiment_id = str(experiment["id"])

        config_dict = _jsonable(dict(config))
        metrics_dict = _validate_metrics(metrics)
        dataset_dict, dataset_fingerprint = _normalize_dataset(dataset)
        code_version = str(code_version or detect_code_version())

        config_hash = _sha256(_canonical(config_dict))
        metrics_hash = _sha256(_canonical(metrics_dict))
        identity = {
            "experiment_id": experiment_id,
            "config_hash": config_hash,
            "dataset_fingerprint": dataset_fingerprint,
            "code_version": code_version,
            "seed": seed,
            "parent_run_id": parent_run_id,
        }
        identity_hash = _sha256(_canonical(identity))
        if run_id is None:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(attempt), 0) AS attempt FROM runs WHERE identity_hash = ?",
                (identity_hash,),
            ).fetchone()
            attempt = int(row["attempt"]) + 1
            run_id = _sha256(_canonical({**identity, "attempt": attempt}))
        else:
            run_id = str(run_id)
            existing = self._conn.execute(
                "SELECT run_id FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if existing is not None:
                raise RunAlreadyExists(f"run already exists: {run_id}")
            row = self._conn.execute(
                "SELECT COALESCE(MAX(attempt), 0) AS attempt FROM runs WHERE identity_hash = ?",
                (identity_hash,),
            ).fetchone()
            attempt = int(row["attempt"]) + 1

        self._conn.execute(
            """
            INSERT INTO runs(
                run_id, experiment_id, created_at, status, config_json,
                config_hash, dataset_json, dataset_fingerprint, code_version,
                metrics_json, metrics_hash, notes, seed, parent_run_id,
                attempt, identity_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                experiment_id,
                created_at or utcnow(),
                str(status),
                _canonical(config_dict),
                config_hash,
                _canonical(dataset_dict),
                dataset_fingerprint,
                code_version,
                _canonical(metrics_dict),
                metrics_hash,
                str(notes),
                seed,
                parent_run_id,
                attempt,
                identity_hash,
            ),
        )
        self._conn.execute(
            "INSERT INTO events(run_id, event, payload_json, created_at) "
            "VALUES (?, 'run_recorded', ?, ?)",
            (run_id, _canonical({"status": str(status), "attempt": attempt}), utcnow()),
        )
        self._conn.commit()
        return run_id

    def get_run(self, run_id: str) -> RunRecord:
        row = self._conn.execute(
            "SELECT * FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if row is None:
            raise RunNotFound(f"unknown run: {run_id}")
        experiment = self._conn.execute(
            "SELECT name FROM experiments WHERE id = ?", (row["experiment_id"],)
        ).fetchone()
        return RunRecord(
            run_id=row["run_id"],
            experiment_id=row["experiment_id"],
            experiment_name=str(experiment["name"]) if experiment else "",
            created_at=row["created_at"],
            status=row["status"],
            config=json.loads(row["config_json"]),
            config_hash=row["config_hash"],
            dataset=json.loads(row["dataset_json"]),
            dataset_fingerprint=row["dataset_fingerprint"],
            code_version=row["code_version"],
            metrics=json.loads(row["metrics_json"]),
            metrics_hash=row["metrics_hash"],
            notes=row["notes"],
            seed=row["seed"],
            parent_run_id=row["parent_run_id"],
            attempt=int(row["attempt"]),
            identity_hash=row["identity_hash"],
        )

    def list_runs(
        self,
        experiment_id: str | None = None,
        *,
        experiment_name: str | None = None,
        status: str | None = None,
        limit: int | None = None,
    ) -> list[RunRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if experiment_id is not None:
            clauses.append("r.experiment_id = ?")
            params.append(experiment_id)
        if experiment_name is not None:
            clauses.append("e.name = ?")
            params.append(experiment_name)
        if status is not None:
            clauses.append("r.status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order = "ORDER BY r.created_at, r.attempt"
        if limit is not None:
            order += " LIMIT ?"
            params.append(int(limit))
        rows = self._conn.execute(
            f"SELECT r.* FROM runs r JOIN experiments e ON e.id = r.experiment_id {where} {order}",
            params,
        ).fetchall()
        return [self._row_to_run(row) for row in rows]

    def _row_to_run(self, row: sqlite3.Row) -> RunRecord:
        experiment = self._conn.execute(
            "SELECT name FROM experiments WHERE id = ?", (row["experiment_id"],)
        ).fetchone()
        return RunRecord(
            run_id=row["run_id"],
            experiment_id=row["experiment_id"],
            experiment_name=str(experiment["name"]) if experiment else "",
            created_at=row["created_at"],
            status=row["status"],
            config=json.loads(row["config_json"]),
            config_hash=row["config_hash"],
            dataset=json.loads(row["dataset_json"]),
            dataset_fingerprint=row["dataset_fingerprint"],
            code_version=row["code_version"],
            metrics=json.loads(row["metrics_json"]),
            metrics_hash=row["metrics_hash"],
            notes=row["notes"],
            seed=row["seed"],
            parent_run_id=row["parent_run_id"],
            attempt=int(row["attempt"]),
            identity_hash=row["identity_hash"],
        )

    # ------------------------------------------------------------------
    # Comparison and promotion
    # ------------------------------------------------------------------
    def compare(self, run_ids: Sequence[str]) -> list[dict[str, Any]]:
        if not run_ids:
            return []
        runs = [self.get_run(run_id) for run_id in run_ids]
        runs.sort(key=lambda run: run.created_at)
        return [run.to_dict() for run in runs]

    def best_run(
        self,
        experiment_id: str,
        *,
        metric: str = "sharpe",
        maximize: bool = True,
        status: str | None = "VALIDATED",
    ) -> RunRecord | None:
        runs = self.list_runs(experiment_id, status=status)
        if not runs:
            return None

        def value(run: RunRecord) -> float:
            try:
                return float(run.metrics.get(metric, run.metrics.get(metric.split(".")[0], 0.0)))
            except (TypeError, ValueError):
                return float("-inf") if maximize else float("inf")

        return max(runs, key=value) if maximize else min(runs, key=value)

    def promote(
        self,
        run_id: str,
        *,
        approved_by: str,
        approval_ref: str,
        reason: str = "",
        require_validation: bool = True,
    ) -> Promotion:
        if not approved_by or not str(approved_by).strip():
            raise InvalidPromotion("approved_by is required")
        if not approval_ref or not str(approval_ref).strip():
            raise InvalidPromotion("approval_ref is required")
        run = self.get_run(run_id)
        if require_validation and run.status not in {"VALIDATED", "PROMOTABLE", "READY_FOR_PROMOTION"}:
            raise InvalidPromotion(
                f"run status {run.status!r} is not promotion-eligible; record the run "
                "as VALIDATED only after independent validation"
            )
        if require_validation:
            validation = run.metrics.get("validation")
            if isinstance(validation, Mapping) and str(validation.get("status", "")).upper() not in {
                "PASS",
                "PASSED",
                "OK",
            }:
                raise InvalidPromotion("run metrics do not contain a passing validation result")
        existing = self._conn.execute(
            "SELECT run_id FROM promotions WHERE run_id = ?", (run_id,)
        ).fetchone()
        if existing is not None:
            raise InvalidPromotion(f"run already promoted: {run_id}")
        promotion = Promotion(
            run_id=run_id,
            approved_by=str(approved_by).strip(),
            approval_ref=str(approval_ref).strip(),
            reason=str(reason),
            created_at=utcnow(),
        )
        self._conn.execute(
            "INSERT INTO promotions(run_id, approved_by, approval_ref, reason, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                promotion.run_id,
                promotion.approved_by,
                promotion.approval_ref,
                promotion.reason,
                promotion.created_at,
            ),
        )
        self._conn.execute(
            "INSERT INTO events(run_id, event, payload_json, created_at) "
            "VALUES (?, 'promoted', ?, ?)",
            (
                run_id,
                _canonical(promotion.__dict__),
                promotion.created_at,
            ),
        )
        self._conn.commit()
        return promotion

    def is_promoted(self, run_id: str) -> bool:
        return (
            self._conn.execute(
                "SELECT 1 FROM promotions WHERE run_id = ?", (run_id,)
            ).fetchone()
            is not None
        )

    def promotion(self, run_id: str) -> Promotion | None:
        row = self._conn.execute(
            "SELECT * FROM promotions WHERE run_id = ?", (run_id,)
        ).fetchone()
        if row is None:
            return None
        return Promotion(
            run_id=row["run_id"],
            approved_by=row["approved_by"],
            approval_ref=row["approval_ref"],
            reason=row["reason"],
            created_at=row["created_at"],
        )

    def audit(self, run_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM events WHERE run_id = ? ORDER BY event_id", (run_id,)
        ).fetchall()
        return [
            {
                "event_id": row["event_id"],
                "event": row["event"],
                "payload": json.loads(row["payload_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]