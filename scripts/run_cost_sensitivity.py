#!/usr/bin/env python3
"""Cost-sensitivity diagnostic for a frozen economic pre-registration.

Runs the same frozen study under alternative cost assumptions and writes a
comparison table.  The base pre-registration is never modified: each preset
gets its own variant, output directory, registry, and content-addressed bundle.

The frozen base result stays the reference.  This tool answers a specific
question -- does the verdict change when transaction costs change? -- and does
not re-threshold the base study.

Scenarios are resumable: a completed manifest with a matching variant is
reused, so an interrupted sweep does not redo finished work.

Exit codes: 0 when every scenario completed and the table was written,
2 when a scenario failed to produce a manifest.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "scripts" / "run_economic_proof.py"

# Cost ladders isolate transaction costs from the rest of the frozen protocol.
# max_participation is held constant so the cap is not the variable.
PRESETS: dict[str, dict[str, float]] = {
    "zero_cost": {
        "fee_bps": 0.0,
        "spread_bps": 0.0,
        "slippage_bps": 0.0,
        "impact_coef_bps": 0.0,
        "max_participation": 0.05,
    },
    "high_cost": {
        "fee_bps": 10.0,
        "spread_bps": 10.0,
        "slippage_bps": 25.0,
        "impact_coef_bps": 50.0,
        "max_participation": 0.05,
    },
}


def make_variant(
    base: dict[str, Any],
    preset: str,
    out_root: Path,
    cycle_id: str,
) -> dict[str, Any]:
    """Return a deep copy of *base* with one cost preset and isolated artifacts."""
    if preset not in PRESETS:
        raise KeyError(f"unknown preset {preset!r}; choose from {sorted(PRESETS)}")
    variant = json.loads(json.dumps(base))
    variant["study_id"] = f"{base['study_id']}-cost-{preset}"
    variant["protocol"]["cost_model"] = dict(PRESETS[preset])
    variant["artifacts"]["output_dir"] = str(out_root / preset)
    variant["artifacts"]["registry_path"] = str(out_root / f"registry-{preset}.sqlite3")
    variant["artifacts"]["report_path"] = str(out_root / preset / "REPORT.md")
    return variant


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _failed_checks(acceptance: dict[str, Any]) -> int | None:
    checks = acceptance.get("checks")
    if isinstance(checks, dict):
        return sum(
            1
            for value in checks.values()
            if isinstance(value, dict) and value.get("status") == "FAIL"
        )
    if isinstance(checks, list):
        return sum(
            1
            for value in checks
            if isinstance(value, dict) and value.get("status") == "FAIL"
        )
    return None


def _build_row(
    preset: str,
    out_root: Path,
    cycle_id: str,
    returncode: int | None = None,
    reused: bool = False,
    stderr: str = "",
) -> dict[str, Any]:
    manifest_path = out_root / preset / cycle_id / "manifest.json"
    acceptance_path = out_root / preset / "acceptance.json"
    if not manifest_path.is_file():
        return {
            "preset": preset,
            "status": "failed",
            "returncode": returncode,
            "stderr": stderr[-2000:],
            "manifest": str(manifest_path),
        }

    manifest = _read_json(manifest_path)
    acceptance = _read_json(acceptance_path) if acceptance_path.is_file() else {}
    candidates = manifest.get("candidates") or []
    best = None
    if candidates:
        best = max(
            candidates,
            key=lambda candidate: (candidate.get("summary") or {}).get("total_return") or 0.0,
        )
    summary = (best or {}).get("summary") or {}
    manifest_status = str(manifest.get("status") or "")
    verdict = acceptance.get("verdict")
    complete = manifest_status in {"COMPLETED", "COMPLETED_WITH_REGISTRY_WARNING"} and bool(verdict)
    row = {
        "preset": preset,
        "status": "completed" if complete else "incomplete",
        "returncode": returncode,
        "manifest_status": manifest_status,
        "verdict": verdict,
        "best_candidate": (best or {}).get("candidate_id") if complete else None,
        "best_net_return": summary.get("total_return") if complete else None,
        "best_sharpe": summary.get("sharpe") if complete else None,
        "n_candidates": len(candidates),
        "failed_checks": _failed_checks(acceptance) if complete else None,
        "manifest": str(manifest_path),
        "acceptance": str(acceptance_path),
    }
    if reused:
        row["reused"] = True
    return row


def _existing_row(preset: str, out_root: Path, cycle_id: str) -> dict[str, Any] | None:
    manifest_path = out_root / preset / cycle_id / "manifest.json"
    acceptance_path = out_root / preset / "acceptance.json"
    if not manifest_path.is_file() or not acceptance_path.is_file():
        return None
    if _read_json(manifest_path).get("status") != "COMPLETED":
        return None
    return _build_row(preset, out_root, cycle_id, reused=True)


def run_scenario(
    base: dict[str, Any],
    preset: str,
    out_root: Path,
    cycle_id: str,
    runner: Path = RUNNER,
    timeout: float | None = None,
    resume: bool = True,
) -> dict[str, Any]:
    """Run one preset and return a summary row (never raises for a non-positive verdict)."""
    variant = make_variant(base, preset, out_root, cycle_id)
    variants_dir = out_root / "variants"
    variant_path = variants_dir / f"{preset}.json"

    if resume and variant_path.is_file() and _read_json(variant_path) == variant:
        existing = _existing_row(preset, out_root, cycle_id)
        if existing is not None:
            return existing

    _write_json(variant_path, variant)

    proc = subprocess.run(
        [
            sys.executable,
            str(runner),
            "--prereg",
            str(variant_path),
            "--cycle-id",
            cycle_id,
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return _build_row(
        preset,
        out_root,
        cycle_id,
        returncode=proc.returncode,
        stderr=proc.stderr or "",
    )


def summarize(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Stable, printable rows; keeps the runner's raw values in summary.json."""
    return [
        {
            "preset": row.get("preset"),
            "status": row.get("status"),
            "verdict": row.get("verdict"),
            "best_candidate": row.get("best_candidate"),
            "best_net_return": row.get("best_net_return"),
            "best_sharpe": row.get("best_sharpe"),
            "n_candidates": row.get("n_candidates"),
            "failed_checks": row.get("failed_checks"),
            "reused": row.get("reused", False),
        }
        for row in rows
    ]


def render_markdown(study_id: str, rows: list[dict[str, Any]]) -> str:
    lines = [
        f"# Cost sensitivity — {study_id}",
        "",
        "Same frozen protocol, fold grid, data, and acceptance criteria; only",
        "`protocol.cost_model` changes per preset.  The base frozen result is",
        "the reference (see the EP bundle); this table isolates cost assumptions.",
        "",
        "| Preset | Status | Verdict | Best candidate | Net return | Sharpe | Failed checks | Reused |",
        "|---|---|---|---|---|---|---|---|",
    ]

    def fmt(value: Any, digits: int = 6) -> str:
        return "" if value is None else f"{float(value):.{digits}f}"

    for row in rows:
        lines.append(
            "| {preset} | {status} | {verdict} | {best} | {ret} | {sharpe} | {failed} | {reused} |".format(
                preset=row.get("preset"),
                status=row.get("status"),
                verdict=row.get("verdict") or "",
                best=row.get("best_candidate") or "",
                ret=fmt(row.get("best_net_return")),
                sharpe=fmt(row.get("best_sharpe")),
                failed="" if row.get("failed_checks") is None else row["failed_checks"],
                reused="yes" if row.get("reused") else "",
            )
        )
    lines.extend(
        [
            "",
            "A verdict change across presets is evidence about cost sensitivity;",
            "no preset changes the frozen hypotheses, data, or gates.",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="proof/prereg/APEX-EP-0001.json")
    parser.add_argument("--presets", default="zero_cost,high_cost")
    parser.add_argument("--out", default="reports/economic_sensitivity")
    parser.add_argument("--runner", default=str(RUNNER))
    parser.add_argument("--cycle-prefix", default="SENS")
    parser.add_argument("--timeout", type=float, default=None)
    parser.add_argument(
        "--no-resume",
        action="store_true",
        help="rerun scenarios even when a completed manifest with the same variant exists",
    )
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="write summary.json/SENSITIVITY.md from existing manifests without rerunning",
    )
    args = parser.parse_args(argv)

    base_path = (ROOT / args.base).resolve()
    out_root = (ROOT / args.out).resolve()
    base = _read_json(base_path)
    presets = [name.strip() for name in args.presets.split(",") if name.strip()]
    unknown = [name for name in presets if name not in PRESETS]
    if unknown:
        print(f"unknown presets: {unknown}; choose from {sorted(PRESETS)}", file=sys.stderr)
        return 2

    rows: list[dict[str, Any]] = []
    for preset in presets:
        cycle_id = f"{args.cycle_prefix}-{preset}"
        if args.summary_only:
            row = _existing_row(preset, out_root, cycle_id) or _build_row(
                preset, out_root, cycle_id
            )
        else:
            print(f"running preset {preset} ({cycle_id}) ...", flush=True)
            row = run_scenario(
                base,
                preset,
                out_root,
                cycle_id,
                runner=Path(args.runner),
                timeout=args.timeout,
                resume=not args.no_resume,
            )
        rows.append(row)
        print(
            f"  {row['status']}: verdict={row.get('verdict')} "
            f"best={row.get('best_candidate')} return={row.get('best_net_return')}"
            + (" (reused)" if row.get("reused") else ""),
            flush=True,
        )

    summary = summarize(rows)
    _write_json(out_root / "summary.json", {"study_id": base["study_id"], "presets": summary})
    (out_root / "SENSITIVITY.md").write_text(
        render_markdown(base["study_id"], summary), encoding="utf-8"
    )

    print(f"\n{out_root / 'SENSITIVITY.md'}", flush=True)
    failed = [row for row in rows if row.get("status") != "completed"]
    if failed:
        print(f"{len(failed)} scenario(s) failed to produce a manifest", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())