"""Run a larger 6-fold, 5000-bar, 3-symbol APEX experiment twice.

The two runs use the same panel, fold grid, seed, costs, and configuration
with different cycle/output IDs.  The comparison checks that the deterministic
evidence (fold selections, per-fold Sharpes, candidate summaries, and gates)
is identical.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from apex.tournament.pipeline import run_cycle

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "reports" / "apex_larger_evidence"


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


def _evidence(manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": manifest["status"],
        "data_audit_passed": (manifest.get("data_audit") or {}).get("passed"),
        "fold_results": manifest.get("fold_results"),
        "baseline_fold_records": manifest.get("baseline_fold_records"),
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
    }


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    runs = {}
    for name, cycle_id in (("run1", "APEX-LARGER-RUN1"), ("run2", "APEX-LARGER-RUN2")):
        run_dir = OUT / name
        print(f"=== {name} ===", flush=True)
        result = run_cycle(_config(cycle_id, run_dir))
        manifest = json.loads(Path(result["manifest_path"]).read_text(encoding="utf-8"))
        runs[name] = _evidence(manifest)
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

    comparison = {
        "run1": runs["run1"],
        "run2": runs["run2"],
        "equal": runs["run1"] == runs["run2"],
    }
    (OUT / "comparison.json").write_text(
        json.dumps(comparison, indent=2, sort_keys=True), encoding="utf-8"
    )
    print("\nEQUAL:", comparison["equal"])
    if not comparison["equal"]:
        for key in runs["run1"]:
            if runs["run1"][key] != runs["run2"][key]:
                print("DIFF", key)


if __name__ == "__main__":
    main()