"""End-to-end: cycle manifests carry a monitoring section without status changes."""

import json

from apex.tournament.pipeline import manifest_completion_status, run_cycle


def _config(tmp_path, cycle_id: str) -> dict:
    return {
        "cycle": 9202,
        "cycle_id": cycle_id,
        "experiment_name": f"APEX-MONITORING-{cycle_id}",
        "registry_path": str(tmp_path / "registry.sqlite3"),
        "output_dir": str(tmp_path / "reports"),
        "bars": 400,
        "symbols": ["AAA/USD", "BBB/USD"],
        "timeframe": "1h",
        "seed": 1,
        "folds": 2,
        "min_test_bars": 100,
        "embargo": 24,
        "bootstrap_n": 10,
        "bootstrap_block": 10,
        "min_folds": 3,
    }


def test_cycle_attaches_monitoring_without_changing_status(tmp_path):
    cycle_id = "TEST-T8-MONITORING"
    config = _config(tmp_path, cycle_id)
    baseline = tmp_path / "baseline.json"
    # Harsh baseline: any real candidate must look degraded, never ok.
    baseline.write_text(
        json.dumps({"sharpe": 100.0, "dsr": 1.0, "max_drawdown": 0.0, "pbo": 0.0})
    )
    config["degradation_baseline"] = str(baseline)

    result = run_cycle(config)
    output_root = tmp_path / "reports" / cycle_id
    manifest = json.loads((output_root / "manifest.json").read_text(encoding="utf-8"))

    assert result["status"] == "COMPLETED"
    assert manifest["status"] == "COMPLETED"
    assert "monitoring" in manifest
    assert manifest["monitoring"]["status"] in {"degraded", "insufficient_data"}
    assert manifest["monitoring"]["status"] != "ok"
    assert result.get("monitoring") == manifest["monitoring"]

    # The monitoring section was included before the digest, so the manifest
    # must still verify end-to-end.
    completion = manifest_completion_status(output_root)
    assert completion["complete"] is True
    assert completion["evidence_digest"] == manifest["evidence_digest"]
