"""C-F3: resume-bundle verification must be substantive, not shape-only.

Dummy evidence rows previously resumed as genuine, and non-string
lifecycle values were ignored as claims. Resume now cross-binds
evidence to the manifest, family identity/counts, recomputed
aggregates, final-lifecycle schema, and the provenance cap.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil

import pytest

from apex.tournament.pipeline import _default_config, _verify_resume_bundle, run_cycle

CYCLE = "TEST-CF3-GENUINE"


def _config(tmp_path, cycle_id=CYCLE, **overrides):
    config = {
        "cycle": 9301,
        "cycle_id": cycle_id,
        "experiment_name": f"APEX-{cycle_id}",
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
    config.update(overrides)
    return config


@pytest.fixture(scope="module")
def genuine(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("cf3-genuine")
    result = run_cycle(_config(tmp))
    assert result["status"] == "COMPLETED"
    return tmp / "reports" / CYCLE


@pytest.fixture()
def bundle(genuine, tmp_path):
    root = tmp_path / "reports" / CYCLE
    shutil.copytree(genuine, root)
    return root


def _load(root, name="manifest.json"):
    return json.loads((root / name).read_text(encoding="utf-8"))


def _save(root, payload, name="manifest.json"):
    (root / name).write_text(json.dumps(payload), encoding="utf-8")


def _verify(root, manifest=None):
    return _verify_resume_bundle(
        root,
        manifest if manifest is not None else _load(root),
        CYCLE,
        _default_config(_config(root.parent.parent)),
    )


def _snapshot(root):
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _sync_candidates(root, manifest):
    payload = _load(root, "candidates.json")
    payload["candidates"] = manifest["candidates"]
    payload["ranking"] = manifest["ranking"]
    payload["multiple_testing"] = manifest["multiple_testing"]
    _save(root, payload, "candidates.json")
    rows = "".join(json.dumps(c, sort_keys=True) + "\n" for c in manifest["candidates"])
    (root / "evidence/candidate_metrics.jsonl").write_text(rows, encoding="utf-8")


def test_genuine_bundle_resumes(bundle):
    assert _verify(bundle) is None


def test_dummy_evidence_bundle_rejected(tmp_path):
    cycle = "TEST-CF3-DUMMY"
    root = tmp_path / "reports" / cycle
    (root / "evidence").mkdir(parents=True)
    config = _config(tmp_path, cycle)
    cand = [{"candidate_id": "FORGED", "lifecycle": "APPROVED_FOR_REVIEW"}]
    manifest = {
        "cycle_id": cycle,
        "status": "COMPLETED",
        "config": _default_config(config),
        "candidates": cand,
    }
    _save(root, manifest)
    _save(root, {"cycle_id": cycle, "candidates": cand}, "candidates.json")
    (root / "evidence/coverage_rejections.json").write_text("{}", encoding="utf-8")
    for name in (
        "fold_results", "candidate_metrics", "candidate_fold_results",
        "variant_fold_results", "events",
    ):
        (root / f"evidence/{name}.jsonl").write_text(
            '{"dummy": true}\n', encoding="utf-8"
        )
    before = _snapshot(root)
    reason = _verify_resume_bundle(
        root, manifest, cycle, _default_config(config)
    )
    assert reason is not None
    assert _snapshot(root) == before  # rejected verify mutates nothing


@pytest.mark.parametrize("lifecycle", [123, True, ["REJECTED"], {"x": 1}, None, "IN_VALIDATION", "approved_for_review "])
def test_nonfinal_or_nonstring_lifecycle_rejected(bundle, lifecycle):
    manifest = _load(bundle)
    manifest["candidates"][0]["lifecycle"] = lifecycle
    _save(bundle, manifest)
    _sync_candidates(bundle, manifest)
    assert _verify(bundle) is not None


@pytest.mark.parametrize(
    "tamper",
    [
        "evidence_metric",
        "fold_sharpes",
        "ranking",
        "multiple_testing",
        "hypothesis_lifecycle",
        "coverage",
        "events",
        "registry_id_duplicate",
        "paper_eligible",
        "candidate_deleted",
        "variant_row_deleted",
        "nonfinite_metric",
    ],
)
def test_tampered_bundle_rejected(bundle, tamper):
    manifest = _load(bundle)
    if tamper == "evidence_metric":
        path = bundle / "evidence/variant_fold_results.jsonl"
        rows = [json.loads(l) for l in path.read_text().splitlines()]
        rows[0]["test_sharpe"] = 999.0
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    elif tamper == "fold_sharpes":
        manifest["candidates"][0]["fold_sharpes"] = [9.9, 9.9]
        _save(bundle, manifest); _sync_candidates(bundle, manifest)
    elif tamper == "ranking":
        manifest["ranking"] = [{"rank": 1, "candidate_id": "C-001",
                                 "hypothesis_id": "H-ALPHA-001",
                                 "lifecycle": "REJECTED", "dsr": None, "sharpe": 0.0}]
        _save(bundle, manifest); _sync_candidates(bundle, manifest)
    elif tamper == "multiple_testing":
        manifest["multiple_testing"]["n_tests"] = 1.0
        _save(bundle, manifest); _sync_candidates(bundle, manifest)
    elif tamper == "hypothesis_lifecycle":
        manifest["hypothesis_lifecycle"]["attempted"] = 1
        _save(bundle, manifest)
    elif tamper == "coverage":
        manifest["coverage_rejections"] = {"H-ALPHA-001": "forged"}
        _save(bundle, manifest)
        (bundle / "evidence/coverage_rejections.json").write_text(
            json.dumps(manifest["coverage_rejections"]))
    elif tamper == "events":
        path = bundle / "evidence/events.jsonl"
        path.write_text('{"event": "cycle_completed", "cycle_id": "' + CYCLE + '"}\n')
    elif tamper == "registry_id_duplicate":
        manifest["candidates"][1]["registry_run_id"] = manifest["candidates"][0]["registry_run_id"]
        _save(bundle, manifest); _sync_candidates(bundle, manifest)
    elif tamper == "paper_eligible":
        manifest["candidates"][0]["paper_trading_eligible"] = True
        _save(bundle, manifest); _sync_candidates(bundle, manifest)
    elif tamper == "candidate_deleted":
        manifest["candidates"] = manifest["candidates"][:-1]
        _save(bundle, manifest); _sync_candidates(bundle, manifest)
    elif tamper == "variant_row_deleted":
        path = bundle / "evidence/variant_fold_results.jsonl"
        lines = path.read_text().splitlines()[:-1]
        path.write_text("\n".join(lines) + "\n")
        manifest["variant_fold_results"] = [json.loads(l) for l in lines]
        _save(bundle, manifest)
    elif tamper == "nonfinite_metric":
        manifest["candidates"][0]["summary"]["sharpe"] = float("nan")
        _save(bundle, manifest); _sync_candidates(bundle, manifest)
    before = _snapshot(bundle)
    assert _verify(bundle) is not None, tamper
    assert _snapshot(bundle) == before


def test_synthetic_approved_for_review_exceeds_cap(bundle):
    manifest = _load(bundle)
    assert manifest["data"]["source_type"] == "synthetic"
    cand = manifest["candidates"][0]
    cand["lifecycle"] = "APPROVED_FOR_REVIEW"
    cand["rank"] = 1
    manifest["ranking"] = [{
        "rank": 1, "candidate_id": cand["candidate_id"],
        "hypothesis_id": cand["hypothesis_id"], "title": cand["title"],
        "lifecycle": "APPROVED_FOR_REVIEW", "dsr": cand["dsr"].get("dsr"),
        "sharpe": cand["summary"]["sharpe"],
        "total_return": cand["summary"]["total_return"],
        "max_drawdown": cand["summary"]["max_drawdown"],
        "pbo": cand["pbo"].get("pbo"), "stress_sharpe": cand["stress"].get("sharpe"),
    }]
    manifest["hypothesis_lifecycle"]["by_lifecycle"] = {
        "APPROVED_FOR_REVIEW": 1, "REJECTED": len(manifest["candidates"]) - 1,
    }
    _save(bundle, manifest)
    _sync_candidates(bundle, manifest)
    reason = _verify(bundle)
    assert reason is not None and "cap" in reason


def test_failed_and_running_manifests_not_resumed(bundle):
    for status in ("FAILED", "RUNNING"):
        manifest = _load(bundle)
        manifest["status"] = status
        assert _verify(bundle, manifest) is not None


@pytest.mark.parametrize(
    "site",
    ["ranking_hypothesis", "variant_id", "variant_fold_id", "fold_result_id",
     "mt_rejected", "fold_selection", "bool_rank"],
)
def test_unhashable_bundle_values_reject_not_crash(bundle, site):
    manifest = _load(bundle)
    if site == "ranking_hypothesis":
        manifest["ranking"] = [{"rank": 1, "hypothesis_id": ["H-ALPHA-001"]}]
        _save(bundle, manifest); _sync_candidates(bundle, manifest)
    elif site in ("variant_id", "variant_fold_id"):
        path = bundle / "evidence/variant_fold_results.jsonl"
        rows = [json.loads(l) for l in path.read_text().splitlines()]
        rows[0]["variant_id" if site == "variant_id" else "fold_id"] = ["x"]
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        manifest["variant_fold_results"] = rows
        _save(bundle, manifest)
    elif site in ("fold_result_id", "fold_selection"):
        path = bundle / "evidence/fold_results.jsonl"
        rows = [json.loads(l) for l in path.read_text().splitlines()]
        rows[0]["fold_id" if site == "fold_result_id" else "selection"] = {"x": 1}
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        manifest["fold_results"] = rows
        _save(bundle, manifest)
    elif site == "mt_rejected":
        manifest["multiple_testing"]["rejected_holm_bh"] = [["H-ALPHA-001"]]
        for c in manifest["candidates"]:
            c["multiple_testing"] = manifest["multiple_testing"]
        _save(bundle, manifest); _sync_candidates(bundle, manifest)
    elif site == "bool_rank":
        manifest["candidates"][0]["rank"] = True
        _save(bundle, manifest); _sync_candidates(bundle, manifest)
    # Must return a rejection reason, never raise TypeError.
    assert _verify(bundle) is not None, site


def test_huge_integer_metric_rejects_not_crashes(bundle):
    manifest = _load(bundle)
    manifest["candidates"][0]["summary"]["sharpe"] = 10**400
    _save(bundle, manifest)
    _sync_candidates(bundle, manifest)
    assert _verify(bundle) is not None


def test_oversized_integer_literal_rejects_not_crashes(bundle):
    path = bundle / "evidence/variant_fold_results.jsonl"
    path.write_text('{"test_sharpe": ' + "9" * 5000 + "}\n", encoding="utf-8")
    assert _verify(bundle) is not None
