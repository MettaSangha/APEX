"""Tests for the append-only BM25 ledger, graph, trials, and budgets."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from apex.ledger import BudgetExceeded, Ledger, LedgerError, LedgerImmutableError


def test_append_verify_and_hash_chain(tmp_path):
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    with ledger:
        first = ledger.append("study_completed", title="EP-0001 negative", study_id="APEX-EP-0001", status="REJECTED")
        second = ledger.append("rejection", title="C-001 rejected", study_id="APEX-EP-0001", candidate_id="C-001")
        assert first.event_id == "EV-000001"
        assert second.event_id == "EV-000002"
        assert second.prev_hash == first.hash
        result = ledger.verify()
        assert result["ok"] and result["failures"] == []
        assert result["event_count"] == 2


def test_bm25_ranks_relevant_event_first(tmp_path):
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    with ledger:
        ledger.append(
            "study_completed",
            title="Trend study rejected by deflation",
            body="Deflated Sharpe was below threshold after many trials.",
            study_id="APEX-EP-0001",
        )
        ledger.append(
            "study_completed",
            title="Cross-sectional study proposal",
            body="Relative strength across a diversified universe.",
            study_id="APEX-EP-0002",
        )
        rows = ledger.search("deflated Sharpe", limit=5)
        assert rows and rows[0]["event_id"] == "EV-000001"
        assert all("score" in row for row in rows)


def test_search_filters_and_falls_back(tmp_path):
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    with ledger:
        ledger.append("candidate", title="Alpha candidate", study_id="S1", candidate_id="C-1")
        ledger.append("candidate", title="Beta candidate", study_id="S2", candidate_id="C-2")
        rows = ledger.search("candidate", limit=10, study_id="S1")
        assert len(rows) == 1 and rows[0]["study_id"] == "S1"
        rows = ledger.search("nonexistenttermzzz", limit=10)
        assert rows == []  # no fallback hit for a token absent from both fields


def test_graph_neighbors_path_and_reasons(tmp_path):
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    with ledger:
        study = ledger.append("study_completed", title="Study", study_id="S1")
        hyp = ledger.append("hypothesis_created", title="Hypothesis", study_id="S1")
        cand = ledger.append("candidate", title="Candidate", study_id="S1", hypothesis_id="H1")
        rej = ledger.append("rejection", title="Rejection reason", study_id="S1", candidate_id="C-1")
        ledger.add_edge(study.event_id, "documents", hyp.event_id)
        ledger.add_edge(hyp.event_id, "derives_from", study.event_id)
        ledger.add_edge(cand.event_id, "rejects", rej.event_id, evidence_event=rej.event_id)
        assert study.event_id in {n["event_id"] for n in ledger.neighbors(hyp.event_id, depth=2)}
        assert ledger.path(cand.event_id, study.event_id) is not None
        reasons = ledger.reasons_for(cand.event_id)
        assert reasons and reasons[0]["relation"] == "rejects"


def test_budget_enforcement(tmp_path):
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    with ledger:
        ledger.ensure_budget("S1", "trials", 3, "trials")
        ledger.check_budget("S1", "trials", delta=1)
        ledger.check_budget("S1", "trials", delta=1)
        ledger.check_budget("S1", "trials", delta=1)
        with pytest.raises(BudgetExceeded):
            ledger.check_budget("S1", "trials", delta=1)
        status = ledger.budget_status("S1")["trials"]
        assert status["used"] == 3 and status["remaining"] == 0


def test_trial_count_includes_failures_and_fingerprint_changes(tmp_path):
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    with ledger:
        base = dict(study_id="S1", candidate_id="C-1", fold_id=0)
        ledger.record_trial(**base, variant_id="V1", status="COMPLETED", fingerprint="f1")
        ledger.record_trial(**base, variant_id="V2", status="FAILED", fingerprint="f2", error="boom")
        assert ledger.count_trials("S1") == 2
        fp1 = ledger.trial_fingerprint("S1")
        ledger.record_trial(**base, variant_id="V3", status="COMPLETED", fingerprint="f3")
        assert ledger.count_trials("S1") == 3
        assert ledger.trial_fingerprint("S1") != fp1


def test_tamper_is_detected(tmp_path):
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    with ledger:
        ledger.append("note", title="Original", body="stable body")
        event_id = ledger._last_event_id()
        # Simulate external tampering with the event log, bypassing the API.
        conn = sqlite3.connect(ledger.db_path)
        conn.execute("UPDATE events SET body = 'tampered body' WHERE event_id = ?", (event_id,))
        conn.commit()
        conn.close()
        result = ledger.verify()
        assert not result["ok"]
        assert any("hash mismatch" in failure for failure in result["failures"])


def test_append_only_surface(tmp_path):
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    with ledger:
        assert not hasattr(ledger, "update_event")
        assert not hasattr(ledger, "delete_event")


def test_cli_search_and_verify(tmp_path):
    ledger_path = tmp_path / "cli.sqlite3"
    lead = Ledger(ledger_path)
    with lead:
        lead.append("study_completed", title="CLI study", study_id="S1")
    env = {"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    search = subprocess.run(
        [sys.executable, "-m", "apex.ledger", "search", "CLI", "--ledger", str(ledger_path)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert search.returncode == 0
    assert "CLI study" in search.stdout
    verify = subprocess.run(
        [sys.executable, "-m", "apex.ledger", "verify", "--ledger", str(ledger_path)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert verify.returncode == 0
    assert json.loads(verify.stdout)["ok"] is True


def test_path_same_study_and_cross_study_guard(tmp_path):
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    with ledger:
        study = ledger.append("study_completed", title="Study one", study_id="S1")
        cand = ledger.append("candidate", title="Candidate one", study_id="S1")
        other_study = ledger.append("study_completed", title="Study two", study_id="S2")
        other_cand = ledger.append("candidate", title="Candidate two", study_id="S2")
        # Study membership is an implicit link, but it must not cross studies.
        assert ledger.path(cand.event_id, study.event_id) is not None
        assert ledger.path(cand.event_id, other_study.event_id) is None
        assert ledger.path(cand.event_id, other_cand.event_id) is None


def test_ensure_budget_preserves_unit_and_active(tmp_path):
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    with ledger:
        ledger.ensure_budget("S1", "trials", 3, "trials")
        status = ledger.budget_status("S1")["trials"]
        assert status["limit"] == 3.0
        assert status["used"] == 0.0
        assert status["remaining"] == 3.0
        assert status["unit"] == "trials"
        assert status["active"] is True


def test_reopen_preserves_hash_chain_and_search(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    with Ledger(path) as ledger:
        first = ledger.append(
            "study_completed",
            title="Persisted study",
            body="Persistence must survive a close/reopen cycle.",
            study_id="S1",
        )
    with Ledger(path) as reopened:
        assert reopened.verify()["ok"] is True
        results = reopened.search("Persistence must survive")
        assert results and results[0]["event_id"] == first.event_id


def test_cli_module_help():
    env = {"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    result = subprocess.run(
        [sys.executable, "-m", "apex.ledger", "--help"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "search" in result.stdout.lower()


def test_cli_search_handles_non_ascii_snippet(tmp_path):
    # Regression: the FTS snippet contains U+2026. With ensure_ascii=False the
    # child wrote cp1252 0x85 on Windows, the parent's UTF-8 reader died, and
    # stdout was None. The CLI must emit ASCII-safe JSON that round-trips.
    ledger_path = tmp_path / "cli.sqlite3"
    with Ledger(ledger_path) as lead:
        lead.append(
            "study_completed",
            title="CLI café study",
            study_id="S1",
            body="Café naïve query",
        )
    env = {"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    search = subprocess.run(
        [sys.executable, "-m", "apex.ledger", "search", "study", "--ledger", str(ledger_path)],
        capture_output=True,
        check=False,
        env=env,
    )
    assert search.returncode == 0, search.stderr
    stdout = search.stdout.decode("utf-8")  # fails if the child emitted cp1252
    payload = json.loads(stdout)
    assert payload[0]["title"] == "CLI café study"
    assert payload[0]["study_id"] == "S1"


def test_budget_schema_columns_and_defaults(tmp_path):
    # Regression: ensure_budget once supplied 5 values for 6 columns and raised
    # sqlite3.OperationalError. Guard the schema and the inserted row together.
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    with ledger:
        columns = [row["name"] for row in ledger._conn.execute("PRAGMA table_info(budgets)")]
        assert columns == ["study_id", "metric", "limit_value", "unit", "used", "active"]
        ledger.ensure_budget("S1", "trials", 3, "trials")
        row = ledger._conn.execute(
            "SELECT study_id, metric, limit_value, unit, used, active "
            "FROM budgets WHERE study_id = 'S1'"
        ).fetchone()
        assert row["limit_value"] == 3.0
        assert row["used"] == 0.0
        assert row["active"] == 1
        assert ledger.budget_status("S1")["trials"]["remaining"] == 3.0


def test_verify_detects_corrupt_trial_row(tmp_path):
    # Regression: the old trial reconciliation was a tautology. A corrupted
    # trials row must make verify() fail, not pass silently.
    path = tmp_path / "ledger.sqlite3"
    with Ledger(path) as ledger:
        trial = ledger.record_trial(
            study_id="S1",
            candidate_id="C1",
            variant_id="V1",
            fold_id=0,
            status="COMPLETED",
            fingerprint="f1",
        )
        ledger._conn.execute(
            "UPDATE trials SET payload = 'not-json' WHERE event_id = ?",
            (trial["event_id"],),
        )
        ledger._conn.commit()
    with Ledger(path) as reopened:
        result = reopened.verify()
        assert not result["ok"]
        assert any("invalid trial payload" in failure for failure in result["failures"])


def test_schema_version_guard_rejects_newer(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    with Ledger(path) as ledger:
        ledger.append("note", title="seed")
        ledger._conn.execute("PRAGMA user_version = 999")
        ledger._conn.commit()
    with pytest.raises(LedgerError, match="newer than supported"):
        Ledger(path)


def test_schema_version_migrates_legacy_zero(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    with Ledger(path) as ledger:
        ledger.append("note", title="legacy")
        ledger._conn.execute("PRAGMA user_version = 0")
        ledger._conn.commit()
    with Ledger(path) as reopened:
        assert reopened.verify()["ok"] is True
        assert reopened._conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert reopened.search("legacy")[0]["title"] == "legacy"