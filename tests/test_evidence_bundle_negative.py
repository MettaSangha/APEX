"""Negative tests for committed evidence-bundle verification.

The verifier must fail closed on accidental corruption and partial
re-derivation. A fully self-consistent re-derivation by a local writer that can
recompute every digest is not detectable without an external anchor; that
limitation is documented in the verifier docstring.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import verify_evidence_bundles as verifier  # noqa: E402

PIPELINE = verifier._load_pipeline(ROOT)

BUNDLES = (
    ROOT / "reports/economic_proof/BUNDLE.json",
    ROOT / "reports/economic_sensitivity_final/zero_cost/BUNDLE.json",
    ROOT / "reports/economic_sensitivity_final/high_cost/BUNDLE.json",
)


def _copy_bundle(tmp_path: Path, bundle: Path) -> Path:
    dst = tmp_path / bundle.parent.name
    import shutil

    shutil.copytree(bundle.parent, dst)
    return dst / bundle.name


def _write_bundle(bundle: dict, bundle_path: Path) -> None:
    entries = [
        {
            "path": str(item["path"]).replace("\\", "/"),
            "sha256": item["sha256"],
            "bytes": item.get("bytes"),
        }
        for item in bundle["files"]
    ]
    bundle["files"] = entries
    bundle["file_count"] = len(entries)
    bundle["bundle_sha256"] = hashlib.sha256(
        json.dumps(entries, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    bundle_path.write_text(
        json.dumps(bundle, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


@pytest.mark.parametrize("bundle_path", BUNDLES, ids=[path.parent.name for path in BUNDLES])
def test_real_bundles_pass(bundle_path: Path) -> None:
    failures = verifier.verify_bundle(bundle_path, PIPELINE)
    assert failures == [], failures


def test_corrupt_content_rejected(tmp_path: Path) -> None:
    bundle = _copy_bundle(tmp_path, ROOT / "reports/economic_proof/BUNDLE.json")
    target = bundle.parent / "REPORT.md"
    data = target.read_bytes()
    target.write_bytes(data[:-1] + bytes([data[-1] ^ 0xFF]))
    failures = verifier.verify_bundle(bundle, PIPELINE)
    assert any("CONTENT_MISMATCH" in item for item in failures), failures


def test_missing_listed_file_rejected(tmp_path: Path) -> None:
    bundle = _copy_bundle(tmp_path, ROOT / "reports/economic_proof/BUNDLE.json")
    (bundle.parent / "REPORT.md").unlink()
    failures = verifier.verify_bundle(bundle, PIPELINE)
    assert any("MISSING" in item for item in failures), failures


def test_manifest_tamper_rejected(tmp_path: Path) -> None:
    bundle = _copy_bundle(tmp_path, ROOT / "reports/economic_proof/BUNDLE.json")
    manifest = bundle.parent / "EP-0001-20261228/manifest.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["status"] = "TAMPERED"
    manifest.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    failures = verifier.verify_bundle(bundle, PIPELINE)
    assert failures, "tampering with a listed manifest must fail closed"


def test_bundle_metadata_tamper_rejected(tmp_path: Path) -> None:
    bundle = _copy_bundle(tmp_path, ROOT / "reports/economic_proof/BUNDLE.json")
    payload = json.loads(bundle.read_text(encoding="utf-8"))
    payload["bundle_sha256"] = "0" * 64
    bundle.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    failures = verifier.verify_bundle(bundle, PIPELINE)
    assert any("BUNDLE_SHA256_MISMATCH" in item for item in failures), failures


def test_file_count_tamper_rejected(tmp_path: Path) -> None:
    bundle = _copy_bundle(tmp_path, ROOT / "reports/economic_proof/BUNDLE.json")
    payload = json.loads(bundle.read_text(encoding="utf-8"))
    payload["file_count"] = int(payload["file_count"]) + 1
    bundle.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    failures = verifier.verify_bundle(bundle, PIPELINE)
    assert any("FILE_COUNT_MISMATCH" in item for item in failures), failures


def test_removed_entry_with_updated_metadata_rejected(tmp_path: Path) -> None:
    bundle = _copy_bundle(tmp_path, ROOT / "reports/economic_proof/BUNDLE.json")
    payload = json.loads(bundle.read_text(encoding="utf-8"))
    # Remove the last entry (acceptance.json) but leave the file on disk and
    # repair the bundle metadata; completeness must still reject it.
    payload["files"] = payload["files"][:-1]
    _write_bundle(payload, bundle)
    failures = verifier.verify_bundle(bundle, PIPELINE)
    assert any("UNLISTED_FILES" in item for item in failures), failures


def test_extra_unlisted_file_rejected(tmp_path: Path) -> None:
    bundle = _copy_bundle(tmp_path, ROOT / "reports/economic_proof/BUNDLE.json")
    (bundle.parent / "extra.txt").write_text("not in bundle\n", encoding="utf-8")
    failures = verifier.verify_bundle(bundle, PIPELINE)
    assert any("UNLISTED_FILES" in item for item in failures), failures


def test_path_traversal_rejected(tmp_path: Path) -> None:
    bundle = _copy_bundle(tmp_path, ROOT / "reports/economic_proof/BUNDLE.json")
    payload = json.loads(bundle.read_text(encoding="utf-8"))
    payload["files"].append({"path": "../evil.txt", "sha256": "0" * 64, "bytes": 0})
    _write_bundle(payload, bundle)
    failures = verifier.verify_bundle(bundle, PIPELINE)
    assert any("UNSAFE_PATH" in item for item in failures), failures


def test_malformed_bundle_json_rejected(tmp_path: Path) -> None:
    bundle = _copy_bundle(tmp_path, ROOT / "reports/economic_proof/BUNDLE.json")
    bundle.write_text("{not json", encoding="utf-8")
    failures = verifier.verify_bundle(bundle, PIPELINE)
    assert any("MALFORMED_BUNDLE" in item for item in failures), failures