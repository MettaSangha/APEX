"""Run a larger 6-fold, 5000-bar, 3-symbol APEX experiment twice.

The two runs use the same panel, fold grid, seed, costs, and configuration
with different cycle/output IDs.  The comparison checks that the deterministic
evidence (fold selections, per-fold Sharpes, candidate summaries, and gates)
is identical.

Cycle-specific identifiers and timestamps are execution metadata.  They are
removed before the substantive comparison; the raw differences are still
reported so the check cannot hide a real result change.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from apex.tournament.pipeline import run_cycle
from apex.tournament.reproducibility import diff_paths, normalise_for_comparison

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "reports" / "apex_larger_evidence"
RUNS = (("run1", "APEX-LARGER-RUN1"), ("run2", "APEX-LARGER-RUN2"))


def _config(cycle_id: str, run_dir: Path) -> dict[str, Any]:
    return {
        "cycle": 2026,
        "cycle_id": cycle_id,
        "experiment_name": "APEX-LARGER-6FOLD",
        "registry_path": str(run_dir / "registry.sqlite3"),
        "output_dir": str(run_dir),
        "bars": 5000,
        "symbols": ["BTC/USD", "ETH/USD", "SOL/USD"],
        "timeframe": "1h",
        "seed": 20261204,
        "folds": 6,
        "min_test_bars": 400,
        "embargo": 24,
        "bootstrap_n": 200,
        "bootstrap_block": 24,
        "cost_stress_multiplier": 2.0,
        "min_validation_dsr": 0.95,
        "max_pbo": 0.5,
        "max_drawdown": -0.2,
        "min_fold_sharpe": -0.5,
        "allow_paper_trading": False,
        "approve_for_review": False,
    }


def _fingerprint(value: Any) -> str:
    payload = json.dumps(
        value, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _summary(manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": manifest["status"],
        "data_audit_passed": (manifest.get("data_audit") or {}).get("passed"),
        "fold_results": manifest.get("fold_results"),
        "coverage_rejections": manifest.get("coverage_rejections"),
        "candidates": [
            {
                "candidate_id": candidate["candidate_id"],
                "hypothesis_id": candidate["hypothesis_id"],
                "lifecycle": candidate["lifecycle"],
                "rank": candidate.get("rank"),
                "fold_sharpes": candidate.get("fold_sharpes"),
                "summary": candidate.get("summary"),
                "bootstrap": candidate.get("bootstrap"),
                "dsr": candidate.get("dsr"),
                "pbo": candidate.get("pbo"),
                "stress": candidate.get("stress"),
                "risk": candidate.get("risk"),
                "adversarial": candidate.get("adversarial"),
                "statistical": candidate.get("statistical"),
                "parameter_sensitivity": candidate.get("parameter_sensitivity"),
                "rejection_reason": candidate.get("rejection_reason"),
            }
            for candidate in manifest.get("candidates", [])
        ],
        "baseline_fingerprint": _fingerprint(
            normalise_for_comparison(manifest.get("baseline_fold_records", []))
        ),
    }


def _manifest_path(run_dir: str, cycle_id: str) -> Path:
    return OUT / run_dir / cycle_id / "manifest.json"


def _load_manifests() -> dict[str, dict[str, Any]]:
    manifests: dict[str, dict[str, Any]] = {}
    for run_dir, cycle_id in RUNS:
        path = _manifest_path(run_dir, cycle_id)
        if not path.exists():
            raise FileNotFoundError(f"missing manifest: {path}")
        manifests[run_dir] = json.loads(path.read_text(encoding="utf-8"))
    return manifests


def _compare(manifests: dict[str, dict[str, Any]]) -> dict[str, Any]:
    run1 = manifests["run1"]
    run2 = manifests["run2"]
    raw_differences = diff_paths(run1, run2)
    normalised1 = normalise_for_comparison(run1)
    normalised2 = normalise_for_comparison(run2)
    normalised_differences = diff_paths(normalised1, normalised2)
    summary1 = _summary(run1)
    summary2 = _summary(run2)
    return {
        "equal": not normalised_differences and summary1 == summary2,
        "raw_equal": not raw_differences,
        "raw_differences": raw_differences,
        "normalised_differences": normalised_differences,
        "run1": summary1,
        "run2": summary2,
    }


def _print_comparison(comparison: dict[str, Any]) -> None:
    print("\nEQUAL:", comparison["equal"], "(substantive)")
    print("RAW_EQUAL:", comparison["raw_equal"])
    print("RAW_DIFFERENCES:", len(comparison["raw_differences"]))
    for path in comparison["raw_differences"]:
        print("  RAW", path)
    print(
        "NORMALISED_DIFFERENCES:",
        len(comparison["normalised_differences"]),
    )
    for path in comparison["normalised_differences"]:
        print("  DIFF", path)


def _write_comparison(comparison: dict[str, Any]) -> None:
    (OUT / "comparison.json").write_text(
        json.dumps(comparison, indent=2, sort_keys=True), encoding="utf-8"
    )


def _compare_only() -> int:
    manifests = _load_manifests()
    comparison = _compare(manifests)
    _write_comparison(comparison)
    _print_comparison(comparison)
    return 0 if comparison["equal"] else 1


def _run_both() -> int:
    if OUT.exists():
        shutil.rmtree(OUT)
    manifests: dict[str, dict[str, Any]] = {}
    for run_dir, cycle_id in RUNS:
        run_path = OUT / run_dir
        print(f"=== {run_dir} ===", flush=True)
        result = run_cycle(_config(cycle_id, run_path))
        manifest = json.loads(
            Path(result["manifest_path"]).read_text(encoding="utf-8")
        )
        manifests[run_dir] = manifest
        print(
            json.dumps(
                {
                    "status": manifest["status"],
                    "completed_at": manifest.get("completed_at"),
                    "audit": (manifest.get("data_audit") or {}).get("passed"),
                    "fold_results": manifest.get("fold_results"),
                    "candidate_count": len(manifest.get("candidates", [])),
                    "coverage_rejections": manifest.get("coverage_rejections"),
                },
                indent=2,
                sort_keys=True,
            ),
            flush=True,
        )

    comparison = _compare(manifests)
    _write_comparison(comparison)
    _print_comparison(comparison)
    return 0 if comparison["equal"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run or compare the larger APEX 6-fold experiment."
    )
    parser.add_argument(
        "--compare-only",
        action="store_true",
        help="compare existing run1/run2 manifests without rerunning them",
    )
    args = parser.parse_args()
    if args.compare_only:
        return _compare_only()
    return _run_both()


if __name__ == "__main__":
    raise SystemExit(main())
