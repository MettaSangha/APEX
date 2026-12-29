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
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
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
    row.update(_ranking(manifest))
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


def _sweep_path(out_root: Path) -> Path:
    """Record which presets a sweep was asked for, so summaries cannot drop any."""
    return out_root / "sweep.json"


def _write_sweep(out_root: Path, study_id: str, presets: list[str]) -> None:
    _write_json(
        _sweep_path(out_root),
        {
            "study_id": study_id,
            "presets": presets,
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
    )


def _read_sweep(out_root: Path) -> dict[str, Any] | None:
    path = _sweep_path(out_root)
    if not path.is_file():
        return None
    try:
        payload = _read_json(path)
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _not_run_row(preset: str, out_root: Path, cycle_id: str, reason: str) -> dict[str, Any]:
    return {
        "preset": preset,
        "status": "not_run",
        "verdict": None,
        "best_candidate": None,
        "best_net_return": None,
        "best_sharpe": None,
        "n_candidates": 0,
        "failed_checks": None,
        "manifest": str(out_root / preset / cycle_id / "manifest.json"),
        "reason": reason,
    }


def _discover_presets(out_root: Path, cycle_prefix: str) -> list[str]:
    """Presets that have an actual run directory under *out_root*."""
    if not out_root.is_dir():
        return []
    found: list[str] = []
    for child in sorted(out_root.iterdir()):
        if not child.is_dir() or child.name not in PRESETS:
            continue
        if (child / f"{cycle_prefix}-{child.name}" / "manifest.json").is_file():
            found.append(child.name)
    return found


def _preset_list(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    return [name.strip() for name in raw.split(",") if name.strip()]


def _resolve_presets(
    out_root: Path, cycle_prefix: str, requested: list[str] | None, summary_only: bool
) -> list[str]:
    """Decide the preset set for a summary.

    An explicit ``--presets`` is the request.  Otherwise the sweep record wins,
    then presets that actually have a manifest on disk -- never a hardcoded
    subset, so a summary cannot silently drop half the study.
    """
    if requested is not None:
        return list(dict.fromkeys(requested))
    if summary_only:
        sweep = _read_sweep(out_root)
        if sweep and isinstance(sweep.get("presets"), list):
            return list(dict.fromkeys(sweep["presets"]))
        return _discover_presets(out_root, cycle_prefix)
    return list(PRESETS)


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
        check=False,  # the runner's exit code is a verdict, read below
    )
    return _build_row(
        preset,
        out_root,
        cycle_id,
        returncode=proc.returncode,
        stderr=proc.stderr or "",
    )


def _is_flat(candidate: dict[str, Any]) -> bool:
    """A candidate with no measurable activity: flat book, zero return/Sharpe/DD.

    Such a candidate can hold the maximum net return by default when every active
    candidate loses money.  Presenting it as the "best" candidate would report a
    cost floor as if it were robustness, so it is ranked separately.
    """
    summary = candidate.get("summary") or {}
    for key in ("total_return", "sharpe", "max_drawdown"):
        value = summary.get(key)
        if value is not None and abs(float(value)) > 1e-12:
            return False
    fold_sharpes = candidate.get("fold_sharpes") or []
    if fold_sharpes and any(abs(float(value)) > 1e-12 for value in fold_sharpes):
        return False
    return True


def _ranking(manifest: dict[str, Any]) -> dict[str, Any]:
    """Rank candidates, separating flat books from active ones and admissible from rejected."""
    candidates = manifest.get("candidates") or []

    def best(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not rows:
            return None
        return max(
            rows,
            key=lambda candidate: (candidate.get("summary") or {}).get("total_return") or 0.0,
        )

    active = [candidate for candidate in candidates if not _is_flat(candidate)]
    flat = [candidate for candidate in candidates if _is_flat(candidate)]
    admissible = [
        candidate
        for candidate in candidates
        if str(candidate.get("lifecycle") or "") != "REJECTED"
    ]
    top = best(candidates)
    best_active = best(active)
    best_admissible = best(admissible)
    return {
        "n_candidates": len(candidates),
        "n_active": len(active),
        "n_flat": len(flat),
        "flat_candidate_ids": [candidate.get("candidate_id") for candidate in flat],
        "best_candidate": (top or {}).get("candidate_id"),
        "best_net_return": ((top or {}).get("summary") or {}).get("total_return"),
        "best_admissible": (best_admissible or {}).get("candidate_id"),
        "best_admissible_net_return": ((best_admissible or {}).get("summary") or {}).get("total_return"),
        "best_active_candidate": (best_active or {}).get("candidate_id"),
        "best_active_net_return": ((best_active or {}).get("summary") or {}).get("total_return"),
        "no_admissible": not admissible,
    }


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
            "reason": row.get("reason"),
            "reused": row.get("reused", False),
            "best_admissible": row.get("best_admissible"),
            "best_admissible_net_return": row.get("best_admissible_net_return"),
            "best_active_candidate": row.get("best_active_candidate"),
            "best_active_net_return": row.get("best_active_net_return"),
            "flat_candidate_ids": row.get("flat_candidate_ids", []),
            "no_admissible": bool(row.get("no_admissible")),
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
        "| Preset | Status | Verdict | Best candidate | Best admissible | Net return | Sharpe | Flat candidates | Failed checks | Reused |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]

    def fmt(value: Any, digits: int = 6) -> str:
        return "" if value is None else f"{float(value):.{digits}f}"

    for row in rows:
        flat_ids = row.get("flat_candidate_ids") or []
        best = row.get("best_candidate") or ""
        lines.append(
            "| {preset} | {status} | {verdict} | {best} | {adm} | {ret} | {sharpe} | {flat} | {failed} | {reused} |".format(
                preset=row.get("preset"),
                status=row.get("status"),
                verdict=row.get("verdict") or "",
                best=best,
                adm=row.get("best_admissible") or ("none" if row.get("no_admissible") else ""),
                ret=fmt(row.get("best_net_return")),
                sharpe=fmt(row.get("best_sharpe")),
                flat=", ".join(str(item) for item in flat_ids) if flat_ids else "-",
                failed="" if row.get("failed_checks") is None else row["failed_checks"],
                reused="yes" if row.get("reused") else "",
            )
        )

    # A flat book can hold the maximum net return when every active candidate
    # loses money.  Say so explicitly instead of letting a zero read as robustness.
    for row in rows:
        flat_ids = [str(item) for item in (row.get("flat_candidate_ids") or [])]
        if str(row.get("best_candidate") or "") not in flat_ids:
            continue
        sentences = [
            f"- **{row.get('preset')}**: "
            + (
                "no admissible candidate. "
                if row.get("no_admissible")
                else "the top net return is a flat/no-trade book. "
            ),
            f"The highest net return is {row.get('best_candidate')} "
            f"({fmt(row.get('best_net_return'))}) with no measurable activity. ",
        ]
        if row.get("best_active_candidate"):
            sentences.append(
                f"The best active candidate is {row.get('best_active_candidate')} "
                f"({fmt(row.get('best_active_net_return'))}). "
            )
        sentences.append("A zero here is a cost floor, not evidence of robustness.")
        lines.append("".join(sentences))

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
    parser.add_argument(
        "--presets",
        default=None,
        help="comma-separated presets; default: every known preset "
        "(or the sweep record / discovered runs with --summary-only)",
    )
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
    requested = _resolve_presets(
        out_root, args.cycle_prefix, _preset_list(args.presets), args.summary_only
    )
    unknown = [name for name in requested if name not in PRESETS]
    if unknown:
        print(f"unknown presets: {unknown}; choose from {sorted(PRESETS)}", file=sys.stderr)
        return 2

    rows: list[dict[str, Any]] = []
    if args.summary_only:
        # A summary is only meaningful for the presets the sweep was asked for.
        # Missing evidence becomes an explicit "not_run" row instead of vanishing.
        for preset in requested:
            cycle_id = f"{args.cycle_prefix}-{preset}"
            row = _existing_row(preset, out_root, cycle_id)
            if row is not None:
                # Re-deriving a summary does not execute anything, so the row did
                # not "reuse" a result from an earlier invocation of this sweep.
                row["reused"] = False
            if row is None:
                manifest_path = out_root / preset / cycle_id / "manifest.json"
                if not manifest_path.is_file():
                    row = _not_run_row(
                        preset,
                        out_root,
                        cycle_id,
                        "no manifest for this preset; it was not completed",
                    )
                else:
                    row = _build_row(preset, out_root, cycle_id)
            rows.append(row)
            print(
                f"  {row['status']}: verdict={row.get('verdict')} "
                f"best={row.get('best_candidate')} return={row.get('best_net_return')}",
                flush=True,
            )
    else:
        _write_sweep(out_root, base["study_id"], requested)
        for preset in requested:
            cycle_id = f"{args.cycle_prefix}-{preset}"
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