"""Run a pre-registered economic proof on frozen data and evaluate acceptance.

The flow is intentionally strict:

1. load and validate the frozen pre-registration (data hash, row counts,
   symbol set, panel fingerprint, contiguous fold grid);
2. run the tournament with that exact cost/risk configuration and fold grid;
3. evaluate the produced manifest against the frozen acceptance criteria;
4. write the acceptance report and a content-addressed bundle manifest.

No live-trading path is involved: this is research/paper only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

# Run from a checkout even when a stale editable install shadows apex with a
# sibling worktree (the failure mode that made pytest collect the wrong tree).
import importlib

_SRC = ROOT / "src"
_EXPECTED = (_SRC / "apex" / "__init__.py").resolve()
_STANDARD_RESOLVERS = {"BuiltinImporter", "PathFinder", "FrozenImporter"}


def _ensure_local_apex() -> None:
    if str(_SRC) in sys.path:
        sys.path.remove(str(_SRC))
    sys.path.insert(0, str(_SRC))
    for finder in list(sys.meta_path):
        cls = type(finder)
        if cls.__name__ in _STANDARD_RESOLVERS or cls.__module__.startswith(
            "_frozen_importlib"
        ):
            continue
        try:
            spec = finder.find_spec("apex")
        except Exception:
            continue
        if spec is not None and spec.origin and Path(spec.origin).resolve() != _EXPECTED:
            sys.meta_path.remove(finder)
    for name in [m for m in sys.modules if m == "apex" or m.startswith("apex.")]:
        del sys.modules[name]
    importlib.invalidate_caches()
    import apex as repo_apex

    if Path(repo_apex.__file__).resolve() != _EXPECTED:
        raise RuntimeError(
            f"apex resolves outside this checkout: {repo_apex.__file__} "
            f"(expected {_EXPECTED})"
        )


_ensure_local_apex()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _bundle(root: Path) -> dict[str, Any]:
    files = sorted(path for path in root.rglob("*") if path.is_file() and path.name != "BUNDLE.json")
    entries = [
        {"path": str(path.relative_to(root)), "sha256": _sha256_file(path), "bytes": path.stat().st_size}
        for path in files
    ]
    return {
        "root": str(root),
        "file_count": len(entries),
        "bundle_sha256": hashlib.sha256(
            json.dumps(entries, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
        "files": entries,
    }


def _config_from_prereg(prereg: dict[str, Any], cycle_id: str) -> dict[str, Any]:
    protocol = prereg["protocol"]
    return {
        "cycle": 20261228,
        "cycle_id": cycle_id,
        "experiment_name": prereg["study_id"],
        "registry_path": str(ROOT / prereg["artifacts"]["registry_path"]),
        "output_dir": str(ROOT / prereg["artifacts"]["output_dir"]),
        "data_path": str(ROOT / prereg["data"]["path"]),
        "synthetic": bool(prereg["data"].get("synthetic", False)),
        "folds": int(protocol["folds"]),
        "fold_bounds": [list(pair) for pair in protocol["fold_bounds"]],
        "min_test_bars": int(protocol["min_test_bars"]),
        "embargo": int(protocol["embargo_bars"]),
        "bootstrap_n": int(protocol["bootstrap_n"]),
        "bootstrap_block": int(protocol["bootstrap_block"]),
        "seed": int(protocol["seed"]),
        "cost_model": dict(protocol["cost_model"]),
        "risk_config": {
            "max_weight": 1.0,
            "max_leverage": 1.0,
            "allow_short": False,
            "drawdown_stop": 0.2,
        },
        "cost_stress_multiplier": 2.0,
        "min_validation_dsr": float(protocol["min_validation_dsr"]),
        "max_pbo": float(protocol["max_pbo"]),
        "max_drawdown": float(protocol["max_drawdown"]),
        "min_stress_sharpe": float(protocol["min_stress_sharpe"]),
        "min_fold_sharpe": float(protocol["min_fold_sharpe"]),
        "min_folds": int(protocol["min_folds"]),
        "allow_paper_trading": False,
        "approve_for_review": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prereg", default="proof/prereg/APEX-EP-0001.json")
    parser.add_argument("--cycle-id", default=None)
    parser.add_argument("--skip-run", action="store_true", help="evaluate an existing manifest")
    args = parser.parse_args(argv)

    from apex.proof.acceptance import evaluate_acceptance, render_report
    from apex.proof.preregistration import load_preregistration
    from apex.tournament.pipeline import run_cycle

    prereg = load_preregistration(args.prereg, root=ROOT)
    cycle_id = args.cycle_id or f"EP-{prereg['study_id'].split('-')[-1]}-{prereg['protocol']['seed']}"
    output_root = ROOT / prereg["artifacts"]["output_dir"]
    manifest_path = output_root / cycle_id / "manifest.json"

    if not args.skip_run:
        config = _config_from_prereg(prereg, cycle_id)
        run_cycle(config)
    if not manifest_path.is_file():
        print(f"missing manifest: {manifest_path}", file=sys.stderr)
        return 2

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    # Bind the evaluation to the frozen contract: the manifest's own data
    # section is self-referential and must not be the source of the fingerprint
    # or the fold grid the study is judged against.
    data_metadata = {
        "fingerprint": str(prereg["data"]["fingerprint"]),
        "fold_bounds": [list(pair) for pair in prereg["protocol"]["fold_bounds"]],
    }
    acceptance = evaluate_acceptance(manifest, prereg, data_metadata=data_metadata)

    report_path = output_root / "REPORT.md"
    report_path.write_text(render_report(acceptance), encoding="utf-8")
    (output_root / "acceptance.json").write_text(
        json.dumps(acceptance, indent=2, sort_keys=True, default=str), encoding="utf-8"
    )
    bundle = _bundle(output_root)
    (output_root / "BUNDLE.json").write_text(
        json.dumps(bundle, indent=2, sort_keys=True, default=str), encoding="utf-8"
    )

    print(f"study: {prereg['study_id']} ({prereg['_sha256'][:16]})")
    print(f"manifest: {manifest_path}")
    print(f"verdict: {acceptance.get('verdict')}")
    print(f"bundle: {output_root / 'BUNDLE.json'} sha256={bundle['bundle_sha256'][:32]}... files={bundle['file_count']}")
    failures = [
        check for check in acceptance.get("checks", []) if check.get("status") == "FAIL"
    ]
    for check in failures[:20]:
        print(f"  FAIL {check.get('id')}: {check.get('detail')}")
    return 0 if acceptance.get("verdict") in {"POSITIVE", "POSITIVE_MULTI"} else 1


if __name__ == "__main__":
    raise SystemExit(main())