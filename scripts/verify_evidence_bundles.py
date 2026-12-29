#!/usr/bin/env python3
"""Verify committed evidence bundles from a clean `git archive HEAD` tree.

The check deliberately ignores the working tree. CRLF/LF differences between
the checkout and committed blobs must not be able to make evidence pass. Exit 0
only if every bundle is complete, self-hashed, and its manifest payload/evidence
digests verify against the committed code.

Integrity limits: this is tamper-evident for accidental/crash corruption and for
partial re-derivation, not a signature. A local writer that can recompute the
manifest and bundle digests consistently can produce a self-consistent bundle;
only an external anchor/signature would defeat that.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import subprocess
import sys
import tarfile
import tempfile


BUNDLES = (
    "reports/economic_proof/BUNDLE.json",
    "reports/economic_sensitivity_final/zero_cost/BUNDLE.json",
    "reports/economic_sensitivity_final/high_cost/BUNDLE.json",
)


def _entries(bundle: dict) -> list[dict]:
    """Return entries exactly as stored (original separators) for the self-hash."""
    out: list[dict] = []
    for item in bundle.get("files") or []:
        if isinstance(item, dict):
            path = item.get("path") or item.get("file")
            digest = item.get("sha256") or item.get("hash")
            size = item.get("bytes")
        else:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                raise ValueError(f"bad bundle entry: {item!r}")
            path, digest = item
            size = None
        if path is None or digest is None:
            raise ValueError(f"bundle entry missing path/sha256: {item!r}")
        out.append(
            {
                "path": str(path),
                "sha256": str(digest),
                "bytes": None if size is None else int(size),
            }
        )
    return out


def _normalized(entries: list[dict]) -> list[dict]:
    return [{**entry, "path": entry["path"].replace("\\", "/")} for entry in entries]


def _canonical(entries: list[dict]) -> bytes:
    return json.dumps(entries, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _safe_relative(path: str) -> str | None:
    p = path.replace("\\", "/")
    if p.startswith("/") or ".." in p.split("/") or "\\" in p:
        return None
    return p


def _load_pipeline(root: pathlib.Path):
    """Import the pipeline from the tree being verified (archive or checkout)."""
    src = pathlib.Path(root) / "src"
    if not (src / "apex" / "tournament" / "pipeline.py").is_file():
        return None
    for name in [m for m in sys.modules if m == "apex" or m.startswith("apex.")]:
        sys.modules.pop(name, None)
    sys.path.insert(0, str(src))
    import importlib

    importlib.invalidate_caches()
    import apex.tournament.pipeline as pipeline  # noqa: E402

    return pipeline


def _verify_manifest(manifest_path: pathlib.Path, pipeline) -> list[str]:
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"MANIFEST_MALFORMED {manifest_path}: {exc}"]
    if not isinstance(manifest, dict):
        return [f"MANIFEST_NOT_OBJECT {manifest_path}"]
    status = manifest.get("status")
    if status not in {"COMPLETED", "COMPLETED_WITH_REGISTRY_WARNING"}:
        return [f"MANIFEST_NOT_COMPLETED {manifest_path}: {status}"]
    if pipeline is None:
        return [f"MANIFEST_CHECK_UNAVAILABLE {manifest_path}: pipeline not found"]
    try:
        result = pipeline.manifest_completion_status(manifest_path.parent)
    except Exception as exc:
        return [f"MANIFEST_CHECK_ERROR {manifest_path}: {exc}"]
    if not result.get("evidence_intact"):
        return [f"MANIFEST_EVIDENCE_INTACT_FALSE {manifest_path}: {result.get('reason')}"]
    return []


def verify_bundle(bundle_path: pathlib.Path, pipeline=None) -> list[str]:
    bundle_path = pathlib.Path(bundle_path).resolve()
    root = bundle_path.parent
    failures: list[str] = []
    try:
        bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"MALFORMED_BUNDLE {bundle_path}: {exc}"]
    if not isinstance(bundle, dict):
        return [f"BUNDLE_NOT_OBJECT {bundle_path}"]
    try:
        raw_entries = _entries(bundle)
        entries = _normalized(raw_entries)
    except Exception as exc:
        return [f"BUNDLE_ENTRIES_INVALID {bundle_path}: {exc}"]

    if bundle.get("file_count") != len(raw_entries):
        failures.append(
            f"FILE_COUNT_MISMATCH {bundle_path.name}: "
            f"declared={bundle.get('file_count')} actual={len(raw_entries)}"
        )
    expected_bundle_hash = hashlib.sha256(_canonical(raw_entries)).hexdigest()
    if bundle.get("bundle_sha256") != expected_bundle_hash:
        failures.append(f"BUNDLE_SHA256_MISMATCH {bundle_path.name}")

    seen: set[str] = set()
    for entry in entries:
        rel = _safe_relative(entry["path"])
        if rel is None:
            failures.append(f"UNSAFE_PATH {bundle_path.name}: {entry['path']}")
            continue
        if rel in seen:
            failures.append(f"DUPLICATE_PATH {bundle_path.name}: {rel}")
        seen.add(rel)
        fp = root / rel
        if not fp.is_file():
            failures.append(f"MISSING {bundle_path.name}:{rel}")
            continue
        got = hashlib.sha256(fp.read_bytes()).hexdigest()
        if got != entry["sha256"]:
            failures.append(f"CONTENT_MISMATCH {bundle_path.name}:{rel}")
        if entry["bytes"] is not None and fp.stat().st_size != entry["bytes"]:
            failures.append(f"SIZE_MISMATCH {bundle_path.name}:{rel}")

    # Completeness: the bundle root contains exactly the listed artifacts.
    # BUNDLE.json is the manifest and is excluded from its own file list.
    disk = {
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and p.resolve() != bundle_path
    }
    unlisted = sorted(disk - seen)
    if unlisted:
        failures.append(f"UNLISTED_FILES {bundle_path.name}: {', '.join(unlisted[:10])}")

    manifests = [
        e["path"]
        for e in entries
        if e["path"].endswith("/manifest.json") or e["path"] == "manifest.json"
    ]
    if not manifests:
        failures.append(f"MANIFEST_MISSING {bundle_path.name}")
    for rel in manifests:
        failures.extend(_verify_manifest(root / rel, pipeline))
    return failures


def _report(repo: pathlib.Path, pipeline_root: pathlib.Path, archive: bool) -> int:
    pipeline = _load_pipeline(pipeline_root)
    failures = 0
    roots = [pathlib.Path(tempfile.mkdtemp(prefix="apex_verify_"))]
    try:
        if archive:
            import shutil

            tar_path = roots[0] / "HEAD.tar"
            with tar_path.open("wb") as fh:
                subprocess.run(
                    ["git", "-C", str(repo), "archive", "HEAD"],
                    check=True,
                    stdout=fh,
                )
            with tarfile.open(tar_path) as tf:
                tf.extractall(roots[0])
            root = roots[0]
        else:
            root = repo
        for rel in BUNDLES:
            bundle_path = root / rel
            if not bundle_path.is_file():
                print(f"MISSING BUNDLE {rel}")
                failures += 1
                continue
            bundle_failures = verify_bundle(bundle_path, pipeline)
            if bundle_failures:
                failures += len(bundle_failures)
                for item in bundle_failures:
                    print(f"FAIL {item}")
            else:
                print(f"OK {rel}")
    finally:
        import shutil

        shutil.rmtree(roots[0], ignore_errors=True)
    if failures:
        print(f"RESULT: FAIL ({failures} problem(s))")
        return 1
    print("RESULT: PASS")
    return 0


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("repo", nargs="?", default=".")
    parser.add_argument(
        "--working-tree",
        action="store_true",
        help="verify the current checkout instead of git archive HEAD",
    )
    args = parser.parse_args()
    repo = pathlib.Path(args.repo).resolve()
    if args.working_tree:
        return _report(repo, repo, archive=False)
    return _report(repo, repo, archive=True)


if __name__ == "__main__":
    raise SystemExit(main())