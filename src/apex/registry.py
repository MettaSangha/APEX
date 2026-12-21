"""Append-only experiment and run registry.

The registry is intentionally boring and local: SQLite plus canonical JSON. A
run record captures the exact configuration, dataset provenance, code version,
metrics, and attempt number. Records are never updated in place; a new attempt
gets a new run id. Promotion is a separate, explicit, approved action.

Promotion trust boundary: a promotion-eligible status (VALIDATED and peers)
can only be recorded with linked validation evidence — a passing validation
record naming a validator, a timestamp, and the run id of an existing
COMPLETED run in the same experiment — and promotion re-verifies that linkage
and requires an approver distinct from whoever recorded the run. Evidence
linkage and separation of duties are enforced by this code. Approver and
validator identities are attested strings, not authentication: a local
registry cannot authenticate a human, and this module does not claim to.
Likewise, code enforces that the evidence run exists, is COMPLETED, belongs
to the same experiment, and matches any recorded hash pin; whether that run
semantically validates this one remains a human attestation.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import sqlite3
import subprocess
import uuid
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


#: Every run status the registry will record. Anything else is refused so a
#: typo or invented status cannot enter the lifecycle record.
RUN_STATUSES = frozenset(
    {"COMPLETED", "FAILED", "REJECTED", "VALIDATED", "PROMOTABLE", "READY_FOR_PROMOTION"}
)

#: Statuses that may be promoted. Recording one requires linked validation
#: evidence (see ExperimentRegistry._validate_validation_evidence).
PROMOTION_ELIGIBLE_STATUSES = frozenset({"VALIDATED", "PROMOTABLE", "READY_FOR_PROMOTION"})

_VALIDATION_PASS_STATUSES = frozenset({"PASS", "PASSED", "OK"})

_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff"), None)


def _identity_key(value: str) -> str:
    """Normalize an attested identity for separation-of-duties comparison.

    Separation enforces distinct strings, not distinct humans (see module
    docstring); normalization just removes the cheapest disguises.
    """
    return value.translate(_ZERO_WIDTH).strip().casefold()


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
    recorded_by: str | None = None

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
            "recorded_by": self.recorded_by,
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

    def __init__(
        self,
        path: str | os.PathLike[str] = "data/apex_registry.sqlite3",
        *,
        read_only: bool = False,
        immutable: bool | None = None,
    ) -> None:
        """Open the registry.

        With ``read_only=True`` the database is opened through a SQLite
        ``mode=ro`` URI: no parent directory, database, schema, WAL, or
        journal state is created, and a missing registry raises
        :class:`RegistryError` instead of being created. This is the only
        mode read paths (e.g. the local API) may use.

        ``immutable`` only applies with ``read_only=True``. Plain
        ``mode=ro`` on a WAL database still creates ``-shm``/``-wal``
        sidecar files, while ``immutable=1`` creates nothing but ignores
        any hot WAL/journal, so it is only safe when no sidecar holds
        uncheckpointed data. The default (``None``) therefore selects
        ``immutable=1`` exactly when no non-empty ``-wal``/``-journal``
        sidecar exists, and falls back to WAL-aware ``mode=ro`` otherwise.
        Pass ``immutable=False`` to force the WAL-aware open (used to
        re-read consistently if a writer raced an immutable read).

        Residual (L1), precisely: the ``immutable=1`` open creates
        nothing. The WAL-aware ``mode=ro`` open never modifies database
        or WAL bytes (or mtimes), but SQLite may create or recreate the
        ``-shm`` sidecar beside the registry file — observed as a
        persistent 32768-byte ``-shm`` when a hot WAL had none
        (crash-copy state) — and beside a stray empty ``-journal`` it
        may also create an empty ``-wal``. So a read in hot-sidecar
        states is data-read-only, not filesystem-pure, and may fail
        where the registry directory is not writable.

        The path is resolved once before the sidecar check (M1): the
        check, the open, and any sidecar SQLite creates all refer to
        the resolved target, never to a symlink pointing at it —
        checking beside the link would miss the target's hot WAL,
        select ``immutable=1``, and silently serve stale data.

        ``read_only`` and ``immutable`` must be real ``bool``\\ s (or
        ``None`` for ``immutable``): a truthy string such as
        ``"false"`` raises :class:`RegistryError` rather than being
        coerced, in either direction.
        """
        if not isinstance(read_only, bool):
            raise RegistryError(f"read_only must be a bool, got {read_only!r}")
        if immutable is not None and not isinstance(immutable, bool):
            raise RegistryError(f"immutable must be a bool or None, got {immutable!r}")
        self.path = Path(path)
        self.read_only = read_only
        self.opened_immutable = False
        if immutable is not None and not read_only:
            raise RegistryError("immutable is only meaningful with read_only=True")
        if read_only:
            if str(self.path) == ":memory:":
                raise RegistryError("read_only registry requires an existing file path")
            if not self.path.is_file():
                raise RegistryError(f"registry does not exist: {self.path}")
            resolved = self.path.resolve()
            if immutable is None:
                wal = Path(f"{resolved}-wal")
                journal = Path(f"{resolved}-journal")
                hot_sidecar = (wal.is_file() and wal.stat().st_size > 0) or journal.exists()
                immutable = not hot_sidecar
            self.opened_immutable = immutable
            from urllib.parse import quote

            uri = f"file:{quote(str(resolved))}?mode=ro"
            if self.opened_immutable:
                uri += "&immutable=1"
            self._conn = sqlite3.connect(uri, uri=True)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA query_only = ON")
            return
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if str(self.path) != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self._create_schema()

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
                identity_hash TEXT NOT NULL,
                recorded_by TEXT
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
        # Migration: registries created before recorded_by existed gain the
        # column with NULLs. Legacy rows keep recorded_by NULL and therefore
        # cannot be promoted (fail closed) until re-recorded with provenance.
        columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(runs)").fetchall()
        }
        if "recorded_by" not in columns:
            self._conn.execute("ALTER TABLE runs ADD COLUMN recorded_by TEXT")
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
        except sqlite3.OperationalError as exc:
            # N4: a write through a read-only registry is a RegistryError,
            # not a raw sqlite3 error (record_run/promote already wrap
            # their write paths the same way). No mutation has occurred.
            self._conn.rollback()
            if self.read_only:
                raise RegistryError(
                    f"registry is read-only; cannot create experiment: {exc}"
                ) from exc
            raise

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
        recorded_by: str | None = None,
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
        if not isinstance(experiment_id, str) or not experiment_id.strip():
            raise RegistryError("experiment_id must be a non-empty string")
        if run_id is not None and (not isinstance(run_id, str) or not run_id.strip()):
            raise RegistryError("run_id must be a non-empty string when provided")
        if parent_run_id is not None and (
            not isinstance(parent_run_id, str) or not parent_run_id.strip()
        ):
            raise RegistryError("parent_run_id must be a non-empty string when provided")
        if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
            raise RegistryError("seed must be an integer when provided")
        if not isinstance(status, str) or status.strip().upper() not in RUN_STATUSES:
            raise RegistryError(
                f"unknown run status {status!r}; expected one of {sorted(RUN_STATUSES)}"
            )
        status = status.strip().upper()
        if recorded_by is not None:
            if not isinstance(recorded_by, str):
                raise RegistryError("recorded_by must be a string")
            recorded_by = recorded_by.strip() or None
        experiment = self.get_experiment(experiment_id)
        experiment_id = str(experiment["id"])

        config_dict = _jsonable(dict(config))
        metrics_dict = _validate_metrics(metrics)
        if status in PROMOTION_ELIGIBLE_STATUSES:
            # A promotion-eligible status is a claim of independent
            # validation. It is refused unless the claim carries linked,
            # verifiable evidence and a recorder identity (A6).
            if recorded_by is None:
                raise RegistryError(
                    f"status {status} requires recorded_by: who recorded this "
                    "validated run must be named so promotion can enforce "
                    "separation from the approver"
                )
            self._validate_validation_evidence(
                metrics_dict,
                experiment_id=experiment_id,
                own_run_id=run_id,
                recorded_by=recorded_by,
            )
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

        try:
            self._insert_run(
                run_id=run_id,
                experiment_id=experiment_id,
                created_at=created_at,
                status=status,
                config_dict=config_dict,
                config_hash=config_hash,
                dataset_dict=dataset_dict,
                dataset_fingerprint=dataset_fingerprint,
                code_version=code_version,
                metrics_dict=metrics_dict,
                metrics_hash=metrics_hash,
                notes=notes,
                seed=seed,
                parent_run_id=parent_run_id,
                attempt=attempt,
                identity_hash=identity_hash,
                recorded_by=recorded_by,
            )
        except sqlite3.Error as exc:
            self._conn.rollback()
            raise RegistryError(f"run could not be recorded: {exc}") from exc
        return run_id

    def _insert_run(
        self,
        *,
        run_id: str,
        experiment_id: str,
        created_at: str | None,
        status: str,
        config_dict: dict[str, Any],
        config_hash: str,
        dataset_dict: dict[str, Any],
        dataset_fingerprint: str,
        code_version: str,
        metrics_dict: dict[str, Any],
        metrics_hash: str,
        notes: str,
        seed: int | None,
        parent_run_id: str | None,
        attempt: int,
        identity_hash: str,
        recorded_by: str | None,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO runs(
                run_id, experiment_id, created_at, status, config_json,
                config_hash, dataset_json, dataset_fingerprint, code_version,
                metrics_json, metrics_hash, notes, seed, parent_run_id,
                attempt, identity_hash, recorded_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                experiment_id,
                created_at or utcnow(),
                status,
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
                recorded_by,
            ),
        )
        self._conn.execute(
            "INSERT INTO events(run_id, event, payload_json, created_at) "
            "VALUES (?, 'run_recorded', ?, ?)",
            (
                run_id,
                _canonical(
                    {"status": status, "attempt": attempt, "recorded_by": recorded_by}
                ),
                utcnow(),
            ),
        )
        self._conn.commit()

    def _validate_validation_evidence(
        self,
        metrics: Mapping[str, Any],
        *,
        experiment_id: str,
        own_run_id: str | None,
        recorded_by: str | None = None,
    ) -> dict[str, Any]:
        """Verify linked validation evidence or raise RegistryError.

        The evidence must be a mapping in metrics["validation"] with a
        passing status, a named validator, a timestamp, and evidence_ref
        pointing at an existing COMPLETED run in the same experiment.
        Absent or malformed evidence fails closed; it is never skipped.
        """
        validation = metrics.get("validation")
        if not isinstance(validation, Mapping):
            raise RegistryError(
                "promotion-eligible status requires metrics['validation'] to be "
                "a mapping with status, validator, evidence_ref, validated_at"
            )
        status = validation.get("status")
        if not isinstance(status, str) or status.strip().upper() not in _VALIDATION_PASS_STATUSES:
            raise RegistryError(
                f"validation status {status!r} is not a passing result "
                f"(expected one of {sorted(_VALIDATION_PASS_STATUSES)})"
            )
        validator = validation.get("validator")
        if not isinstance(validator, str) or not validator.strip():
            raise RegistryError("validation evidence requires a named validator")
        if recorded_by is not None and _identity_key(validator) == _identity_key(recorded_by):
            raise RegistryError(
                "validator must differ from recorded_by: self-validation is "
                "not independent validation"
            )
        validated_at = validation.get("validated_at")
        if not isinstance(validated_at, str) or not validated_at.strip():
            raise RegistryError("validation evidence requires validated_at")
        try:
            parsed_at = datetime.fromisoformat(
                validated_at.strip().replace("Z", "+00:00")
            )
        except ValueError as exc:
            raise RegistryError(
                f"validated_at {validated_at!r} is not an ISO-8601 timestamp"
            ) from exc
        if parsed_at.tzinfo is None or parsed_at.utcoffset() is None:
            raise RegistryError("validated_at must include a timezone (use Z or +00:00)")
        evidence_ref = validation.get("evidence_ref")
        if not isinstance(evidence_ref, str) or not evidence_ref.strip():
            raise RegistryError(
                "validation evidence requires evidence_ref: the run_id of the "
                "COMPLETED run that constitutes the validation evidence"
            )
        evidence_ref = evidence_ref.strip()
        if own_run_id is not None and evidence_ref == str(own_run_id).strip():
            raise RegistryError("validation evidence cannot reference the run itself")
        row = self._conn.execute(
            "SELECT experiment_id, status, metrics_hash FROM runs WHERE run_id = ?",
            (evidence_ref,),
        ).fetchone()
        if row is None:
            raise RegistryError(
                f"validation evidence_ref {evidence_ref!r} does not exist in this registry"
            )
        if str(row["experiment_id"]) != experiment_id:
            raise RegistryError(
                "validation evidence_ref belongs to a different experiment; "
                "evidence must validate this experiment's run"
            )
        if str(row["status"]) != "COMPLETED":
            raise RegistryError(
                f"validation evidence run status is {row['status']!r}, not COMPLETED"
            )
        pinned = validation.get("evidence_metrics_hash")
        if pinned is not None and str(pinned) != str(row["metrics_hash"]):
            raise RegistryError(
                "validation evidence_metrics_hash does not match the evidence run"
            )
        return dict(validation)

    def get_run(self, run_id: str) -> RunRecord:
        if not isinstance(run_id, str) or not run_id.strip():
            raise RegistryError("run_id must be a non-empty string")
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
            recorded_by=row["recorded_by"] if "recorded_by" in row.keys() else None,
        )

    def list_runs(
        self,
        experiment_id: str | None = None,
        *,
        experiment_name: str | None = None,
        status: str | None = None,
        limit: int | None = None,
    ) -> list[RunRecord]:
        for name, value in (
            ("experiment_id", experiment_id),
            ("experiment_name", experiment_name),
            ("status", status),
        ):
            if value is not None and not isinstance(value, str):
                raise RegistryError(f"{name} must be a string when provided")
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int)):
            raise RegistryError("limit must be an integer when provided")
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
            recorded_by=row["recorded_by"] if "recorded_by" in row.keys() else None,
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

        def _normalized(run: RunRecord) -> str:
            # Pre-A6 registries stored status strings verbatim, so legacy
            # rows may carry lowercase/whitespace variants. Pool decisions
            # must hold against realistic legacy data, not only canonical
            # statuses.
            return str(run.status).strip().upper()

        if status is None:
            # "Best" must never be a failed or rejected attempt (coverage
            # tombstones are recorded REJECTED, T7). They enter the pool
            # only when that status is explicitly requested.
            runs = [
                run for run in runs if _normalized(run) not in {"REJECTED", "FAILED"}
            ]
        # Legacy registries can contain self-declared VALIDATED rows from
        # before evidence linkage was enforced. In any selection pool that
        # includes promotion-eligible statuses (the default, or status=None
        # for all), such rows count only if their evidence verifies and
        # their recorder is named, exactly as at promotion time.
        verified = []
        for run in runs:
            if _normalized(run) not in PROMOTION_ELIGIBLE_STATUSES:
                verified.append(run)
                continue
            if not run.recorded_by or not run.recorded_by.strip():
                continue
            try:
                self._validate_validation_evidence(
                    run.metrics,
                    experiment_id=run.experiment_id,
                    own_run_id=run.run_id,
                    recorded_by=run.recorded_by,
                )
            except RegistryError:
                continue
            verified.append(run)
        runs = verified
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
    ) -> Promotion:
        """Promote a validated run. There is no validation bypass.

        Enforcement: the run must carry a promotion-eligible status, its
        linked validation evidence is re-verified against current registry
        state, and the approver must differ from whoever recorded the run.
        Attestation: approved_by/approval_ref are recorded claims, not
        authenticated identity (see module docstring).
        """
        if not isinstance(run_id, str) or not run_id.strip():
            raise InvalidPromotion("run_id must be a non-empty string")
        if not isinstance(approved_by, str) or not approved_by.strip():
            raise InvalidPromotion("approved_by is required")
        if not isinstance(approval_ref, str) or not approval_ref.strip():
            raise InvalidPromotion("approval_ref is required")
        run = self.get_run(run_id)
        if run.status not in PROMOTION_ELIGIBLE_STATUSES:
            raise InvalidPromotion(
                f"run status {run.status!r} is not promotion-eligible; record the run "
                "as VALIDATED only after independent validation with linked evidence"
            )
        try:
            validation = self._validate_validation_evidence(
                run.metrics,
                experiment_id=run.experiment_id,
                own_run_id=run.run_id,
                recorded_by=run.recorded_by,
            )
        except RegistryError as exc:
            raise InvalidPromotion(
                f"run validation evidence does not verify: {exc}"
            ) from exc
        if _identity_key(str(validation.get("validator", ""))) == _identity_key(approved_by):
            raise InvalidPromotion(
                "validator must differ from approved_by: the approver cannot "
                "also be the validator"
            )
        if not run.recorded_by or not run.recorded_by.strip():
            raise InvalidPromotion(
                "run has no recorded_by provenance; legacy or unattributed runs "
                "cannot be promoted — re-record with recorded_by and linked evidence"
            )
        if _identity_key(approved_by) == _identity_key(run.recorded_by):
            raise InvalidPromotion(
                "self-approval is not permitted: approved_by must differ from "
                f"recorded_by ({run.recorded_by!r})"
            )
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
        try:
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
        except sqlite3.Error as exc:
            self._conn.rollback()
            raise InvalidPromotion(f"promotion could not be recorded: {exc}") from exc
        return promotion

    def is_promoted(self, run_id: str) -> bool:
        if not isinstance(run_id, str) or not run_id.strip():
            raise RegistryError("run_id must be a non-empty string")
        return (
            self._conn.execute(
                "SELECT 1 FROM promotions WHERE run_id = ?", (run_id,)
            ).fetchone()
            is not None
        )

    def promotion(self, run_id: str) -> Promotion | None:
        if not isinstance(run_id, str) or not run_id.strip():
            raise RegistryError("run_id must be a non-empty string")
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