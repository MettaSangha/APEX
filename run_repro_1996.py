"""Reproduce the 2-symbol, 900-bar APEX cases and print the evidence bundle.

Case 1 (oldgrid) uses the legacy fold grid [[200, 800], [800, 900]].  Its
short final fold is the exact configuration that produced the historical
19.9576 baseline Sharpe.  Case 2 uses the default balanced 2-fold grid, where
the same final fold is 350 bars and the baseline Sharpe is much lower.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from apex.tournament.pipeline import run_cycle

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "reports" / "apex_1996_evidence"


def _config(cycle_id: str, fold_bounds: list[list[int]] | None = None) -> dict:
    config = {
        "cycle": 1996,
        "cycle_id": cycle_id,
        "experiment_name": "APEX-1996-repro",
        "registry_path": str(OUT / f"{cycle_id}.sqlite3"),
        "output_dir": str(OUT),
        "bars": 900,
        "symbols": ["BTC/USD", "ETH/USD"],
        "timeframe": "1h",
        "seed": 20261204,
        "folds": 2,
        "min_test_bars": 100,
        "embargo": 24,
        "bootstrap_n": 100,
        "bootstrap_block": 24,
        "cost_stress_multiplier": 2.0,
        "min_validation_dsr": 0.95,
        "max_pbo": 0.5,
        "max_drawdown": -0.2,
        "min_fold_sharpe": -0.5,
        "allow_paper_trading": False,
        "approve_for_review": False,
    }
    if fold_bounds is not None:
        config["fold_bounds"] = fold_bounds
    return config


def _brief(manifest: dict) -> dict:
    return {
        "status": manifest["status"],
        "completed_at": manifest.get("completed_at"),
        "data_audit_passed": (manifest.get("data_audit") or {}).get("passed"),
        "folds": manifest.get("folds"),
        "fold_results": manifest.get("fold_results"),
        "baseline_fold_records": manifest.get("baseline_fold_records"),
        "candidates": [
            {
                "candidate_id": candidate["candidate_id"],
                "hypothesis_id": candidate["hypothesis_id"],
                "lifecycle": candidate["lifecycle"],
                "rank": candidate.get("rank"),
                "sharpe": candidate["summary"]["sharpe"],
                "total_return": candidate["summary"]["total_return"],
                "max_drawdown": candidate["summary"]["max_drawdown"],
                "pbo": candidate["pbo"]["pbo"],
                "stress_sharpe": candidate["stress"]["sharpe"],
                "rejection_reason": candidate.get("rejection_reason"),
            }
            for candidate in manifest.get("candidates", [])
        ],
        "coverage_rejections": manifest.get("coverage_rejections"),
        "manifest_path": manifest.get("_manifest_path"),
    }


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True, exist_ok=True)

    manifests = {}
    for name, cycle_id, fold_bounds in (
        ("oldgrid", "APEX-1996-OLDGRID", [[200, 800], [800, 900]]),
        ("default_2fold", "APEX-1996-DEFAULT-2FOLD", None),
    ):
        print(f"\n=== {name} ({cycle_id}) ===")
        result = run_cycle(_config(cycle_id, fold_bounds))
        manifest_path = Path(result["manifest_path"])
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["_manifest_path"] = str(manifest_path)
        manifests[name] = _brief(manifest)
        print("status:", manifest["status"])
        print("completed_at:", manifest.get("completed_at"))
        print("audit:", (manifest.get("data_audit") or {}).get("passed"))
        print("fold_results:")
        for row in manifest.get("fold_results", []):
            print(
                "  fold",
                row.get("fold_id"),
                "selection",
                row.get("selection"),
                "test_sharpe",
                row.get("test_sharpe"),
                "baseline_test_sharpe",
                row.get("baseline_test_sharpe"),
            )
        print("baseline_fold_records:")
        for row in manifest.get("baseline_fold_records", []):
            print(
                "  fold",
                row.get("fold_id"),
                "test_sharpe",
                row.get("test_sharpe"),
                "test_total_return",
                row.get("test_total_return"),
                "max_drawdown",
                row.get("test_max_drawdown"),
                "returns",
                len(row.get("test_returns", [])),
            )
        print("candidates:")
        for candidate in manifest.get("candidates", []):
            print(
                " ",
                candidate["candidate_id"],
                candidate["hypothesis_id"],
                candidate["lifecycle"],
                "sharpe",
                candidate["summary"]["sharpe"],
                "total",
                candidate["summary"]["total_return"],
                "maxdd",
                candidate["summary"]["max_drawdown"],
                "pbo",
                candidate["pbo"]["pbo"],
                "stress",
                candidate["stress"]["sharpe"],
            )
            print("   rejection:", candidate.get("rejection_reason"))

    summary_path = OUT / "summary.json"
    summary_path.write_text(
        json.dumps(manifests, indent=2, sort_keys=True), encoding="utf-8"
    )
    print(f"\nEvidence bundle: {OUT}")
    print(f"Summary: {summary_path}")


if __name__ == "__main__":
    main()
