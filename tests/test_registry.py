from __future__ import annotations

import pandas as pd
import pytest

from apex.backtest.panel import build_panel
from apex.registry import (
    ExperimentRegistry,
    InvalidPromotion,
    RegistryError,
    RunAlreadyExists,
    RunNotFound,
)


def _evidence_run(registry, experiment, *, sharpe=1.0):
    """A COMPLETED run that can serve as linked validation evidence."""
    return registry.record_run(
        experiment,
        config={"evidence": True},
        metrics={"sharpe": sharpe},
        dataset=_panel(),
        status="COMPLETED",
        recorded_by="validation-harness",
    )


def _validated_run(registry, experiment, evidence_ref, *, sharpe=1.0, recorded_by="alice"):
    return registry.record_run(
        experiment,
        config={"x": 1},
        metrics={
            "sharpe": sharpe,
            "validation": {
                "status": "PASS",
                "validator": "independent-validator",
                "evidence_ref": evidence_ref,
                "validated_at": "2026-12-18T00:00:00Z",
            },
        },
        dataset=_panel(),
        status="VALIDATED",
        recorded_by=recorded_by,
    )


def _panel(symbols: list[str] = ("AAA", "BBB")):
    frames = []
    for index, symbol in enumerate(symbols):
        frame = pd.DataFrame(
            {
                "timestamp": pd.date_range("2024-01-01", periods=24, freq="h"),
                "open": [100.0 + index + i for i in range(24)],
                "high": [101.0 + index + i for i in range(24)],
                "low": [99.0 + index + i for i in range(24)],
                "close": [100.5 + index + i for i in range(24)],
                "volume": [1000.0 + i for i in range(24)],
                "symbol": symbol,
                "timeframe": "1h",
                # Declared specific source: unknown/"mixed" provenance
                # fails closed at promotion gates (APEX-002).
                "source": "fixture",
            }
        )
        frames.append(frame)
    return build_panel(pd.concat(frames, ignore_index=True))


def test_registry_records_immutable_runs_and_configs(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("momentum", owner="metta")
        config = {"lookback": 20, "cost_bps": 2.0}
        dataset = _panel()

        first = registry.record_run(
            experiment,
            config=config,
            metrics={"sharpe": 1.0, "validation": {"status": "PASS"}},
            dataset=dataset,
            seed=7,
        )
        second = registry.record_run(
            experiment,
            config=config,
            metrics={"sharpe": 1.1, "validation": {"status": "PASS"}},
            dataset=dataset,
            seed=7,
        )

        assert first != second
        assert registry.get_run(first).attempt == 1
        assert registry.get_run(second).attempt == 2
        assert registry.get_run(first).metrics["sharpe"] == 1.0
        assert registry.get_run(second).metrics["sharpe"] == 1.1
        assert registry.get_run(first).config_hash == registry.get_run(second).config_hash
        assert registry.get_run(first).dataset_fingerprint == registry.get_run(second).dataset_fingerprint

        with pytest.raises(RunAlreadyExists):
            registry.record_run(
                experiment,
                run_id=first,
                config=config,
                metrics={"sharpe": 9.0},
                dataset=dataset,
            )


def test_registry_rejects_unknown_experiment_and_run(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        with pytest.raises(Exception):
            registry.record_run(
                "missing",
                config={"x": 1},
                metrics={"sharpe": 1.0},
                dataset=_panel(),
            )
        with pytest.raises(RunNotFound):
            registry.get_run("missing")


def test_registry_requires_approval_and_validation(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("validation")
        run_id = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 1.0},
            dataset=_panel(),
            status="COMPLETED",
        )
        with pytest.raises(InvalidPromotion):
            registry.promote(run_id, approved_by="metta", approval_ref="ref-1")
        evidence = _evidence_run(registry, experiment)
        validated = _validated_run(registry, experiment, evidence, recorded_by="alice")
        promoted = registry.promote(
            validated, approved_by="metta", approval_ref="ref-1", reason="checked"
        )
        assert registry.is_promoted(validated)
        assert promoted.approved_by == "metta"


def test_registry_promotion_rejects_bad_approval(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("approval")
        evidence = _evidence_run(registry, experiment)
        run_id = _validated_run(registry, experiment, evidence, recorded_by="alice")
        with pytest.raises(InvalidPromotion):
            registry.promote(run_id, approved_by="", approval_ref="ref")
        with pytest.raises(InvalidPromotion):
            registry.promote(run_id, approved_by="metta", approval_ref="")


def test_registry_compare_and_best_run(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("compare")
        evidence = _evidence_run(registry, experiment)
        ids = []
        for value in (1.0, 2.0, 3.0):
            ids.append(
                _validated_run(registry, experiment, evidence, sharpe=value)
            )
        rows = registry.compare(ids)
        assert [row["metrics"]["sharpe"] for row in rows] == [1.0, 2.0, 3.0]
        assert registry.best_run(experiment, metric="sharpe").metrics["sharpe"] == 3.0
        assert registry.best_run(experiment, metric="sharpe", maximize=False).metrics["sharpe"] == 1.0

# --- A6: promotion evidence gate ---------------------------------------------
# Self-declared validation must not promote. Each case below was reproduced
# promoting (or recording as VALIDATED) before the fix.


def test_record_run_rejects_validated_without_validation_metrics(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-no-metrics")
        with pytest.raises(RegistryError, match="validation"):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={"sharpe": 9.9},
                dataset=_panel(),
                status="VALIDATED",
                recorded_by="alice",
            )


def test_record_run_rejects_non_mapping_validation(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-string-validation")
        with pytest.raises(RegistryError, match="validation"):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={"sharpe": 9.9, "validation": "PASS-ish, honest"},
                dataset=_panel(),
                status="VALIDATED",
                recorded_by="alice",
            )


def test_record_run_rejects_validated_without_evidence_ref(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-no-ref")
        with pytest.raises(RegistryError, match="evidence_ref"):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={
                    "sharpe": 1.0,
                    "validation": {
                        "status": "PASS",
                        "validator": "someone",
                        "validated_at": "2026-12-18T00:00:00Z",
                    },
                },
                dataset=_panel(),
                status="VALIDATED",
                recorded_by="alice",
            )


def test_record_run_rejects_dangling_evidence_ref(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-dangling")
        with pytest.raises(RegistryError, match="does not exist"):
            _validated_run(registry, experiment, "no-such-run")


def test_record_run_rejects_cross_experiment_evidence(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-main")
        other = registry.ensure_experiment("a6-other")
        evidence = _evidence_run(registry, other)
        with pytest.raises(RegistryError, match="different experiment"):
            _validated_run(registry, experiment, evidence)


def test_record_run_rejects_non_completed_evidence(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-failed-evidence")
        failed = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 0.0},
            dataset=_panel(),
            status="FAILED",
            recorded_by="alice",
        )
        with pytest.raises(RegistryError, match="not COMPLETED"):
            _validated_run(registry, experiment, failed)


def test_record_run_rejects_validated_without_recorded_by(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-no-recorder")
        evidence = _evidence_run(registry, experiment)
        with pytest.raises(RegistryError, match="recorded_by"):
            _validated_run(registry, experiment, evidence, recorded_by=None)


def test_record_run_rejects_unknown_status(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-status")
        with pytest.raises(RegistryError, match="unknown run status"):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={"sharpe": 1.0},
                dataset=_panel(),
                status="TOTALLY_LEGIT",
            )


def test_promote_rejects_self_approval(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-self-approval")
        evidence = _evidence_run(registry, experiment)
        validated = _validated_run(registry, experiment, evidence, recorded_by="alice")
        with pytest.raises(InvalidPromotion, match="self-approval"):
            registry.promote(validated, approved_by="alice", approval_ref="ref")
        # Case/whitespace variants are the same approver.
        with pytest.raises(InvalidPromotion, match="self-approval"):
            registry.promote(validated, approved_by="  Alice ", approval_ref="ref")
        # A distinct approver succeeds.
        registry.promote(validated, approved_by="metta", approval_ref="ref")
        assert registry.is_promoted(validated)


def test_promote_rejects_legacy_run_without_recorded_by(tmp_path):
    """Pre-A6 rows (recorded_by NULL) cannot promote, even with evidence."""
    import sqlite3

    path = tmp_path / "registry.sqlite3"
    with ExperimentRegistry(path) as registry:
        experiment = registry.ensure_experiment("a6-legacy")
        evidence = _evidence_run(registry, experiment)
        validated = _validated_run(registry, experiment, evidence, recorded_by="alice")
    # Simulate a legacy row by clearing provenance directly.
    conn = sqlite3.connect(path)
    conn.execute("UPDATE runs SET recorded_by = NULL WHERE run_id = ?", (validated,))
    conn.commit()
    conn.close()
    with ExperimentRegistry(path) as registry:
        with pytest.raises(InvalidPromotion, match="recorded_by"):
            registry.promote(validated, approved_by="metta", approval_ref="ref")


def test_promote_reverifies_evidence_linkage(tmp_path):
    """Evidence deleted after recording must block promotion."""
    import sqlite3

    path = tmp_path / "registry.sqlite3"
    with ExperimentRegistry(path) as registry:
        experiment = registry.ensure_experiment("a6-reverify")
        evidence = _evidence_run(registry, experiment)
        validated = _validated_run(registry, experiment, evidence, recorded_by="alice")
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("DELETE FROM runs WHERE run_id = ?", (evidence,))
    conn.commit()
    conn.close()
    with ExperimentRegistry(path) as registry:
        with pytest.raises(InvalidPromotion, match="does not verify"):
            registry.promote(validated, approved_by="metta", approval_ref="ref")


def test_promote_accepts_linked_evidence_distinct_approver(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-happy")
        evidence = _evidence_run(registry, experiment)
        validated = _validated_run(registry, experiment, evidence, recorded_by="alice")
        promotion = registry.promote(
            validated, approved_by="metta", approval_ref="review-42", reason="evidence checked"
        )
        assert promotion.approved_by == "metta"
        assert registry.is_promoted(validated)
        assert registry.get_run(validated).recorded_by == "alice"
        # Double promotion is refused.
        with pytest.raises(InvalidPromotion, match="already promoted"):
            registry.promote(validated, approved_by="other", approval_ref="ref-2")


# --- A6 adversarial-review regressions ---------------------------------------


def test_best_run_excludes_legacy_self_declared_validated(tmp_path):
    """Pre-A6 self-declared VALIDATED rows must not enter the default pool."""
    import json
    import sqlite3

    path = tmp_path / "legacy.sqlite3"
    # Build an actual pre-A6 schema (no recorded_by column).
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE experiments (
            id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE,
            description TEXT NOT NULL DEFAULT '', owner TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE runs (
            run_id TEXT PRIMARY KEY,
            experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL, status TEXT NOT NULL,
            config_json TEXT NOT NULL, config_hash TEXT NOT NULL,
            dataset_json TEXT NOT NULL, dataset_fingerprint TEXT NOT NULL,
            code_version TEXT NOT NULL, metrics_json TEXT NOT NULL,
            metrics_hash TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
            seed INTEGER, parent_run_id TEXT REFERENCES runs(run_id),
            attempt INTEGER NOT NULL, identity_hash TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO experiments VALUES ('exp-1', 'legacy', '', '', '2026-01-01T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO runs VALUES ('legacy-run', 'exp-1', '2026-01-01T00:00:00Z', "
        "'VALIDATED', '{}', 'h', '{}', 'fp', 'v0', ?, 'mh', '', NULL, NULL, 1, 'ih')",
        (json.dumps({"sharpe": 9.9, "validation": {"status": "PASS"}}),),
    )
    conn.commit()
    conn.close()

    with ExperimentRegistry(path) as registry:
        # Migration added the column; the legacy row cannot promote...
        with pytest.raises(InvalidPromotion):
            registry.promote("legacy-run", approved_by="metta", approval_ref="ref")
        # ...and does not enter the best_run default (VALIDATED) pool.
        assert registry.best_run("exp-1", metric="sharpe") is None
        # A properly evidenced run does enter the pool and wins on merit.
        evidence = _evidence_run(registry, "exp-1")
        validated = _validated_run(registry, "exp-1", evidence, sharpe=1.0)
        assert registry.best_run("exp-1", metric="sharpe").run_id == validated


def test_record_run_fk_violation_is_registry_error(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-fk")
        with pytest.raises(RegistryError, match="could not be recorded"):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={"sharpe": 1.0},
                dataset=_panel(),
                parent_run_id="ghost",
            )


def test_record_run_rejects_malformed_identity_types(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-types")
        with pytest.raises(RegistryError):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={"sharpe": 1.0},
                dataset=_panel(),
                seed=[1],  # type: ignore[arg-type]
            )
        with pytest.raises(RegistryError):
            registry.record_run(
                ["x"],  # type: ignore[arg-type]
                config={"x": 1},
                metrics={"sharpe": 1.0},
                dataset=_panel(),
            )
        with pytest.raises(InvalidPromotion):
            registry.promote(["x"], approved_by="metta", approval_ref="ref")  # type: ignore[arg-type]


def test_validated_at_must_be_iso8601(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-timestamp")
        evidence = _evidence_run(registry, experiment)
        with pytest.raises(RegistryError, match="ISO-8601"):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={
                    "sharpe": 1.0,
                    "validation": {
                        "status": "PASS",
                        "validator": "independent-validator",
                        "evidence_ref": evidence,
                        "validated_at": "banana",
                    },
                },
                dataset=_panel(),
                status="VALIDATED",
                recorded_by="alice",
            )


def test_validator_must_differ_from_recorder_and_approver(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-validator-separation")
        evidence = _evidence_run(registry, experiment)
        # Self-validation: validator == recorder refused at record time.
        with pytest.raises(RegistryError, match="validator must differ"):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={
                    "sharpe": 1.0,
                    "validation": {
                        "status": "PASS",
                        "validator": "alice",
                        "evidence_ref": evidence,
                        "validated_at": "2026-12-18T00:00:00Z",
                    },
                },
                dataset=_panel(),
                status="VALIDATED",
                recorded_by="alice",
            )
        # Approver == validator refused at promotion time.
        validated = _validated_run(registry, experiment, evidence, recorded_by="alice")
        with pytest.raises(InvalidPromotion, match="validator must differ"):
            registry.promote(
                validated, approved_by="independent-validator", approval_ref="ref"
            )


def test_evidence_hash_pin_verified(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-hash-pin")
        evidence = _evidence_run(registry, experiment)
        evidence_hash = registry.get_run(evidence).metrics_hash
        base = {
            "status": "PASS",
            "validator": "independent-validator",
            "evidence_ref": evidence,
            "validated_at": "2026-12-18T00:00:00Z",
        }
        with pytest.raises(RegistryError, match="evidence_metrics_hash"):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={
                    "sharpe": 1.0,
                    "validation": {**base, "evidence_metrics_hash": "0" * 64},
                },
                dataset=_panel(),
                status="VALIDATED",
                recorded_by="alice",
            )
        validated = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={
                "sharpe": 1.0,
                "validation": {**base, "evidence_metrics_hash": evidence_hash},
            },
            dataset=_panel(),
            status="PROMOTABLE",
            recorded_by="alice",
        )
        registry.promote(validated, approved_by="metta", approval_ref="ref")
        assert registry.is_promoted(validated)


def test_evidence_self_reference_rejected(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-self-ref")
        with pytest.raises(RegistryError, match="itself"):
            registry.record_run(
                experiment,
                config={"x": 1},
                metrics={
                    "sharpe": 1.0,
                    "validation": {
                        "status": "PASS",
                        "validator": "independent-validator",
                        "evidence_ref": "my-own-id",
                        "validated_at": "2026-12-18T00:00:00Z",
                    },
                },
                dataset=_panel(),
                status="READY_FOR_PROMOTION",
                recorded_by="alice",
                run_id="my-own-id",
            )


def test_read_apis_reject_malformed_types(tmp_path):
    with ExperimentRegistry(tmp_path / "registry.sqlite3") as registry:
        experiment = registry.ensure_experiment("a6-read-types")
        with pytest.raises(RegistryError):
            registry.get_run(["x"])  # type: ignore[arg-type]
        with pytest.raises(RegistryError):
            registry.is_promoted(["x"])  # type: ignore[arg-type]
        with pytest.raises(RegistryError):
            registry.list_runs(status=["VALIDATED"])  # type: ignore[arg-type]
        with pytest.raises(RegistryError):
            registry.best_run(["x"])  # type: ignore[arg-type]
        assert registry.best_run(experiment) is None


def test_best_run_all_status_pool_excludes_unverified_validated(tmp_path):
    """status=None must not let a legacy self-declared VALIDATED row win."""
    import json
    import sqlite3

    path = tmp_path / "registry.sqlite3"
    with ExperimentRegistry(path) as registry:
        experiment = registry.ensure_experiment("a6-all-pool")
        completed = registry.record_run(
            experiment,
            config={"x": 1},
            metrics={"sharpe": 1.0},
            dataset=_panel(),
            status="COMPLETED",
            recorded_by="alice",
        )
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO runs(run_id, experiment_id, created_at, status, config_json, "
        "config_hash, dataset_json, dataset_fingerprint, code_version, metrics_json, "
        "metrics_hash, notes, seed, parent_run_id, attempt, identity_hash, recorded_by) "
        "VALUES ('legacy', ?, '2026-01-01T00:00:00Z', 'VALIDATED', '{}', 'h', '{}', "
        "'fp', 'v0', ?, 'mh', '', NULL, NULL, 1, 'ih', NULL)",
        (experiment, json.dumps({"sharpe": 9.9, "validation": {"status": "PASS"}})),
    )
    conn.commit()
    conn.close()
    with ExperimentRegistry(path) as registry:
        assert registry.best_run(experiment, status=None).run_id == completed
        assert registry.best_run(experiment) is None


def test_best_run_never_returns_rejected_or_failed(tmp_path):
    registry = ExperimentRegistry(tmp_path / "registry.sqlite3")
    experiment_id = registry.create_experiment(name="tombstone-pool")
    registry.record_run(
        experiment_id, config={"c": 1}, metrics={"sharpe": 9.9}, dataset=_panel(), status="REJECTED",
        recorded_by="apex-tournament",
    )
    registry.record_run(
        experiment_id, config={"c": 2}, metrics={"sharpe": 8.8}, dataset=_panel(), status="FAILED",
        recorded_by="apex-tournament",
    )
    assert registry.best_run(experiment_id, status=None) is None
    completed_id = registry.record_run(
        experiment_id, config={"c": 3}, metrics={"sharpe": 0.5}, dataset=_panel(), status="COMPLETED",
        recorded_by="apex-tournament",
    )
    best = registry.best_run(experiment_id, status=None)
    assert best is not None and best.run_id == completed_id
    # Explicitly requesting the status still returns those runs.
    rejected = registry.best_run(experiment_id, status="REJECTED")
    assert rejected is not None and rejected.status == "REJECTED"
    registry.close()


def test_best_run_excludes_legacy_lowercase_statuses(tmp_path):
    # Pre-A6 registries stored status strings verbatim; lowercase legacy
    # rows must not leak into selection pools or skip evidence checks.
    import sqlite3

    path = tmp_path / "registry.sqlite3"
    registry = ExperimentRegistry(path)
    experiment_id = registry.create_experiment(name="legacy-pool")
    completed_id = registry.record_run(
        experiment_id, config={"c": 1}, metrics={"sharpe": 0.5},
        dataset=_panel(), status="COMPLETED", recorded_by="apex-tournament",
    )
    registry.close()
    conn = sqlite3.connect(path)
    columns = [
        row[1] for row in conn.execute("PRAGMA table_info(runs)").fetchall()
    ]
    template = conn.execute("SELECT * FROM runs").fetchone()
    base = dict(zip(columns, template))
    for run_id, status, sharpe in (
        ("legacy-rejected", "rejected", 99.0),
        ("legacy-validated", " validated ", 98.0),
    ):
        row = dict(base)
        row.update(
            run_id=run_id, status=status,
            metrics_json='{"sharpe": %s}' % sharpe, recorded_by=None,
            identity_hash=run_id,
        )
        conn.execute(
            f"INSERT INTO runs ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' * len(columns))})",
            [row[column] for column in columns],
        )
    conn.commit()
    conn.close()
    registry = ExperimentRegistry(path)
    best = registry.best_run(experiment_id, status=None)
    assert best is not None and best.run_id == completed_id
    assert registry.best_run(experiment_id) is None
    registry.close()
