"""Pre-registration handling for APEX economic-proof studies.

A pre-registration is a frozen contract: data identity, protocol, acceptance
criteria, and non-goals.  The harness refuses to run a study whose data hash
or fold grid does not match the frozen file.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, cast

import pandas as pd

from apex.backtest.panel import build_panel

REQUIRED_TOP = {
    "study_id",
    "title",
    "version",
    "created_at",
    "data",
    "protocol",
    "acceptance",
    "artifacts",
}
REQUIRED_DATA = {
    "path",
    "sha256",
    "rows",
    "bars_per_symbol",
    "symbols",
    "timeframe",
    "start_ms",
    "end_ms",
    "synthetic",
}
REQUIRED_PROTOCOL = {
    "folds",
    "fold_bounds",
    "embargo_bars",
    "min_test_bars",
    "bootstrap_n",
    "bootstrap_block",
    "seed",
    "cost_model",
    "min_validation_dsr",
    "max_pbo",
    "min_folds",
    "pbo_min_folds",
    "min_positive_folds",
}
REQUIRED_ACCEPTANCE = {"decision_rule", "candidate_criteria", "study_criteria", "falsification"}
REQUIRED_ARTIFACTS = {"output_dir", "registry_path", "report_path"}


class PreregistrationError(ValueError):
    """Raised when a pre-registration is missing, inconsistent, or unfrozen."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def payload_hash(payload: Any) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _require(mapping: dict[str, Any], keys: set[str], label: str) -> None:
    missing = sorted(keys.difference(mapping))
    if missing:
        raise PreregistrationError(f"{label} missing keys: {', '.join(missing)}")


def _as_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PreregistrationError(f"{label} must be an integer")
    return value


def _as_float(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PreregistrationError(f"{label} must be numeric")
    result = float(value)
    if result != result or result in (float("inf"), float("-inf")):
        raise PreregistrationError(f"{label} must be finite")
    return result


def _check_fold_bounds(bounds: Any, folds: int) -> list[tuple[int, int]]:
    if not isinstance(bounds, list) or len(bounds) != folds:
        raise PreregistrationError(
            f"protocol.fold_bounds must be a list of {folds} [test_start, test_end] pairs"
        )
    parsed: list[tuple[int, int]] = []
    for index, pair in enumerate(bounds, start=1):
        if not isinstance(pair, list) or len(pair) != 2:
            raise PreregistrationError(f"fold {index} must be [test_start, test_end]")
        start = _as_int(pair[0], f"fold {index} test_start")
        end = _as_int(pair[1], f"fold {index} test_end")
        if start < 0 or end <= start:
            raise PreregistrationError(f"fold {index} has invalid bounds [{start}, {end})")
        parsed.append((start, end))
    for previous, current in zip(parsed, parsed[1:]):
        if previous[1] != current[0]:
            raise PreregistrationError(
                "fold test windows must be contiguous: "
                f"fold {parsed.index(previous) + 1} ends {previous[1]}, "
                f"fold {parsed.index(current) + 1} starts {current[0]}"
            )
    return parsed


def verify_data(prereg: dict[str, Any], root: Path | None = None) -> dict[str, Any]:
    """Verify the pinned data file, row count, and panel fingerprint."""
    data = prereg["data"]
    root = Path(root) if root is not None else Path(__file__).resolve().parents[3]
    path = Path(data["path"])
    if not path.is_absolute():
        path = root / path
    if not path.is_file():
        raise PreregistrationError(f"data file not found: {path}")
    digest = sha256_file(path)
    if digest != data["sha256"]:
        raise PreregistrationError(
            f"data sha256 mismatch: file={digest} frozen={data['sha256']}"
        )
    frame = pd.read_csv(path)
    expected_rows = _as_int(data["rows"], "data.rows")
    if len(frame) != expected_rows:
        raise PreregistrationError(
            f"data row mismatch: file={len(frame)} frozen={expected_rows}"
        )
    symbols = [str(symbol) for symbol in data["symbols"]]
    if frame["symbol"].nunique() != len(symbols):
        raise PreregistrationError("data symbol set does not match the frozen list")
    counts = frame.groupby("symbol").size().to_dict()
    for symbol in symbols:
        if int(counts.get(symbol, 0)) != _as_int(data["bars_per_symbol"], "data.bars_per_symbol"):
            raise PreregistrationError(f"data bar count mismatch for {symbol}")
    if bool(data["synthetic"]):
        raise PreregistrationError("a pre-registration may not pin synthetic data as market evidence")
    panel = build_panel(frame)
    fingerprint = str(panel.provenance["fingerprint"])
    if fingerprint != data.get("fingerprint"):
        raise PreregistrationError(
            f"panel fingerprint mismatch: computed={fingerprint} frozen={data.get('fingerprint')}"
        )
    return {
        "path": str(path),
        "sha256": digest,
        "rows": int(len(frame)),
        "panel_length": int(len(panel)),
        "fingerprint": fingerprint,
        "symbols": list(panel.symbols),
        "start_ms": int(cast(int, panel.provenance["start_ms"])),
        "end_ms": int(cast(int, panel.provenance["end_ms"])),
    }


def validate_preregistration(prereg: dict[str, Any], root: Path | None = None) -> dict[str, Any]:
    """Validate the frozen contract and return resolved data metadata."""
    if not isinstance(prereg, dict):
        raise PreregistrationError("pre-registration must be a JSON object")
    _require(prereg, REQUIRED_TOP, "pre-registration")
    _require(prereg["data"], REQUIRED_DATA, "data")
    _require(prereg["protocol"], REQUIRED_PROTOCOL, "protocol")
    _require(prereg["acceptance"], REQUIRED_ACCEPTANCE, "acceptance")
    _require(prereg["artifacts"], REQUIRED_ARTIFACTS, "artifacts")

    study_id = str(prereg["study_id"])
    if not study_id.startswith("APEX-EP-"):
        raise PreregistrationError("study_id must start with APEX-EP-")
    if not str(prereg["title"]).strip():
        raise PreregistrationError("title must not be empty")
    if not str(prereg["created_at"]).strip():
        raise PreregistrationError("created_at must not be empty")

    folds = _as_int(prereg["protocol"]["folds"], "protocol.folds")
    if folds < 2:
        raise PreregistrationError("protocol.folds must be >= 2")
    min_positive = _as_int(
        prereg["protocol"]["min_positive_folds"], "protocol.min_positive_folds"
    )
    if not (1 <= min_positive <= folds):
        raise PreregistrationError("protocol.min_positive_folds out of range")
    embargo = _as_int(prereg["protocol"]["embargo_bars"], "protocol.embargo_bars")
    if embargo < 0:
        raise PreregistrationError("protocol.embargo_bars must be >= 0")
    min_test = _as_int(prereg["protocol"]["min_test_bars"], "protocol.min_test_bars")
    if min_test < 100:
        raise PreregistrationError("protocol.min_test_bars must be >= 100")
    if _as_int(prereg["protocol"]["bootstrap_n"], "protocol.bootstrap_n") < 1:
        raise PreregistrationError("protocol.bootstrap_n must be >= 1")
    if _as_int(prereg["protocol"]["bootstrap_block"], "protocol.bootstrap_block") < 1:
        raise PreregistrationError("protocol.bootstrap_block must be >= 1")

    bounds = _check_fold_bounds(prereg["protocol"]["fold_bounds"], folds)
    start = _as_int(prereg["data"]["start_ms"], "data.start_ms")
    end = _as_int(prereg["data"]["end_ms"], "data.end_ms")
    if end <= start:
        raise PreregistrationError("data.end_ms must be after data.start_ms")
    if _as_int(prereg["data"]["bars_per_symbol"], "data.bars_per_symbol") < folds * min_test:
        raise PreregistrationError(
            "data window is too short for the requested folds and minimum test bars"
        )

    cost = prereg["protocol"]["cost_model"]
    _require(
        cost,
        {"fee_bps", "spread_bps", "slippage_bps", "impact_coef_bps", "max_participation"},
        "protocol.cost_model",
    )
    for name in ("fee_bps", "spread_bps", "slippage_bps", "impact_coef_bps"):
        _as_float(cost[name], f"protocol.cost_model.{name}")
    _as_float(cost["max_participation"], "protocol.cost_model.max_participation")

    _as_float(prereg["protocol"]["min_validation_dsr"], "protocol.min_validation_dsr")
    _as_float(prereg["protocol"]["max_pbo"], "protocol.max_pbo")
    if _as_int(prereg["protocol"]["min_folds"], "protocol.min_folds") < 2:
        raise PreregistrationError("protocol.min_folds must be >= 2")
    if _as_int(prereg["protocol"]["pbo_min_folds"], "protocol.pbo_min_folds") < 2:
        raise PreregistrationError("protocol.pbo_min_folds must be >= 2")

    criteria = prereg["acceptance"]["candidate_criteria"]
    if not isinstance(criteria, list) or not criteria:
        raise PreregistrationError("acceptance.candidate_criteria must be non-empty")
    criterion_ids = {str(item.get("id")) for item in criteria if isinstance(item, dict)}
    required_criteria = {
        "net_expectancy",
        "confidence",
        "dsr",
        "pbo",
        "multiple_testing",
        "risk",
        "adversarial",
        "fold_consistency",
    }
    missing = sorted(required_criteria.difference(criterion_ids))
    if missing:
        raise PreregistrationError(
            "acceptance.candidate_criteria missing required ids: " + ", ".join(missing)
        )
    study_criteria = prereg["acceptance"]["study_criteria"]
    if not isinstance(study_criteria, list) or not study_criteria:
        raise PreregistrationError("acceptance.study_criteria must be non-empty")
    if not str(prereg["acceptance"]["decision_rule"]).strip():
        raise PreregistrationError("acceptance.decision_rule must not be empty")
    if not str(prereg["acceptance"]["falsification"]).strip():
        raise PreregistrationError("acceptance.falsification must not be empty")

    artifacts = prereg["artifacts"]
    for key in ("output_dir", "registry_path", "report_path"):
        if not str(artifacts[key]).strip():
            raise PreregistrationError(f"artifacts.{key} must not be empty")

    resolved = verify_data(prereg, root=root)
    resolved["fold_bounds"] = bounds
    resolved["folds"] = folds
    return resolved


def load_preregistration(path: str | Path, root: str | Path | None = None) -> dict[str, Any]:
    """Load, validate, and resolve a pre-registration file."""
    file_path = Path(path)
    if not file_path.is_file():
        raise PreregistrationError(f"pre-registration not found: {file_path}")
    try:
        prereg = json.loads(file_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise PreregistrationError(f"pre-registration is not valid JSON: {exc}") from exc
    resolved = validate_preregistration(prereg, root=root)
    # Keep the frozen contract (study_id, protocol, acceptance, artifacts) and
    # add resolved data metadata; returning only metadata would drop the
    # acceptance thresholds a runner needs.
    merged = {**prereg, **resolved}
    merged["_file"] = str(file_path)
    merged["_sha256"] = sha256_file(file_path)
    merged["_payload_sha256"] = payload_hash(prereg)
    return merged


def freeze_preview(prereg: dict[str, Any]) -> dict[str, Any]:
    """Return a hash-only view suitable for a run manifest."""
    return {
        "study_id": prereg["study_id"],
        "version": int(prereg["version"]),
        "sha256": prereg.get("_sha256"),
        "payload_sha256": prereg.get("_payload_sha256"),
        "created_at": prereg["created_at"],
    }