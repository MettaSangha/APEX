"""Tests for the monitoring CLI (read-only, exit-code contract)."""

import json
import subprocess
import sys
from pathlib import Path

from apex.monitoring.cli import main

ROOT = Path(__file__).resolve().parents[1]


def _candidate(**overrides):
    candidate = {
        "candidate_id": "c1",
        "hypothesis_id": "h1",
        "title": "test",
        "lifecycle": "PAPER_TRADING",
        "rank": 1,
        "summary": {"sharpe": 1.0, "max_drawdown": -0.15},
        "dsr": {"dsr": 0.90},
        "pbo": {"pbo": 0.30},
    }
    candidate.update(overrides)
    return candidate


def _write(tmp_path, manifest_candidates, baseline):
    manifest = tmp_path / "manifest.json"
    baseline_path = tmp_path / "baseline.json"
    manifest.write_text(json.dumps({"candidates": list(manifest_candidates)}))
    baseline_path.write_text(json.dumps(baseline))
    return manifest, baseline_path


BASELINE = {"sharpe": 1.0, "dsr": 0.90, "max_drawdown": 0.15, "pbo": 0.30}


def test_cli_ok(tmp_path, capsys):
    manifest, baseline_path = _write(tmp_path, [_candidate()], BASELINE)
    code = main([str(manifest), str(baseline_path)])
    out = capsys.readouterr().out
    assert code == 0
    assert "status: ok" in out


def test_cli_degraded(tmp_path, capsys):
    manifest, baseline_path = _write(
        tmp_path, [_candidate(summary={"sharpe": 0.20, "max_drawdown": -0.15})], BASELINE
    )
    code = main([str(manifest), str(baseline_path)])
    out = capsys.readouterr().out
    assert code == 1
    assert "status: degraded" in out


def test_cli_insufficient_data(tmp_path, capsys):
    manifest, baseline_path = _write(
        tmp_path, [_candidate(lifecycle="REJECTED", rejection_reason="failed")], BASELINE
    )
    code = main([str(manifest), str(baseline_path)])
    out = capsys.readouterr().out
    assert code == 3
    assert "status: insufficient_data" in out


def test_cli_json_output(tmp_path, capsys):
    manifest, baseline_path = _write(tmp_path, [_candidate()], BASELINE)
    code = main([str(manifest), str(baseline_path), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["status"] == "ok"
    assert set(payload["evaluated"]) == {"sharpe", "dsr", "pbo", "max_drawdown"}


def test_cli_missing_file_returns_error(tmp_path, capsys):
    code = main([str(tmp_path / "missing.json"), str(tmp_path / "baseline.json")])
    assert code == 2
    assert "error:" in capsys.readouterr().err


def test_module_entry_point(tmp_path):
    manifest, baseline_path = _write(tmp_path, [_candidate()], BASELINE)
    result = subprocess.run(
        [sys.executable, "-m", "apex.monitoring", str(manifest), str(baseline_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "status: ok" in result.stdout


def test_alert_log_written_on_degraded(tmp_path, capsys):
    manifest, baseline_path = _write(
        tmp_path, [_candidate(summary={"sharpe": 0.20, "max_drawdown": -0.15})], BASELINE
    )
    log = tmp_path / "alerts.jsonl"
    code = main([str(manifest), str(baseline_path), "--alert-log", str(log)])
    assert code == 1
    records = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(records) == 1
    assert records[0]["status"] == "degraded"
    assert records[0]["manifest"] == str(manifest)
    assert records[0]["baseline"] == str(baseline_path)
    assert records[0]["ts"]


def test_alert_log_not_written_on_ok(tmp_path, capsys):
    manifest, baseline_path = _write(tmp_path, [_candidate()], BASELINE)
    log = tmp_path / "alerts.jsonl"
    code = main([str(manifest), str(baseline_path), "--alert-log", str(log)])
    assert code == 0
    assert not log.exists()


def test_always_alert_writes_on_ok(tmp_path, capsys):
    manifest, baseline_path = _write(tmp_path, [_candidate()], BASELINE)
    log = tmp_path / "alerts.jsonl"
    code = main(
        [str(manifest), str(baseline_path), "--alert-log", str(log), "--always-alert"]
    )
    assert code == 0
    records = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(records) == 1
    assert records[0]["status"] == "ok"


def test_alert_log_write_failure_returns_error(tmp_path, capsys):
    manifest, baseline_path = _write(
        tmp_path, [_candidate(summary={"sharpe": 0.20, "max_drawdown": -0.15})], BASELINE
    )
    bad_log = tmp_path / "no-such-dir" / "alerts.jsonl"
    code = main([str(manifest), str(baseline_path), "--alert-log", str(bad_log)])
    assert code == 2
    assert "could not write alert log" in capsys.readouterr().err


def test_alert_log_rotates_when_limit_reached(tmp_path, capsys):
    manifest, baseline_path = _write(
        tmp_path, [_candidate(summary={"sharpe": 0.20, "max_drawdown": -0.15})], BASELINE
    )
    log = tmp_path / "alerts.jsonl"
    log.write_text("x" * 100)
    code = main(
        [str(manifest), str(baseline_path), "--alert-log", str(log), "--max-log-bytes", "50"]
    )
    assert code == 1
    backup = tmp_path / "alerts.jsonl.1"
    assert backup.read_text() == "x" * 100
    records = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(records) == 1
    assert records[0]["status"] == "degraded"


def test_no_rotation_by_default(tmp_path, capsys):
    manifest, baseline_path = _write(
        tmp_path, [_candidate(summary={"sharpe": 0.20, "max_drawdown": -0.15})], BASELINE
    )
    log = tmp_path / "alerts.jsonl"
    log.write_text('{"a": 1}\n{"a": 2}\n')
    code = main([str(manifest), str(baseline_path), "--alert-log", str(log)])
    assert code == 1
    assert len(log.read_text().splitlines()) == 3
    assert not (tmp_path / "alerts.jsonl.1").exists()


def test_negative_max_log_bytes_returns_error(tmp_path, capsys):
    manifest, baseline_path = _write(tmp_path, [_candidate()], BASELINE)
    code = main(
        [
            str(manifest),
            str(baseline_path),
            "--alert-log",
            str(tmp_path / "alerts.jsonl"),
            "--max-log-bytes",
            "-1",
        ]
    )
    assert code == 2
    assert "must be >= 0" in capsys.readouterr().err


def test_rotation_keeps_requested_backups(tmp_path, capsys):
    manifest, baseline_path = _write(
        tmp_path, [_candidate(summary={"sharpe": 0.20, "max_drawdown": -0.15})], BASELINE
    )
    log = tmp_path / "alerts.jsonl"
    log.write_text("x" * 100)
    (tmp_path / "alerts.jsonl.1").write_text("ONE")
    (tmp_path / "alerts.jsonl.2").write_text("TWO")
    code = main(
        [
            str(manifest),
            str(baseline_path),
            "--alert-log",
            str(log),
            "--max-log-bytes",
            "50",
            "--log-backups",
            "2",
        ]
    )
    assert code == 1
    assert (tmp_path / "alerts.jsonl.2").read_text() == "ONE"
    assert (tmp_path / "alerts.jsonl.1").read_text() == "x" * 100
    records = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(records) == 1
    assert records[0]["status"] == "degraded"


def test_log_backups_must_be_positive(tmp_path, capsys):
    manifest, baseline_path = _write(tmp_path, [_candidate()], BASELINE)
    code = main(
        [
            str(manifest),
            str(baseline_path),
            "--alert-log",
            str(tmp_path / "alerts.jsonl"),
            "--max-log-bytes",
            "10",
            "--log-backups",
            "0",
        ]
    )
    assert code == 2
    assert "log-backups must be >= 1" in capsys.readouterr().err
