"""Regression tests for static-analysis defects in research/data helpers."""

from __future__ import annotations

import hashlib
import typing

from apex.tournament.research import _sha256_file, make_folds


def test_make_folds_type_hints_resolve() -> None:
    """Every annotation must resolve; a missing import breaks tooling that calls get_type_hints."""
    hints = typing.get_type_hints(make_folds)
    assert "fold_bounds" in hints
    assert "return" in hints


def test_sha256_file_matches_digest(tmp_path) -> None:
    payload = b"apex-canonical-digest"
    path = tmp_path / "sample.bin"
    path.write_bytes(payload)
    assert _sha256_file(str(path)) == hashlib.sha256(payload).hexdigest()