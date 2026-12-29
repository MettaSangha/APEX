"""Regression tests for the pre-registration/acceptance harness.

The harness must return the frozen contract *and* the resolved data metadata,
and it must refuse tampered data, row counts, or fold grids.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apex.proof.preregistration import (
    PreregistrationError,
    load_preregistration,
    validate_preregistration,
)

ROOT = Path(__file__).resolve().parents[1]
PREGRAM_PATH = ROOT / "proof" / "prereg" / "APEX-EP-0001.json"


def _load() -> dict:
    return load_preregistration(PREGRAM_PATH)


def test_load_returns_contract_and_resolved_data() -> None:
    prereg = _load()
    assert prereg["study_id"] == "APEX-EP-0001"
    assert prereg["protocol"]["folds"] == 4
    assert prereg["acceptance"]["candidate_criteria"]
    assert prereg["rows"] == 40149
    assert prereg["protocol"]["fold_bounds"] == [
        [2000, 5335],
        [5335, 8670],
        [8670, 12005],
        [12005, 13383],
    ]
    assert len(prereg["fold_bounds"]) == 4


def test_tampered_data_hash_is_rejected(tmp_path: Path) -> None:
    prereg = json.loads(PREGRAM_PATH.read_text(encoding="utf-8"))
    prereg["data"]["sha256"] = "0" * 64
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(prereg), encoding="utf-8")
    with pytest.raises(PreregistrationError, match="sha256 mismatch"):
        load_preregistration(path)


def test_tampered_row_count_is_rejected(tmp_path: Path) -> None:
    prereg = json.loads(PREGRAM_PATH.read_text(encoding="utf-8"))
    prereg["data"]["rows"] = prereg["data"]["rows"] + 1
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(prereg), encoding="utf-8")
    with pytest.raises(PreregistrationError, match="row mismatch"):
        load_preregistration(path)


def test_non_contiguous_folds_are_rejected(tmp_path: Path) -> None:
    prereg = json.loads(PREGRAM_PATH.read_text(encoding="utf-8"))
    prereg["protocol"]["fold_bounds"] = [
        [2000, 5335],
        [5400, 8670],
        [8670, 12005],
        [12005, 13383],
    ]
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(prereg), encoding="utf-8")
    with pytest.raises(PreregistrationError, match="contiguous"):
        load_preregistration(path)


def test_validate_does_not_mutate_input() -> None:
    prereg = json.loads(PREGRAM_PATH.read_text(encoding="utf-8"))
    snapshot = json.dumps(prereg, sort_keys=True)
    validate_preregistration(prereg, root=ROOT)
    assert json.dumps(prereg, sort_keys=True) == snapshot