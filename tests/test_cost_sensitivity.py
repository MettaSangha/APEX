"""Tests for the cost-sensitivity diagnostic.

The orchestration is exercised with a fake runner so the test stays fast and
does not depend on tournament runtime; the real runner is covered by the
separate end-to-end smoke (reports/economic_sensitivity).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_cost_sensitivity as diag  # noqa: E402


def _base() -> dict:
    return {
        "study_id": "APEX-EP-TEST",
        "data": {"path": "proof/data/panel.csv"},
        "protocol": {
            "cost_model": {"fee_bps": 2.0, "spread_bps": 2.0, "slippage_bps": 5.0,
                           "impact_coef_bps": 10.0, "max_participation": 0.05},
            "fold_bounds": [[0, 10], [10, 20]],
        },
        "artifacts": {
            "output_dir": "reports/economic_proof",
            "registry_path": "data/apex_registry.sqlite3",
            "report_path": "reports/economic_proof/REPORT.md",
        },
    }


def test_make_variant_overrides_only_cost_and_artifacts() -> None:
    out = Path("/tmp/ep-sensitivity")
    variant = diag.make_variant(_base(), "zero_cost", out, "SENS-zero_cost")
    assert variant["protocol"]["cost_model"]["fee_bps"] == 0.0
    assert variant["protocol"]["cost_model"]["max_participation"] == 0.05
    assert variant["data"]["path"] == "proof/data/panel.csv"
    assert variant["protocol"]["fold_bounds"] == [[0, 10], [10, 20]]
    assert variant["artifacts"]["output_dir"] == str(out / "zero_cost")
    assert variant["artifacts"]["registry_path"] == str(out / "registry-zero_cost.sqlite3")
    assert variant["study_id"] == "APEX-EP-TEST-cost-zero_cost"
    # base is not mutated
    assert _base()["protocol"]["cost_model"]["fee_bps"] == 2.0


def test_unknown_preset_is_rejected() -> None:
    with pytest.raises(KeyError):
        diag.make_variant(_base(), "nope", Path("/tmp/x"), "SENS-x")


def test_build_row_is_incomplete_when_manifest_not_completed(tmp_path: Path) -> None:
    preset, cycle = "zero_cost", "SENS-zero_cost"
    manifest_dir = tmp_path / preset / cycle
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "manifest.json").write_text(
        json.dumps({"status": "RUNNING", "candidates": []}), encoding="utf-8"
    )
    (tmp_path / preset / "acceptance.json").write_text(
        json.dumps({"verdict": None}), encoding="utf-8"
    )
    row = diag._build_row(preset, tmp_path, cycle)
    assert row["status"] == "incomplete"
    assert row["manifest_status"] == "RUNNING"
    assert row["verdict"] is None
    assert row["best_candidate"] is None
    assert row["n_candidates"] == 0


def test_summarize_keeps_best_candidate() -> None:
    rows = [
        {"preset": "zero_cost", "status": "completed", "verdict": "POSITIVE",
         "best_candidate": "C-002", "best_net_return": 0.11, "best_sharpe": 0.4,
         "n_candidates": 3, "failed_checks": 2},
        {"preset": "high_cost", "status": "failed", "verdict": None,
         "best_candidate": None, "best_net_return": None, "best_sharpe": None,
         "n_candidates": 0, "failed_checks": None},
    ]
    summary = diag.summarize(rows)
    assert summary[0]["best_candidate"] == "C-002"
    assert summary[0]["best_net_return"] == 0.11
    assert summary[1]["status"] == "failed"
    assert "high_cost" in diag.render_markdown("APEX-EP-TEST", summary)


def _fake_runner(path: Path) -> Path:
    path.write_text(
        """import json, os, sys
args = sys.argv[1:]
prereg_path = args[args.index("--prereg") + 1]
cycle_id = args[args.index("--cycle-id") + 1]
with open(prereg_path) as fh:
    prereg = json.load(fh)
out = prereg["artifacts"]["output_dir"]
os.makedirs(os.path.join(out, cycle_id), exist_ok=True)
with open(os.path.join(out, cycle_id, "manifest.json"), "w") as fh:
    json.dump({"status": "COMPLETED",
               "candidates": [{"candidate_id": "C-001",
                               "summary": {"total_return": 0.12, "sharpe": 0.7}}]}, fh)
with open(os.path.join(out, "acceptance.json"), "w") as fh:
    json.dump({"verdict": "POSITIVE", "checks": {}}, fh)
sys.exit(1)  # NEGATIVE/POSITIVE both exit non-zero by design in the real runner
""",
        encoding="utf-8",
    )
    return path


def test_cli_end_to_end_with_fake_runner(tmp_path: Path) -> None:
    base = tmp_path / "base.json"
    base.write_text(json.dumps(_base()), encoding="utf-8")
    runner = _fake_runner(tmp_path / "fake_runner.py")
    out = tmp_path / "out"

    code = diag.main(
        [
            "--base", str(base),
            "--presets", "zero_cost,high_cost",
            "--out", str(out),
            "--runner", str(runner),
        ]
    )
    assert code == 0

    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert len(summary["presets"]) == 2
    assert {row["preset"] for row in summary["presets"]} == {"zero_cost", "high_cost"}
    assert all(row["verdict"] == "POSITIVE" for row in summary["presets"])
    assert all(row["best_net_return"] == 0.12 for row in summary["presets"])

    report = (out / "SENSITIVITY.md").read_text(encoding="utf-8")
    assert "zero_cost" in report and "high_cost" in report
    assert "APEX-EP-TEST" in report


def test_resume_reuses_completed_manifest(tmp_path: Path) -> None:
    base = tmp_path / "base.json"
    base.write_text(json.dumps(_base()), encoding="utf-8")
    out = tmp_path / "out"
    preset = "zero_cost"
    cycle_id = "SENS-zero_cost"

    variant = diag.make_variant(_base(), preset, out, cycle_id)
    variant_path = out / "variants" / f"{preset}.json"
    variant_path.parent.mkdir(parents=True)
    variant_path.write_text(json.dumps(variant), encoding="utf-8")

    manifest_dir = out / preset / cycle_id
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "manifest.json").write_text(
        json.dumps(
            {
                "status": "COMPLETED",
                "candidates": [
                    {"candidate_id": "C-009", "summary": {"total_return": 0.5, "sharpe": 1.0}}
                ],
            }
        ),
        encoding="utf-8",
    )
    (out / preset / "acceptance.json").write_text(
        json.dumps({"verdict": "POSITIVE", "checks": {}}), encoding="utf-8"
    )

    fails_if_called = tmp_path / "fails.py"
    fails_if_called.write_text(
        "import sys\nprint('should not be called')\nsys.exit(3)\n", encoding="utf-8"
    )

    code = diag.main(
        [
            "--base", str(base),
            "--presets", preset,
            "--out", str(out),
            "--runner", str(fails_if_called),
        ]
    )
    assert code == 0
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))["presets"][0]
    assert summary["reused"] is True
    assert summary["best_candidate"] == "C-009"
    assert summary["best_net_return"] == 0.5