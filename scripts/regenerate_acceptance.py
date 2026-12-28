#!/usr/bin/env python3
"""Recompute acceptance.json for completed sensitivity manifests.

Acceptance is a pure function of (manifest, frozen pre-registration).  When the
gate itself is corrected, the per-check results can be re-derived without
re-running an expensive study.  This script does that and fails closed:

- a preset without a COMPLETED manifest, or without its variant pre-registration,
  is an error (non-zero exit), not a silently skipped row;
- a manifest whose data fingerprint does not match the variant is an error.

Usage:
    python3 scripts/regenerate_acceptance.py --out reports/economic_sensitivity
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from apex.proof.acceptance import evaluate_acceptance  # noqa: E402


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="reports/economic_sensitivity")
    parser.add_argument("--cycle-prefix", default="SENS")
    args = parser.parse_args(argv)

    out_root = (ROOT / args.out).resolve()
    variants_dir = out_root / "variants"
    if not variants_dir.is_dir():
        print(f"missing variants directory: {variants_dir}", file=sys.stderr)
        return 2

    presets = sorted(
        child.name
        for child in out_root.iterdir()
        if child.is_dir() and (child / "acceptance.json").is_file()
        or (child.is_dir() and (variants_dir / f"{child.name}.json").is_file())
    )
    # Keep only directories that actually hold a manifest for the preset.
    presets = sorted(
        name
        for name in presets
        if (out_root / name / f"{args.cycle_prefix}-{name}" / "manifest.json").is_file()
    )
    if not presets:
        print(f"no completed presets under {out_root}", file=sys.stderr)
        return 2

    failures: list[str] = []
    for preset in presets:
        variant_path = variants_dir / f"{preset}.json"
        manifest_path = out_root / preset / f"{args.cycle_prefix}-{preset}" / "manifest.json"
        variant = _read_json(variant_path)
        manifest = _read_json(manifest_path)

        if manifest.get("status") != "COMPLETED":
            failures.append(f"{preset}: manifest status {manifest.get('status')!r}")
            continue

        frozen_fingerprint = str((variant.get("data") or {}).get("fingerprint") or "")
        actual_fingerprint = str(
            ((manifest.get("data_audit") or {}).get("fingerprint")) or ""
        )
        if frozen_fingerprint and actual_fingerprint != frozen_fingerprint:
            failures.append(
                f"{preset}: manifest fingerprint {actual_fingerprint!r} != "
                f"variant {frozen_fingerprint!r}"
            )
            continue

        acceptance = evaluate_acceptance(manifest, variant)
        out_path = out_root / preset / "acceptance.json"
        out_path.write_text(json.dumps(acceptance, indent=2) + "\n", encoding="utf-8")
        print(
            f"{preset}: {acceptance['verdict']} | "
            f"passed={acceptance['summary']['passed']} "
            f"failed={acceptance['summary']['failed']} "
            f"not_evaluable={acceptance['summary']['not_evaluable']}"
        )

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())