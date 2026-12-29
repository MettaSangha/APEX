#!/usr/bin/env python3
"""Verify committed evidence bundles from a clean `git archive HEAD` tree.

The check deliberately ignores the working tree. CRLF/LF differences between
the checkout and committed blobs must not be able to make evidence pass.
Exit 0 only if every bundle is complete and every hash matches.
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


def entries(bundle: dict) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for item in bundle.get("files") or []:
        if isinstance(item, dict):
            path = item.get("path") or item.get("file")
            digest = item.get("sha256") or item.get("hash")
        else:
            path, digest = item
        out.append((str(path).replace("\\", "/"), str(digest)))
    return out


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
        failures = 0
        for rel in BUNDLES:
            bundle_path = repo / rel
            if not bundle_path.exists():
                print(f"MISSING BUNDLE {rel}")
                failures += 1
                continue
            bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
            base = bundle_path.parent
            ok = missing = mismatch = 0
            for path, expected in entries(bundle):
                fp = base / path
                if not fp.exists():
                    missing += 1
                    print(f"MISSING {rel}::{path}")
                    continue
                got = hashlib.sha256(fp.read_bytes()).hexdigest()
                if got == expected:
                    ok += 1
                else:
                    mismatch += 1
                    print(f"MISMATCH {rel}::{path}")
            print(
                f"{rel}: ok={ok} missing={missing} "
                f"mismatch={mismatch} total={ok + missing + mismatch}"
            )
            failures += missing + mismatch
        if failures:
            print(f"RESULT: FAIL ({failures} problem(s))")
            return 1
        print("RESULT: PASS")
        return 0
    failures = 0
    with tempfile.TemporaryDirectory(prefix="apex_verify_") as td:
        tar_path = pathlib.Path(td) / "HEAD.tar"
        with tar_path.open("wb") as fh:
            subprocess.run(
                ["git", "-C", str(repo), "archive", "HEAD"],
                check=True,
                stdout=fh,
            )
        with tarfile.open(tar_path) as tf:
            tf.extractall(td)
        root = pathlib.Path(td)

        for rel in BUNDLES:
            bundle_path = root / rel
            if not bundle_path.exists():
                print(f"MISSING BUNDLE {rel}")
                failures += 1
                continue
            bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
            base = bundle_path.parent
            ok = missing = mismatch = 0
            for path, expected in entries(bundle):
                fp = base / path
                if not fp.exists():
                    missing += 1
                    print(f"MISSING {rel}::{path}")
                    continue
                got = hashlib.sha256(fp.read_bytes()).hexdigest()
                if got == expected:
                    ok += 1
                else:
                    mismatch += 1
                    print(f"MISMATCH {rel}::{path}")
            print(
                f"{rel}: ok={ok} missing={missing} "
                f"mismatch={mismatch} total={ok + missing + mismatch}"
            )
            failures += missing + mismatch

    if failures:
        print(f"RESULT: FAIL ({failures} problem(s))")
        return 1
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())