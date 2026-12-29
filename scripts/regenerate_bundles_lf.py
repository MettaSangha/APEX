#!/usr/bin/env python3
"""Rebuild the three committed evidence bundles from the LF blobs in this checkout.

The evidence content is already canonical; this script repairs only the
line-ending-dependent hashes/digests. It:

1. recomputes each manifest's evidence digest/hashes over its LF evidence files,
2. updates completion.evidence_digest and manifest_payload_digest,
3. rewrites manifest.json and BUNDLE.json with LF newlines,
4. leaves all experiment results, candidates, and rankings untouched.

Run from the repository root with the local src/ on sys.path.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from apex.tournament.pipeline import (  # noqa: E402
    _compute_evidence_digest,
    _manifest_payload_digest,
)

BUNDLES = (
    (
        ROOT / "reports/economic_proof/BUNDLE.json",
        ROOT / "reports/economic_proof/EP-0001-20261228/manifest.json",
    ),
    (
        ROOT / "reports/economic_sensitivity_final/zero_cost/BUNDLE.json",
        ROOT / "reports/economic_sensitivity_final/zero_cost/SENS-zero_cost/manifest.json",
    ),
    (
        ROOT / "reports/economic_sensitivity_final/high_cost/BUNDLE.json",
        ROOT / "reports/economic_sensitivity_final/high_cost/SENS-high_cost/manifest.json",
    ),
)


def _sha256_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json_lf(path: pathlib.Path, payload: dict) -> None:
    text = json.dumps(payload, indent=2, sort_keys=True, default=str)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def _build_bundle(bundle_path: pathlib.Path, manifest: dict) -> dict:
    root = bundle_path.parent
    files = sorted(
        (path for path in root.rglob("*") if path.is_file() and path.name != "BUNDLE.json"),
        key=lambda path: str(path.relative_to(root)),
    )
    entries = [
        {
            "path": str(path.relative_to(root)),
            "sha256": _sha256_file(path),
            "bytes": path.stat().st_size,
        }
        for path in files
    ]
    return {
        "root": manifest.get("_root_preserved", str(root)),
        "file_count": len(entries),
        "bundle_sha256": hashlib.sha256(
            json.dumps(entries, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
        "files": entries,
    }


def main() -> int:
    for bundle_path, manifest_path in BUNDLES:
        manifest_root = manifest_path.parent
        old_bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
        old_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        evidence_digest, evidence_files = _compute_evidence_digest(manifest_root)
        old_manifest["evidence_files"] = evidence_files
        old_manifest["evidence_digest"] = evidence_digest
        old_manifest.setdefault("completion", {})["evidence_digest"] = evidence_digest
        old_manifest["manifest_payload_digest"] = _manifest_payload_digest(old_manifest)
        _write_json_lf(manifest_path, old_manifest)

        bundle = _build_bundle(bundle_path, {"_root_preserved": old_bundle.get("root", str(bundle_path.parent))})
        _write_json_lf(bundle_path, bundle)

        print(f"=== {bundle_path.relative_to(ROOT)}")
        print(f"  manifest: {manifest_path.relative_to(ROOT)}")
        print(f"  evidence_digest: {old_manifest['evidence_digest']}")
        print(f"  evidence_files: {len(evidence_files)}")
        print(f"  manifest_payload_digest: {old_manifest['manifest_payload_digest']}")
        print(f"  bundle_sha256: {bundle['bundle_sha256']}")
        print(f"  files: {bundle['file_count']}")

    print("RESULT: bundles regenerated from LF blobs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())