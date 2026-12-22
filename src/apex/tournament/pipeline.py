"""End-to-end autonomous research cycle for APEX.

The cycle is intentionally explicit about evidence and failure.  It does not
invent promotion decisions: a candidate can only become conditionally accepted
when independent statistical, adversarial, data, and risk checks pass; live
trading is never enabled by this module.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import warnings
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from ..backtest.costs import CostModel
from ..backtest.engine import BacktestError, RiskConfig
from ..backtest.panel import DataQuality, Panel
from ..registry import (
    ExperimentNotFound,
    ExperimentRegistry,
    RegistryError,
    _MAX_STORED_JSON_BYTES,
    _MAX_STRUCTURE_BYTES,
    _MAX_STRUCTURE_DEPTH,
    _MAX_STRUCTURE_NODES,
    _manifest_claims_paper_trading,
    _normalized_key,
    _normalized_value,
    _provenance_decision,
    _synthetic_flag_is_truthy,
)
from . import stats as stats_lib
from .research import (
    Hypothesis,
    Variant,
    build_hypotheses,
    build_variants,
    fold_variant_metrics,
    load_panel,
    make_folds,
    run_variant,
    PERIODS_PER_YEAR,
    _strategy_warmup_bars,
    _returns_from_result,
)


def _default_config(config: Mapping[str, Any] | None) -> dict[str, Any]:
    base: dict[str, Any] = {
        "cycle": 1,
        "cycle_id": None,
        "experiment_name": "APEX-Autonomous-Research",
        "registry_path": "data/apex_registry.sqlite3",
        "output_dir": "reports/tournaments",
        "bars": 5000,
        "symbols": ["BTC/USD", "ETH/USD", "SOL/USD"],
        "timeframe": "1h",
        "seed": 20261204,
        "folds": 6,
        "min_test_bars": 400,
        "embargo": 24,
        "bootstrap_n": 500,
        "bootstrap_block": 24,
        "cost_stress_multiplier": 2.0,
        "min_validation_dsr": 0.95,
        "max_pbo": 0.50,
        "max_drawdown": -0.20,
        "max_cvar_95": -0.05,
        "min_worst_bar": -0.25,
        "min_stress_sharpe": 0.0,
        "min_fold_sharpe": -0.50,
        "max_parameter_sensitivity": 0.75,
        "min_folds": 3,
        "fold_bounds": None,
        "allow_paper_trading": False,
        "approve_for_review": False,
        "approved_by": "",
        "approval_ref": "",
        "data_path": None,
        "resume": False,
        "force": False,
    }
    if config is not None and not isinstance(config, Mapping):
        raise ValueError("tournament config must be a mapping")
    overrides = dict(config or {})
    unknown = sorted(set(overrides) - set(base))
    if unknown:
        raise ValueError(
            "unknown tournament config keys (fail closed): " + ", ".join(unknown)
        )
    merged = {**base, **overrides}
    _validate_tournament_config(merged)
    return merged


#: Immutable minimum policy floors for promotion gates (APEX-002). The
#: defaults above ARE the floors: a caller may tighten a threshold but
#: never weaken it below the default. Changing a floor is a governance
#: decision, not a config option. Direction: "min" thresholds must be
#: >= floor, "max" thresholds must be <= floor, and the negative risk
#: limits (drawdown/CVaR/worst-bar) tighten toward zero, so they must
#: be >= floor.
_POLICY_FLOORS: dict[str, tuple[str, float]] = {
    "min_validation_dsr": ("min", 0.95),
    "max_pbo": ("max", 0.50),
    "max_drawdown": ("min", -0.20),
    "max_cvar_95": ("min", -0.05),
    "min_worst_bar": ("min", -0.25),
    "min_stress_sharpe": ("min", 0.0),
    "min_fold_sharpe": ("min", -0.50),
    "max_parameter_sensitivity": ("max", 0.75),
    "cost_stress_multiplier": ("min", 2.0),
}

#: Absolute valid ranges for gate thresholds, independent of the floors.
_THRESHOLD_RANGES: dict[str, tuple[float, float]] = {
    "min_validation_dsr": (0.0, 1.0),
    "max_pbo": (0.0, 1.0),
    "max_drawdown": (-1.0, 0.0),
    "max_cvar_95": (-1.0, 0.0),
    "min_worst_bar": (-1.0, 0.0),
    "max_parameter_sensitivity": (0.0, math.inf),
    "cost_stress_multiplier": (0.0, math.inf),
}


def _validate_tournament_config(config: dict[str, Any]) -> None:
    """Fail closed on any malformed or governance-weakening config.

    APEX-002: tournament config was an untyped dict — unknown keys were
    kept, values were int()-coerced, truthy strings enabled governance
    flags, and every promotion threshold could be weakened by the same
    caller running the cycle. All of that now raises ValueError before
    any data is touched.
    """

    def fail(field: str, problem: str) -> None:
        raise ValueError(f"tournament config {field!r}: {problem}")

    for field in ("allow_paper_trading", "approve_for_review", "resume", "force"):
        if type(config[field]) is not bool:
            fail(field, f"must be a boolean, got {config[field]!r}")

    int_ranges = {
        "cycle": (1, None),
        "bars": (1, None),
        "seed": (0, None),
        "folds": (2, None),
        "min_test_bars": (1, None),
        "embargo": (0, None),
        "bootstrap_n": (1, None),
        "bootstrap_block": (1, None),
        # Policy floor: fewer than the default 3 folds weakens the
        # multiple-testing / PBO evidence base.
        "min_folds": (3, None),
    }
    for field, (low, high) in int_ranges.items():
        value = config[field]
        if type(value) is not int:
            fail(field, f"must be an integer, got {value!r}")
        if value < low or (high is not None and value > high):
            fail(field, f"must be >= {low}, got {value!r}")

    for field, (direction, floor) in _POLICY_FLOORS.items():
        value = config[field]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            fail(field, f"must be a number, got {value!r}")
        value = float(value)
        if not math.isfinite(value):
            fail(field, "must be finite")
        low, high = _THRESHOLD_RANGES.get(field, (-math.inf, math.inf))
        if not low <= value <= high:
            fail(field, f"must be within [{low}, {high}], got {value!r}")
        if direction == "min" and value < floor:
            fail(
                field,
                f"{value!r} weakens the policy floor {floor!r}; "
                "thresholds may be tightened, never weakened",
            )
        if direction == "max" and value > floor:
            fail(
                field,
                f"{value!r} weakens the policy floor {floor!r}; "
                "thresholds may be tightened, never weakened",
            )
        config[field] = value

    for field in ("experiment_name", "registry_path", "output_dir", "timeframe"):
        value = config[field]
        if isinstance(value, Path):
            value = str(value)
            config[field] = value
        if not isinstance(value, str) or not value.strip():
            fail(field, f"must be a non-empty string, got {value!r}")

    cycle_id = config["cycle_id"]
    if cycle_id is not None and (
        not isinstance(cycle_id, str) or not cycle_id.strip()
    ):
        fail("cycle_id", f"must be None or a non-empty string, got {cycle_id!r}")

    for field in ("approved_by", "approval_ref"):
        if not isinstance(config[field], str):
            fail(field, f"must be a string, got {config[field]!r}")
    if config["approve_for_review"] and not (
        config["approved_by"].strip() and config["approval_ref"].strip()
    ):
        fail(
            "approve_for_review",
            "requires non-empty approved_by and approval_ref",
        )

    data_path = config["data_path"]
    if isinstance(data_path, Path):
        data_path = str(data_path)
        config["data_path"] = data_path
    if data_path is not None and (
        not isinstance(data_path, str) or not data_path.strip()
    ):
        fail("data_path", f"must be None or a non-empty string, got {data_path!r}")

    symbols = config["symbols"]
    if isinstance(symbols, (str, bytes)) or not isinstance(symbols, (list, tuple)):
        fail("symbols", f"must be a list of symbols, got {symbols!r}")
    symbols = list(symbols)
    if not symbols or any(
        not isinstance(symbol, str) or not symbol.strip() for symbol in symbols
    ):
        fail("symbols", "must contain only non-empty symbol strings")
    if len(set(symbols)) != len(symbols):
        fail("symbols", "must not contain duplicates")
    config["symbols"] = symbols

    fold_bounds = config["fold_bounds"]
    if fold_bounds is not None:
        if isinstance(fold_bounds, (str, bytes)) or not isinstance(
            fold_bounds, (list, tuple)
        ):
            fail("fold_bounds", "must be None or a list of fold bounds")
        if len(fold_bounds) != config["folds"]:
            fail("fold_bounds", "length must equal folds")
        for bounds in fold_bounds:
            if isinstance(bounds, Mapping):
                values = list(bounds.values())
                if not {"test_start", "test_end"} <= set(bounds):
                    fail("fold_bounds", "mapping bounds require test_start/test_end")
            elif isinstance(bounds, (list, tuple)) and len(bounds) in (2, 4):
                values = list(bounds)
            else:
                fail("fold_bounds", "each bound must have 2 or 4 values")
            if any(type(value) is not int for value in values):
                fail("fold_bounds", "bound values must be integers")


#: Source types whose evidence may be considered for review approval.
#: Anything else — synthetic, missing, or unrecognized — fails closed
#: (APEX-002). load_panel currently produces "synthetic" or "local_file".
_REVIEW_ELIGIBLE_SOURCE_TYPES = frozenset({"local_file"})

_PROMOTION_REQUIREMENTS = (
    "independent validation recorded as a VALIDATED registry run with "
    "linked non-synthetic evidence (validator distinct from recorder)",
    "registry promotion via ExperimentRegistry.promote by an approver "
    "distinct from recorder and validator",
    "paper-trading status may only be assigned after that registry "
    "promotion; the tournament itself never assigns PAPER_TRADING",
)


def _lifecycle_decision(
    *,
    validation_passed: bool,
    source_type: Any,
    config: Mapping[str, Any],
    synthetic: Any = False,
) -> dict[str, Any]:
    """Decide a candidate lifecycle, capped below PAPER_TRADING.

    APEX-002: previously ``allow_paper_trading`` plus passing gates set
    PAPER_TRADING directly — on synthetic data, with no registry
    promotion. The tournament now caps at APPROVED_FOR_REVIEW (non-
    synthetic source, explicit review approval with named approver) or
    CONDITIONALLY_ACCEPTED. Synthetic or unknown-source evidence is
    categorically ineligible for both paper trading and review
    approval, under any configuration. ``synthetic`` carries the
    canonical registry provenance decision (not eligible == True)
    from the caller; this function does not reinterpret provenance.
    """
    normalized = (
        _normalized_value(source_type) or None
        if isinstance(source_type, str)
        else None
    )
    decision: dict[str, Any] = {
        "source_type": normalized,
        "paper_trading_eligible": False,
        "promotion_requirements": list(_PROMOTION_REQUIREMENTS),
        "lifecycle_cap_reason": None,
    }
    if not validation_passed:
        decision["lifecycle"] = "REJECTED"
        return decision
    if _synthetic_flag_is_truthy(synthetic) or normalized not in _REVIEW_ELIGIBLE_SOURCE_TYPES:
        decision["lifecycle"] = "CONDITIONALLY_ACCEPTED"
        decision["lifecycle_cap_reason"] = (
            f"source_type {normalized!r} is not eligible for review "
            "approval or paper trading; synthetic/unknown-source "
            "evidence can never produce PAPER_TRADING"
        )
        return decision
    if (
        config.get("approve_for_review") is True
        and str(config.get("approved_by") or "").strip()
        and str(config.get("approval_ref") or "").strip()
    ):
        decision["lifecycle"] = "APPROVED_FOR_REVIEW"
        decision["lifecycle_cap_reason"] = (
            "capped at APPROVED_FOR_REVIEW: PAPER_TRADING requires "
            "registry-backed promotion after independent validation"
        )
        return decision
    decision["lifecycle"] = "CONDITIONALLY_ACCEPTED"
    decision["lifecycle_cap_reason"] = (
        "capped at CONDITIONALLY_ACCEPTED: PAPER_TRADING requires "
        "registry-backed promotion after independent validation"
    )
    return decision


def _jsonable(
    value: Any,
    _ancestors: frozenset = frozenset(),
    _depth: int = 0,
    _budget: list | None = None,
) -> Any:
    """JSON-safe copy, structurally bounded (APEX-002 contract §13).

    Depth-capped recursion with a total node budget: cyclic, deep,
    or exponentially-expanding DAG structures raise ValueError
    instead of RecursionError or unbounded expansion. Resume
    verification treats that as a rejection reason, never a crash.
    """
    if _budget is None:
        _budget = [_MAX_STRUCTURE_NODES, _MAX_STRUCTURE_BYTES]
    _budget[0] -= 1
    if isinstance(value, (str, bytes, bytearray)):
        # Expanded string bytes count per occurrence (contract §13).
        _budget[1] -= (
            len(value)
            if isinstance(value, (bytes, bytearray)) or value.isascii()
            else len(value.encode("utf-8", "surrogatepass"))
        )
    if _budget[0] < 0 or _budget[1] < 0:
        raise ValueError("structure expands beyond the node/byte budget")
    if _depth > _MAX_STRUCTURE_DEPTH:
        raise ValueError(
            f"structure nested too deeply (bound {_MAX_STRUCTURE_DEPTH})"
        )
    if isinstance(value, Mapping):
        if id(value) in _ancestors:
            raise ValueError("cyclic structure cannot be serialized")
        ancestors = _ancestors | {id(value)}
        return {
            str(key): _jsonable(item, ancestors, _depth + 1, _budget)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        if id(value) in _ancestors:
            raise ValueError("cyclic structure cannot be serialized")
        ancestors = _ancestors | {id(value)}
        return [
            _jsonable(item, ancestors, _depth + 1, _budget)
            for item in value
        ]
    if isinstance(value, np.ndarray):
        # Charge expanded array size before tolist() allocates it.
        if value.size > _budget[0] or value.nbytes > _budget[1]:
            raise ValueError("structure expands beyond the node/byte budget")
        return _jsonable(value.tolist(), _ancestors, _depth + 1, _budget)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (pd.Timestamp,)):
        return value.isoformat()
    return value


def _atomic_write_text(path: Path, text: str) -> None:
    """Write text durably and atomically: tmp file, fsync, rename, dir fsync.

    A crash leaves either the old file or the complete new file, never a
    truncated one; fsync makes "written" mean durable across power loss.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    directory_fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    _atomic_write_text(
        path, json.dumps(_jsonable(payload), indent=2, sort_keys=True)
    )


def _atomic_write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    _atomic_write_text(
        path,
        "".join(json.dumps(_jsonable(row), sort_keys=True) + "\n" for row in rows),
    )


#: Config fields that define a cycle's identity. Resume binds to these so a
#: same-id/different-config request never silently returns stale results.
_CYCLE_IDENTITY_FIELDS = (
    "cycle",
    "bars",
    "symbols",
    "timeframe",
    "seed",
    "folds",
    "min_test_bars",
    "embargo",
    "bootstrap_n",
    "bootstrap_block",
    "min_fold_sharpe",
    "max_parameter_sensitivity",
    "min_folds",
    "cost_stress_multiplier",
    "min_validation_dsr",
    "max_pbo",
    "max_drawdown",
    "max_cvar_95",
    "min_worst_bar",
    "min_stress_sharpe",
    "fold_bounds",
    "data_path",
    "experiment_name",
)


def _cycle_id(config: Mapping[str, Any]) -> str:
    if config.get("cycle_id"):
        return str(config["cycle_id"])
    # experiment_name binds resume (below) but does not rename cycles:
    # derived ids stay stable for existing output directories.
    stable = {
        field: config.get(field)
        for field in _CYCLE_IDENTITY_FIELDS
        if field != "experiment_name"
    }
    digest = hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()[:16]
    return f"APEX-{config['cycle']:03d}-{digest}"


def _utc_now() -> str:
    """Return a timezone-aware UTC timestamp without shelling out."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default


def _pbo_status(folds: int, min_folds: int) -> dict[str, Any]:
    """Return the explicit PBO eligibility status for a fold count.

    PBO requires at least four folds. A cycle may also require a configured
    ``min_folds`` that exceeds the actual fold geometry. Either condition
    makes PBO not evaluable; the reason names every failed condition so a
    low-fold cycle is not reported as a failed statistical test.
    """
    if isinstance(min_folds, bool) or not isinstance(min_folds, int) or min_folds < 2:
        raise ValueError(f"min_folds must be an integer >= 2, got {min_folds!r}")
    folds = int(folds)
    reasons: list[str] = []
    if folds < 4:
        reasons.append("fewer than 4 folds")
    if folds < min_folds:
        reasons.append(f"fewer than min_folds ({min_folds})")
    warnings: list[str] = []
    if folds < 4:
        warnings.append(
            "PBO is not evaluable with fewer than 4 folds; candidates cannot "
            "pass the PBO gate."
        )
    if folds < min_folds:
        warnings.append(
            f"Configured min_folds ({min_folds}) exceeds the actual fold count ({folds})."
        )
    return {
        "folds": folds,
        "min_folds": min_folds,
        "pbo_min_folds": 4,
        "eligible": not reasons,
        "status": "EVALUABLE" if not reasons else "NOT_EVALUABLE",
        "reason": "; ".join(reasons) if reasons else None,
        "warnings": warnings,
    }


def _summarize(
    returns: Iterable[float],
    *,
    seed: int,
    periods_per_year: int = PERIODS_PER_YEAR,
    n_boot: int = 500,
    block: int = 24,
) -> dict[str, Any]:
    values = np.asarray(list(returns), dtype=float)
    if values.size == 0:
        raise ValueError("cannot summarize an empty return series")
    if not np.isfinite(values).all():
        raise ValueError("return series contains non-finite values")
    summary = stats_lib.summarize(values, periods_per_year=periods_per_year)
    bootstrap = stats_lib.bootstrap_sharpe_ci(
        values,
        periods_per_year=periods_per_year,
        n_boot=n_boot,
        block=block,
        seed=seed,
    )
    return {
        "summary": summary,
        "bootstrap": bootstrap,
        "bars": int(values.size),
    }


def _fold_result(
    panel: Panel,
    variant: Variant,
    fold: Mapping[str, Any],
    *,
    cost_model: CostModel,
    risk_config: RiskConfig,
    run_prefix: str,
) -> dict[str, Any]:
    result = fold_variant_metrics(
        panel,
        variant,
        fold,
        cost_model=cost_model,
        risk_config=risk_config,
        run_prefix=run_prefix,
    )
    if not isinstance(result, dict) or not result.get("valid"):
        error = result.get("error") if isinstance(result, dict) else None
        return {
            "valid": False,
            "error": str(error) if error else "variant did not produce valid fold metrics",
        }
    return result


def _stress_metrics(
    panel: Panel,
    variant: Variant,
    fold: Mapping[str, Any],
    *,
    cost_model: CostModel,
    risk_config: RiskConfig,
    multiplier: float,
    seed: int,
) -> dict[str, Any]:
    stress = replace(
        cost_model,
        fee_bps=cost_model.fee_bps * multiplier,
        spread_bps=cost_model.spread_bps * multiplier,
        slippage_bps=cost_model.slippage_bps * multiplier,
        impact_coef_bps=cost_model.impact_coef_bps * multiplier,
    )
    try:
        warmup = _strategy_warmup_bars(variant)
        effective_test_start = max(int(fold["test_start"]), warmup)
        effective_test_end = int(fold["test_end"])
        if effective_test_start >= effective_test_end:
            return {"valid": False, "error": "warmup leaves an empty test window"}
        result = run_variant(
            panel,
            variant,
            effective_test_start,
            effective_test_end,
            cost_model=stress,
            risk_config=risk_config,
            run_id=f"stress-{seed}-{fold['fold_id']}-{variant.id}",
            label=f"stress-{variant.id}",
        )
    except (BacktestError, ValueError) as exc:
        return {"valid": False, "error": f"{type(exc).__name__}: {exc}"}
    expected_returns = max(0, effective_test_end - effective_test_start - 1)
    try:
        # Portfolio equity is the return source; result.returns is per-symbol.
        # A fold of N bars produces N-1 returns.
        values = _returns_from_result(result, "strategy")
        if values.size != expected_returns:
            raise ValueError(
                f"stress return length {values.size} != fold return length "
                f"{expected_returns} ({expected_returns + 1} test bars - 1)"
            )
        summary = stats_lib.summarize(values, periods_per_year=PERIODS_PER_YEAR)
    except (ValueError, BacktestError) as exc:
        return {"valid": False, "error": f"{type(exc).__name__}: {exc}"}
    return {
        "valid": True,
        "summary": summary,
        "returns": values,
        "total_return": float(summary["total_return"]),
        "sharpe": float(summary["sharpe"]),
        "max_drawdown": float(summary["max_drawdown"]),
    }


def _data_audit(panel: Panel, folds: list[dict[str, Any]], quality: DataQuality) -> dict[str, Any]:
    fold_checks = []
    for fold in folds:
        fold_checks.append(
            {
                "fold_id": fold["fold_id"],
                "train_end": fold["train_end"],
                "test_start": fold["test_start"],
                "embargo_bars": fold["embargo_bars"],
                "purged_gap_bars": int(fold["test_start"] - fold["train_end"]),
                "no_overlap": bool(fold["train_end"] < fold["test_start"]),
            }
        )
    timestamps = np.asarray(panel.timestamps, dtype="int64")
    per_symbol_counts = panel.to_long().groupby("symbol").size().to_dict()
    provenance_rows = panel.provenance.get("rows_by_symbol")
    if provenance_rows is None:
        provenance_rows = per_symbol_counts
    else:
        provenance_rows = {str(key): int(value) for key, value in dict(provenance_rows).items()}

    fold_bounds_ok = all(
        0 <= int(fold["test_start"]) < int(fold["test_end"]) <= len(panel)
        for fold in folds
    )
    fold_ids = [int(fold["fold_id"]) for fold in folds]
    ordered_fold_ids = sorted(fold_ids)
    contiguous_ids = bool(ordered_fold_ids) and all(
        ordered_fold_ids[index] + 1 == ordered_fold_ids[index + 1]
        for index in range(len(ordered_fold_ids) - 1)
    )
    unique_timestamps = bool(len(np.unique(timestamps)) == len(timestamps)) if timestamps.size else False
    monotonic_timestamps = bool(np.all(np.diff(timestamps) > 0)) if timestamps.size > 1 else True

    checks = {
        "bars": int(len(panel)),
        "symbols": list(panel.symbols),
        "timeframe": panel.timeframe,
        "fingerprint": panel.provenance.get("fingerprint"),
        "quality": quality.as_dict(),
        "folds": fold_checks,
        "fold_bounds_ok": fold_bounds_ok,
        "fold_ids_contiguous": contiguous_ids,
        "fold_train_nonempty": all(int(fold["train_end"]) > 0 for fold in folds),
        "fold_length_ok": all(
            int(fold["test_end"]) - int(fold["test_start"]) >= 1 for fold in folds
        ),
        "unique_timestamps": unique_timestamps,
        "monotonic_timestamps": monotonic_timestamps,
        "per_symbol_counts": {
            str(symbol): int(count) for symbol, count in sorted(per_symbol_counts.items())
        },
        "provenance_rows_by_symbol": provenance_rows,
        "duplicate_folds": len(fold_ids) - len(set(fold_ids)),
        "ordered_folds": all(
            folds[index]["test_end"] <= folds[index + 1]["test_start"]
            for index in range(len(folds) - 1)
        ),
    }
    failures: list[str] = []
    for key in (
        "fold_train_nonempty",
        "fold_length_ok",
        "fold_bounds_ok",
        "fold_ids_contiguous",
        "unique_timestamps",
        "monotonic_timestamps",
        "ordered_folds",
    ):
        if not checks[key]:
            failures.append(key)
    if checks["duplicate_folds"] != 0:
        failures.append("duplicate_folds")
    if not len(folds):
        failures.append("no_folds")
    if not quality.passed:
        failures.append("quality")
    if set(quality.symbols) != set(str(symbol) for symbol in panel.symbols):
        failures.append("quality_symbols")
    # DataQuality.bars counts long-format rows (symbol x bar); the panel is
    # wide.  Compare total rows, not per-symbol bars.
    if quality.bars != int(len(panel) * len(panel.symbols)):
        failures.append("quality_bar_total")
    if quality.duplicate_keys:
        failures.append("quality_duplicate_keys")
    if quality.gap_bars:
        failures.append("quality_gap_bars")
    if quality.nonpositive_prices:
        failures.append("quality_nonpositive_prices")
    if quality.incomplete_candles:
        failures.append("quality_incomplete_candles")
    if set(str(symbol) for symbol in per_symbol_counts) != set(
        str(symbol) for symbol in panel.symbols
    ):
        failures.append("symbol_coverage")
    for symbol, count in per_symbol_counts.items():
        if int(count) != len(panel):
            failures.append(f"symbol_bar_count:{symbol}")
    if set(str(symbol) for symbol in provenance_rows) != set(
        str(symbol) for symbol in panel.symbols
    ):
        failures.append("provenance_symbols")
    for symbol, count in per_symbol_counts.items():
        if int(provenance_rows.get(str(symbol), -1)) != int(count):
            failures.append(f"provenance_row_count:{symbol}")
    if not all(item["no_overlap"] for item in fold_checks):
        failures.append("fold_overlap")
    checks["failures"] = failures
    checks["passed"] = not failures
    return checks


def _risk_audit(
    summary: Mapping[str, Any],
    stress: Mapping[str, Any],
    regime: Mapping[str, Any],
    limits: Mapping[str, Any],
) -> dict[str, Any]:
    drawdown = _safe_float(summary.get("max_drawdown"))
    cvar = _safe_float(summary.get("cvar_95"))
    worst = _safe_float(summary.get("worst_bar"))
    stress_sharpe = _safe_float(stress.get("sharpe")) if stress.get("valid") else -math.inf
    max_drawdown = float(limits["max_drawdown"])
    max_cvar_95 = float(limits["max_cvar_95"])
    min_worst_bar = float(limits["min_worst_bar"])
    min_stress_sharpe = float(limits["min_stress_sharpe"])
    return {
        "max_drawdown": drawdown,
        "cvar_95": cvar,
        "worst_bar": worst,
        "stress_sharpe": stress_sharpe,
        "regime_evaluated": bool(regime.get("evaluated")),
        "spread_sharpe": _safe_float(regime.get("spread_sharpe")),
        "limits": {
            "max_drawdown": max_drawdown,
            "max_cvar_95": max_cvar_95,
            "min_worst_bar": min_worst_bar,
            "min_stress_sharpe": min_stress_sharpe,
        },
        "passed": bool(
            drawdown > max_drawdown
            and cvar > max_cvar_95
            and worst > min_worst_bar
            and stress_sharpe > min_stress_sharpe
        ),
    }


def _parameter_sensitivity(
    records: Sequence[Mapping[str, Any]],
    variant_ids: Sequence[str],
    all_fold_ids: set[int],
    invalid_variant_folds: Sequence[Mapping[str, Any]],
    selected_records: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Within-fold parameter dispersion for one hypothesis (T5).

    The estimand is dispersion *across parameter variants within the same
    fold*, averaged over folds. The legacy statistic pooled every
    variant-by-fold test Sharpe into one standard deviation, conflating
    between-fold regime variance with between-parameter variance: variants
    identical within each fold but differing across folds measured as
    highly "sensitive", while genuinely dispersed parameters in stable
    folds could pool below the gate. The pooled value is still reported
    (legacy_pooled_test_sharpe_std) for comparability; the gate uses
    within_fold_std_mean at the unchanged threshold.

    Incomplete non-selected variants do not veto the hypothesis; they are
    recorded. Sensitivity is unevaluable — and the adversarial gate fails
    closed — only when some fold has fewer than two valid variants, so no
    within-fold dispersion exists there. Missingness may be regime-driven;
    invalid_variant_folds preserves the errors as compensating evidence.
    """
    values_by_fold: dict[int, list[float]] = {fold_id: [] for fold_id in all_fold_ids}
    folds_by_variant: dict[str, set[int]] = {variant_id: set() for variant_id in variant_ids}
    all_values: list[float] = []
    seen: set[tuple[str, int]] = set()
    for record in records:
        variant_id = str(record.get("variant_id"))
        if variant_id not in folds_by_variant:
            continue
        fold_id = int(record.get("fold_id", -1))
        if fold_id not in all_fold_ids:
            continue
        # One observation per variant per fold: duplicates must not make a
        # thin fold look evaluated or double-weight a variant.
        if (variant_id, fold_id) in seen:
            continue
        seen.add((variant_id, fold_id))
        value = record.get("test_sharpe")
        if value is None or not math.isfinite(float(value)):
            continue
        folds_by_variant[variant_id].add(fold_id)
        values_by_fold[fold_id].append(float(value))
        all_values.append(float(value))

    valid_per_fold = {fold_id: len(values) for fold_id, values in values_by_fold.items()}
    thin_folds = sorted(fold_id for fold_id, count in valid_per_fold.items() if count < 2)
    evaluated = not thin_folds and bool(all_fold_ids)
    within_fold_std: dict[int, float | None] = {}
    for fold_id, values in values_by_fold.items():
        within_fold_std[fold_id] = (
            float(np.std(values, ddof=1)) if len(values) >= 2 else None
        )
    fold_stds = [value for value in within_fold_std.values() if value is not None]
    mean_std = float(np.mean(fold_stds)) if evaluated and fold_stds else None
    return {
        "evaluated": evaluated,
        "reason": (
            None
            if evaluated
            else "parameter sensitivity unevaluable: fewer than 2 valid variants "
            f"in fold(s) {thin_folds}"
        ),
        "variant_count": len(variant_ids),
        "within_fold_std_mean": mean_std,
        "within_fold_std_max": float(np.max(fold_stds)) if evaluated and fold_stds else None,
        "within_fold_std_by_fold": {
            str(fold_id): within_fold_std[fold_id] for fold_id in sorted(within_fold_std)
        },
        "valid_variants_per_fold": {
            str(fold_id): valid_per_fold[fold_id] for fold_id in sorted(valid_per_fold)
        },
        "incomplete_variants": {
            variant_id: sorted(all_fold_ids - folds_by_variant[variant_id])
            for variant_id in variant_ids
            if folds_by_variant[variant_id] != all_fold_ids
        },
        "invalid_variant_folds": [dict(entry) for entry in invalid_variant_folds],
        # Gate metric under its historical key; legacy pooled value alongside.
        "test_sharpe_std": mean_std,
        "legacy_pooled_test_sharpe_std": (
            float(np.std(all_values, ddof=1)) if len(all_values) > 1 else 0.0
        ),
        "test_sharpe_mean": float(np.mean(all_values)) if all_values else 0.0,
        "test_sharpe_min": float(np.min(all_values)) if all_values else 0.0,
        "test_sharpe_max": float(np.max(all_values)) if all_values else 0.0,
        "selection_frequency": {
            variant_id: sum(
                1 for selected in selected_records if selected["variant_id"] == variant_id
            )
            for variant_id in variant_ids
        },
    }


def _adversarial_audit(
    summary: Mapping[str, Any],
    stress: Mapping[str, Any],
    fold_sharpes: Mapping[str, float],
    parameter_sensitivity: Mapping[str, Any],
    limits: Mapping[str, Any],
) -> dict[str, Any]:
    fold_values = np.asarray(list(fold_sharpes.values()), dtype=float)
    fold_values = fold_values[np.isfinite(fold_values)]
    min_fold = float(np.min(fold_values)) if fold_values.size else 0.0
    stress_sharpe = _safe_float(stress.get("sharpe")) if stress.get("valid") else -math.inf
    sensitivity_evaluated = bool(parameter_sensitivity.get("evaluated", False))
    sensitivity = parameter_sensitivity.get("within_fold_std_mean")
    sensitivity_value = (
        float(sensitivity)
        if sensitivity is not None and math.isfinite(float(sensitivity))
        else None
    )
    min_fold_limit = float(limits["min_fold_sharpe"])
    max_sensitivity = float(limits["max_parameter_sensitivity"])
    survived = bool(
        stress_sharpe > 0
        and min_fold > min_fold_limit
        and sensitivity_evaluated
        and sensitivity_value is not None
        and sensitivity_value < max_sensitivity
    )
    return {
        "challenge": "2x cost stress, per-fold minimum, parameter dispersion",
        "min_fold_sharpe": min_fold,
        "stress_sharpe": stress_sharpe,
        "parameter_sensitivity": sensitivity_value,
        "parameter_sensitivity_evaluated": sensitivity_evaluated,
        "parameter_sensitivity_reason": parameter_sensitivity.get("reason"),
        "parameter_sensitivity_max_fold": parameter_sensitivity.get(
            "within_fold_std_max"
        ),
        "parameter_sensitivity_legacy_pooled": parameter_sensitivity.get(
            "legacy_pooled_test_sharpe_std"
        ),
        "limits": {
            "min_fold_sharpe": min_fold_limit,
            "max_parameter_sensitivity": max_sensitivity,
        },
        "survived": survived,
        "passed": survived,
    }


def _statistical_audit(
    summary: Mapping[str, Any],
    bootstrap: Mapping[str, Any],
    dsr: Mapping[str, Any],
    pbo: Mapping[str, Any],
    multiple_testing: Mapping[str, Any],
    candidate_id: str,
    limits: Mapping[str, Any],
) -> dict[str, Any]:
    min_dsr = float(limits["min_validation_dsr"])
    max_pbo = float(limits["max_pbo"])
    return {
        "sharpe": _safe_float(summary.get("sharpe")),
        "total_return": _safe_float(summary.get("total_return")),
        "bootstrap_ci_low": _safe_float(bootstrap.get("ci_low")),
        "bootstrap_ci_high": _safe_float(bootstrap.get("ci_high")),
        "deflated_sharpe": dsr.get("dsr") if dsr.get("evaluated") else None,
        "pbo": pbo.get("pbo") if pbo.get("evaluated") else None,
        "pbo_eligible": bool(pbo.get("pbo_eligible", pbo.get("evaluated", False))),
        "pbo_evaluated": bool(pbo.get("evaluated", False)),
        "pbo_reason": pbo.get("reason"),
        # Null rejected after adjustment = significant = passes MT; the
        # candidate is MT-rejected when NOT significant. Pass 2 overwrites
        # with the full-family verdict including evaluability.
        "multiple_testing_rejected": candidate_id not in multiple_testing.get("rejected_holm_bh", []),
        "multiple_testing_n_tests": multiple_testing.get("n_tests"),
        "limits": {"min_validation_dsr": min_dsr, "max_pbo": max_pbo},
        "pass": bool(
            _safe_float(summary.get("sharpe")) > 0
            and _safe_float(summary.get("total_return")) > 0
            and _safe_float(bootstrap.get("ci_low")) > 0
            and _safe_float(dsr.get("dsr")) >= min_dsr
            and bool(pbo.get("evaluated", False))
            and bool(pbo.get("pbo_eligible", pbo.get("evaluated", False)))
            and _safe_float(pbo.get("pbo")) <= max_pbo
        ),
    }


# Resume claim detection is the canonical registry decision under the
# APEX-002 normalization contract; pipeline does not reinterpret claims.
_claims_paper_trading = _manifest_claims_paper_trading

#: Final candidate lifecycles a genuine completed cycle can record
#: (``_lifecycle_decision`` caps below PAPER_TRADING; coverage and
#: validation failures are REJECTED). Anything else — including
#: non-string claims — is not a bundle a cycle produced (C-F3).
_FINAL_LIFECYCLES = frozenset(
    {"REJECTED", "CONDITIONALLY_ACCEPTED", "APPROVED_FOR_REVIEW"}
)

_CANDIDATE_REQUIRED_KEYS = frozenset(
    {
        "candidate_id", "hypothesis_id", "title", "family", "statement",
        "math", "rationale", "falsification", "selected_variants",
        "selection_frequency", "fold_sharpes", "oos_returns", "summary",
        "bootstrap", "dsr", "pbo", "stress", "regime", "risk",
        "adversarial", "statistical", "parameter_sensitivity",
        "multiple_testing", "lifecycle", "source_type",
        "paper_trading_eligible", "promotion_requirements",
        "lifecycle_cap_reason", "rejection_stage", "rejection_reason",
        "rank", "limitations", "registry_run_id",
    }
)


def _finite_number(value: Any) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _contains_nonfinite(value: Any) -> bool:
    stack = [value]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if isinstance(current, float) and not math.isfinite(current):
            return True
        if isinstance(current, Mapping):
            if id(current) in seen:
                continue
            seen.add(id(current))
            stack.extend(current.values())
        elif isinstance(current, (list, tuple)):
            if id(current) in seen:
                continue
            seen.add(id(current))
            stack.extend(current)
    return False


def _bound_equal(left: Any, right: Any) -> bool:
    try:
        return _jsonable(left) == _jsonable(right)
    except ValueError:
        return False


def _verify_resume_substance(
    existing: Mapping[str, Any],
    candidates_payload: Mapping[str, Any],
    coverage: Mapping[str, Any],
    rows: Mapping[str, list[Mapping[str, Any]]],
    cycle_id: str,
    config: Mapping[str, Any],
) -> str | None:
    """Substantive (not shape-only) resume verification (C-F3).

    Cross-binds every evidence file to the manifest's embedded copy,
    checks candidate/fold/variant identity and counts against the
    deterministic hypothesis/variant family, recomputes aggregates
    (hypothesis_lifecycle, ranking, coverage, multiple-testing
    family), enforces the final-lifecycle schema and provenance cap,
    and requires finite metrics. A fully self-consistent fabricated
    bundle can still pass: this verifies internal substance and
    consistency, not authenticity (attestation != authentication).
    """
    candidates = candidates_payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return "candidates.json candidate list is empty"
    hypotheses = build_hypotheses()
    variants = build_variants(hypotheses)
    expected_candidates = {h.id: h.candidate_id for h in hypotheses}
    variant_hypothesis = {v.id: v.hypothesis_id for v in variants}
    if len(candidates) != len(expected_candidates):
        return "candidate count does not match the hypothesis family"
    by_hypothesis: dict[str, Mapping[str, Any]] = {}
    registry_ids: set[str] = set()
    for candidate in candidates:
        if not _CANDIDATE_REQUIRED_KEYS.issubset(candidate):
            return "candidate record is missing required evidence fields"
        hypothesis_id = candidate.get("hypothesis_id")
        if (
            not isinstance(hypothesis_id, str)
            or expected_candidates.get(hypothesis_id)
            != candidate.get("candidate_id")
            or hypothesis_id in by_hypothesis
        ):
            return "candidate identity does not match the hypothesis family"
        by_hypothesis[hypothesis_id] = candidate
        if not isinstance(candidate.get("lifecycle"), str) or candidate["lifecycle"] not in _FINAL_LIFECYCLES:
            return "candidate lifecycle is not a final cycle lifecycle"
        rank = candidate.get("rank")
        if rank is not None and (
            not isinstance(rank, int) or isinstance(rank, bool) or rank < 1
        ):
            return "candidate rank is not a positive integer or null"
        if candidate.get("paper_trading_eligible") is not False:
            return "candidate claims paper-trading eligibility"
        run_id = candidate.get("registry_run_id")
        if not isinstance(run_id, str) or not run_id.strip() or run_id in registry_ids:
            return "candidate has no unique registry run binding"
        registry_ids.add(run_id)
        for field in ("title", "family", "statement"):
            if not isinstance(candidate.get(field), str) or not candidate[field].strip():
                return f"candidate {field} is not substantive text"
        for field in (
            "bootstrap", "dsr", "pbo", "stress", "regime", "risk",
            "adversarial", "statistical", "parameter_sensitivity",
            "multiple_testing", "selection_frequency",
        ):
            if not isinstance(candidate.get(field), Mapping):
                return f"candidate {field} evidence is not a mapping"
        if not isinstance(candidate.get("selected_variants"), list) or not all(
            isinstance(v, str) and variant_hypothesis.get(v) == hypothesis_id
            for v in candidate["selected_variants"]
        ):
            return "candidate selected_variants do not bind to its hypothesis"
        for field in ("fold_sharpes", "oos_returns"):
            values = candidate.get(field)
            if not isinstance(values, list) or not all(
                _finite_number(v) for v in values
            ):
                return f"candidate {field} contains non-finite values"
        coverage_rejected = candidate.get("rejection_stage") == "coverage"
        if coverage_rejected:
            if candidate["lifecycle"] != "REJECTED" or candidate.get("summary") is not None:
                return "coverage tombstone is not a rejected null-summary record"
        else:
            summary = candidate.get("summary")
            if not isinstance(summary, Mapping) or not all(
                _finite_number(summary.get(f))
                for f in ("sharpe", "total_return", "max_drawdown")
            ):
                return "candidate summary metrics are missing or non-finite"
            if not candidate["oos_returns"]:
                return "evaluated candidate has no out-of-sample returns"
    if set(by_hypothesis) != set(expected_candidates):
        return "candidate family is incomplete"

    folds = existing.get("folds")
    if not isinstance(folds, list) or not folds or not all(
        isinstance(f, Mapping) for f in folds
    ):
        return "manifest has no substantive fold definitions"
    fold_ids = [f.get("fold_id") for f in folds]
    if (
        not all(isinstance(f, int) and not isinstance(f, bool) for f in fold_ids)
        or len(set(fold_ids)) != len(fold_ids)
        or len(folds) != config.get("folds")
    ):
        return "manifest folds do not bind to the requested config"
    fold_id_set = set(fold_ids)

    # Evidence files must exactly cross-bind to the manifest copies.
    for name, manifest_key in (
        ("evidence/fold_results.jsonl", "fold_results"),
        ("evidence/candidate_fold_results.jsonl", "candidate_fold_results"),
        ("evidence/variant_fold_results.jsonl", "variant_fold_results"),
        ("evidence/candidate_metrics.jsonl", "candidates"),
    ):
        if not _bound_equal(rows[name], existing.get(manifest_key)):
            return f"{name} contradicts the manifest {manifest_key}"
    if not _bound_equal(coverage, existing.get("coverage_rejections")):
        return "coverage_rejections contradicts the manifest"
    for key in ("ranking", "multiple_testing"):
        if not _bound_equal(candidates_payload.get(key), existing.get(key)):
            return f"candidates.json {key} contradicts the manifest"
    agent_activity = existing.get("agent_activity")
    if not isinstance(agent_activity, list) or not agent_activity or not all(
        isinstance(e, Mapping) for e in agent_activity
    ):
        return "manifest has no substantive agent_activity record"
    expected_events = [
        {"event": "agent_activity", **dict(event)} for event in agent_activity
    ]
    events = rows["evidence/events.jsonl"]
    if not (
        _bound_equal(events, expected_events)
        or _bound_equal(
            events,
            expected_events + [{"event": "cycle_completed", "cycle_id": cycle_id}],
        )
    ):
        return "events.jsonl contradicts the manifest agent_activity"

    fold_rows = rows["evidence/fold_results.jsonl"]
    if len(fold_rows) != len(folds) or not all(
        isinstance(r.get("fold_id"), int)
        and not isinstance(r.get("fold_id"), bool)
        for r in fold_rows
    ) or {r["fold_id"] for r in fold_rows} != fold_id_set:
        return "fold_results do not cover exactly the manifest folds"
    for row in fold_rows:
        selection = row.get("selection")
        if selection is None:
            if not isinstance(row.get("reason"), str) or not row["reason"].strip():
                return "fold_result without selection has no reason"
        elif not isinstance(selection, str) or selection not in variant_hypothesis or not all(
            _finite_number(row.get(f))
            for f in ("train_sharpe", "test_sharpe", "test_total_return")
        ) or not (
            isinstance(row.get("test_trades"), int)
            and not isinstance(row.get("test_trades"), bool)
            and row["test_trades"] >= 0
        ):
            return "fold_result selection/metrics are not substantive"

    variant_rows = rows["evidence/variant_fold_results.jsonl"]
    if len(variant_rows) != len(variants) * len(folds):
        return "variant_fold_results do not cover every variant x fold"
    seen_variant_folds: set[tuple[Any, Any]] = set()
    for row in variant_rows:
        if not isinstance(row.get("variant_id"), str) or not isinstance(
            row.get("hypothesis_id"), str
        ) or not isinstance(row.get("fold_id"), int) or isinstance(
            row.get("fold_id"), bool
        ):
            return "variant_fold_result identity does not bind to the family"
        key = (row["variant_id"], row["fold_id"])
        if (
            key in seen_variant_folds
            or variant_hypothesis.get(row.get("variant_id"))
            != row.get("hypothesis_id")
            or expected_candidates.get(row.get("hypothesis_id"))
            != row.get("candidate_id")
            or row.get("fold_id") not in fold_id_set
            or not isinstance(row.get("valid"), bool)
            or not isinstance(row.get("selected"), bool)
            or not isinstance(row.get("global_selected"), bool)
        ):
            return "variant_fold_result identity does not bind to the family"
        seen_variant_folds.add(key)
        if row["valid"]:
            if row.get("error") is not None or not all(
                _finite_number(row.get(f))
                for f in ("train_sharpe", "test_sharpe", "test_total_return",
                          "test_max_drawdown")
            ):
                return "valid variant_fold_result metrics are not substantive"
        elif not isinstance(row.get("error"), str) or not row["error"].strip() or row["selected"]:
            return "invalid variant_fold_result has no recorded error"
    candidate_rows = rows["evidence/candidate_fold_results.jsonl"]
    selected_rows = [r for r in variant_rows if r.get("selected")]
    if not _bound_equal(
        sorted(candidate_rows, key=lambda r: json.dumps(_jsonable(r), sort_keys=True)),
        sorted(selected_rows, key=lambda r: json.dumps(_jsonable(r), sort_keys=True)),
    ):
        return "candidate_fold_results are not exactly the selected variant rows"
    for hypothesis_id, candidate in by_hypothesis.items():
        own_selected = sorted(
            (r for r in selected_rows if r["hypothesis_id"] == hypothesis_id),
            key=lambda r: r["fold_id"],
        )
        if candidate.get("rejection_stage") == "coverage":
            if hypothesis_id not in coverage:
                return "coverage tombstone has no coverage rejection record"
            continue
        if (
            [r["fold_id"] for r in own_selected] != sorted(fold_id_set)
            or [r["variant_id"] for r in own_selected]
            != candidate["selected_variants"]
            or len(candidate["fold_sharpes"]) != len(folds)
            or not _bound_equal(
                candidate["fold_sharpes"],
                [r["test_sharpe"] for r in own_selected],
            )
        ):
            return "candidate fold evidence does not bind to selected variants"
    if set(coverage) != {
        h for h, c in by_hypothesis.items()
        if c.get("rejection_stage") == "coverage"
    } or not all(
        isinstance(v, str) and v.strip() for v in coverage.values()
    ):
        return "coverage_rejections do not bind to coverage tombstones"

    lifecycle_counts: dict[str, int] = {}
    for candidate in candidates:
        lifecycle_counts[candidate["lifecycle"]] = (
            lifecycle_counts.get(candidate["lifecycle"], 0) + 1
        )
    expected_hypothesis_lifecycle = {
        "attempted": len(candidates),
        "complete_coverage": sum(
            1 for c in candidates if c.get("rejection_stage") != "coverage"
        ),
        "coverage_rejected": sum(
            1 for c in candidates if c.get("rejection_stage") == "coverage"
        ),
        "by_lifecycle": dict(sorted(lifecycle_counts.items())),
    }
    if not _bound_equal(
        existing.get("hypothesis_lifecycle"), expected_hypothesis_lifecycle
    ):
        return "hypothesis_lifecycle contradicts the candidates"

    ranking = existing.get("ranking")
    eligible = [c for c in candidates if c["lifecycle"] != "REJECTED"]
    if not isinstance(ranking, list) or len(ranking) != len(eligible):
        return "ranking does not cover exactly the non-rejected candidates"
    ranked_ids = []
    for index, entry in enumerate(ranking, start=1):
        if not isinstance(entry, Mapping):
            return "ranking entry is not a mapping"
        if not isinstance(entry.get("hypothesis_id"), str) or not isinstance(
            entry.get("rank"), int
        ) or isinstance(entry.get("rank"), bool):
            return "ranking entry contradicts its candidate"
        candidate = by_hypothesis.get(entry["hypothesis_id"])
        if (
            candidate is None
            or entry.get("rank") != index
            or candidate.get("rank") != index
            or entry.get("candidate_id") != candidate["candidate_id"]
            or entry.get("lifecycle") != candidate["lifecycle"]
            or not _bound_equal(entry.get("dsr"), candidate["dsr"].get("dsr"))
            or not _bound_equal(
                entry.get("sharpe"), _safe_float(candidate["summary"].get("sharpe"))
            )
        ):
            return "ranking entry contradicts its candidate"
        ranked_ids.append(entry["hypothesis_id"])
    if set(ranked_ids) != {c["hypothesis_id"] for c in eligible} or any(
        c.get("rank") is not None
        for c in candidates
        if c["lifecycle"] == "REJECTED"
    ):
        return "candidate ranks contradict their lifecycles"

    mt = existing.get("multiple_testing")
    if not isinstance(mt, Mapping):
        return "manifest has no multiple-testing record"
    family = set(expected_candidates)
    for field in ("p_values", "holm_p", "bh_q"):
        values = mt.get(field)
        if not isinstance(values, Mapping) or set(values) != family or not all(
            _finite_number(v) and 0.0 <= float(v) <= 1.0
            for v in values.values()
        ):
            return f"multiple_testing {field} does not bind to the family"
    if mt.get("n_tests") != len(family) or isinstance(
        mt.get("n_tests"), bool
    ) or not all(
        isinstance(mt.get(f), list)
        and all(isinstance(item, str) for item in mt[f])
        and set(mt[f]).issubset(family)
        for f in ("rejected_holm_bh", "not_evaluated")
    ):
        return "multiple_testing family accounting is inconsistent"
    for candidate in candidates:
        if not _bound_equal(candidate["multiple_testing"], mt):
            return "candidate multiple_testing contradicts the cycle record"

    data = existing.get("data")
    if not isinstance(data, Mapping):
        return "manifest has no data provenance record"
    manifest_source_type = data.get("source_type")
    normalized_source_type = (
        _normalized_value(manifest_source_type)
        if isinstance(manifest_source_type, str)
        else None
    )
    for candidate in candidates:
        candidate_source_type = candidate.get("source_type")
        normalized_candidate = (
            _normalized_value(candidate_source_type)
            if isinstance(candidate_source_type, str)
            else None
        )
        if normalized_candidate != (normalized_source_type or None):
            return "candidate source_type contradicts manifest provenance"
        if candidate["lifecycle"] == "APPROVED_FOR_REVIEW":
            decision = _provenance_decision(
                {
                    "source_type": manifest_source_type,
                    "source": data.get("source"),
                    "fingerprint": data.get("fingerprint"),
                }
            )
            if (
                not decision.eligible
                or normalized_source_type not in _REVIEW_ELIGIBLE_SOURCE_TYPES
                or config.get("approve_for_review") is not True
                or not str(config.get("approved_by") or "").strip()
                or not str(config.get("approval_ref") or "").strip()
            ):
                return "APPROVED_FOR_REVIEW exceeds the provenance/approval cap"
    if _contains_nonfinite(existing) or _contains_nonfinite(candidates_payload) or _contains_nonfinite(coverage) or _contains_nonfinite(rows):
        return "bundle contains non-finite numeric values"
    return None



def _verify_resume_bundle(
    output_root: Path,
    existing: Mapping[str, Any],
    cycle_id: str,
    config: Mapping[str, Any],
) -> str | None:
    """Return a rejection reason, or None if the bundle may be resumed.

    Resume trusts nothing it has not verified: status, cycle binding,
    config binding, and every evidence file parsed with shape checks. A
    hand-crafted COMPLETED manifest with dummy evidence is a fresh
    attempt, never a replayed truth.
    """
    if existing.get("status") != "COMPLETED":
        return f"existing manifest status is {existing.get('status')!r}, not COMPLETED"
    if existing.get("cycle_id") != cycle_id:
        return "existing manifest is for a different cycle"
    recorded_config = existing.get("config")
    if not isinstance(recorded_config, Mapping):
        return "existing manifest has no recorded config to bind against"
    try:
        mismatched = [
            field
            for field in _CYCLE_IDENTITY_FIELDS
            if _jsonable(recorded_config.get(field))
            != _jsonable(config.get(field))
        ]
    except ValueError:
        return "existing manifest config is structurally unverifiable"
    if mismatched:
        return (
            "existing manifest config differs from requested config on: "
            + ", ".join(mismatched)
        )
    # APEX-002: a tournament cycle can never legitimately record
    # PAPER_TRADING (that status requires registry promotion outside
    # the cycle). A manifest claiming it — legacy, forged, or from a
    # pre-fix run — is not replayed as truth; it is a fresh attempt.
    # The claim scan is normalized and recursive: case/whitespace
    # variants, nested lifecycle fields, and paper_trading_eligible
    # claims anywhere in the manifest all refuse resume.
    if _claims_paper_trading(existing):
        return (
            "existing manifest claims PAPER_TRADING lifecycle, which a "
            "tournament cycle cannot grant (APEX-002)"
        )
    required = (
        "candidates.json",
        "evidence/fold_results.jsonl",
        "evidence/coverage_rejections.json",
        "evidence/candidate_metrics.jsonl",
        "evidence/candidate_fold_results.jsonl",
        "evidence/variant_fold_results.jsonl",
        "evidence/events.jsonl",
    )
    missing = [name for name in required if not (output_root / name).is_file()]
    if missing:
        return "COMPLETED manifest but evidence missing: " + ", ".join(missing)
    try:
        if (output_root / "candidates.json").stat().st_size > _MAX_STORED_JSON_BYTES:
            return "COMPLETED manifest but candidates.json exceeds byte bound"
        candidates_payload = json.loads(
            (output_root / "candidates.json").read_text(encoding="utf-8")
        )
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return "COMPLETED manifest but candidates.json does not parse"
    if not isinstance(candidates_payload, Mapping):
        return "candidates.json is not a mapping"
    if candidates_payload.get("cycle_id") != cycle_id:
        return "candidates.json belongs to a different cycle"
    if not isinstance(candidates_payload.get("candidates"), list):
        return "candidates.json has no candidate list"
    if not all(
        isinstance(entry, Mapping) for entry in candidates_payload["candidates"]
    ):
        return "candidates.json candidate entries are not mappings"
    try:
        candidates_match = _jsonable(
            existing.get("candidates")
        ) == _jsonable(candidates_payload["candidates"])
    except ValueError:
        return "manifest candidates are structurally unverifiable"
    if not candidates_match:
        return "manifest candidates contradict candidates.json"
    try:
        if (
            output_root / "evidence/coverage_rejections.json"
        ).stat().st_size > _MAX_STORED_JSON_BYTES:
            return "evidence/coverage_rejections.json exceeds byte bound"
        coverage = json.loads(
            (output_root / "evidence/coverage_rejections.json").read_text(
                encoding="utf-8"
            )
        )
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return "evidence/coverage_rejections.json does not parse"
    if not isinstance(coverage, Mapping):
        return "evidence/coverage_rejections.json is not a mapping"
    parsed_rows: dict[str, list[Mapping[str, Any]]] = {}
    for name in (
        "evidence/fold_results.jsonl",
        "evidence/candidate_metrics.jsonl",
        "evidence/candidate_fold_results.jsonl",
        "evidence/variant_fold_results.jsonl",
        "evidence/events.jsonl",
    ):
        try:
            if (output_root / name).stat().st_size > _MAX_STORED_JSON_BYTES:
                return f"{name} exceeds byte bound"
            lines = [
                line
                for line in (output_root / name)
                .read_text(encoding="utf-8")
                .splitlines()
                if line.strip()
            ]
        except (OSError, UnicodeDecodeError):
            return f"{name} is unreadable"
        if not lines:
            # Genuine emptiness is narrow: candidate_fold_results is empty
            # only when no hypothesis selected a variant in any fold.
            # Anything else empty is not a bundle a completed cycle can
            # produce (tombstones keep candidate_metrics non-empty).
            if name == "evidence/candidate_fold_results.jsonl" and not any(
                entry.get("selected_variants")
                for entry in candidates_payload["candidates"]
            ):
                parsed_rows[name] = []
                continue
            return f"{name} is empty; a genuine completed cycle cannot produce it"
        parsed_rows[name] = []
        for line in lines:
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                return f"{name} contains unparseable rows"
            if not isinstance(row, Mapping):
                return f"{name} contains non-mapping rows"
            parsed_rows[name].append(row)
    # Shape is not substance (C-F3): cross-bind evidence to the
    # manifest, family identity, aggregates, lifecycle schema, and
    # provenance cap before any resume replay.
    try:
        return _verify_resume_substance(
            existing, candidates_payload, coverage, parsed_rows, cycle_id, config
        )
    except (TypeError, ValueError, OverflowError, RecursionError):
        # Totality: malformed bundle values refuse resume (fresh
        # attempt), never crash the cycle.
        return "evidence bundle is structurally unverifiable"


def run_cycle(config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Run a full APEX research cycle and return a compact, serializable result.

    The returned mapping includes the full evidence bundle path and the final
    lifecycle decision.  No live-trading path is exposed by this module.
    """
    config = _default_config(config)
    cycle_id = _cycle_id(config)
    output_root = Path(str(config["output_dir"])) / cycle_id
    manifest_path = output_root / "manifest.json"

    # Resume only a verified completion: the manifest must say COMPLETED
    # for this cycle and the evidence it claims must actually exist and
    # parse. Anything else is a fresh attempt, with the reason recorded —
    # a hand-crafted or crash-orphaned manifest is never replayed as truth.
    previous_attempts: list[dict[str, Any]] = []
    resume_rejected_reason: str | None = None
    if manifest_path.exists():
        try:
            if manifest_path.stat().st_size > _MAX_STORED_JSON_BYTES:
                raise ValueError("manifest exceeds stored-JSON byte bound")
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError, RecursionError):
            existing = None
            resume_rejected_reason = "existing manifest is unreadable"
        if existing is not None and not isinstance(existing, dict):
            existing = None
            resume_rejected_reason = "existing manifest is not a mapping"
        if isinstance(existing, dict):
            prior = existing.get("previous_attempts")
            if isinstance(prior, list):
                previous_attempts.extend(
                    entry for entry in prior if isinstance(entry, dict)
                )
            previous_attempts.append(
                {
                    "status": existing.get("status"),
                    "failure_reason": existing.get("failure_reason"),
                    "started_at": existing.get("started_at"),
                    "completed_at": existing.get("completed_at"),
                }
            )
            if config.get("resume") and not config.get("force"):
                resume_rejected_reason = _verify_resume_bundle(
                    output_root, existing, cycle_id, config
                )
                if resume_rejected_reason is None:
                    return {**existing, "resumed": True}

    manifest: dict[str, Any] = {
        "cycle_id": cycle_id,
        "status": "RUNNING",
        "started_at": _utc_now(),
        "config": _jsonable(config),
        "cycle": config["cycle"],
        "completed_at": None,
        # Failure history is preserved across reruns, never overwritten.
        "previous_attempts": previous_attempts,
    }
    if resume_rejected_reason is not None and config.get("resume"):
        manifest["resume_rejected_reason"] = resume_rejected_reason
    output_root.mkdir(parents=True, exist_ok=True)
    # If this first write fails there is nowhere to record the failure;
    # the exception propagates and no state claims otherwise.
    _atomic_write_json(manifest_path, manifest)

    registry: ExperimentRegistry | None = None
    try:
        # Registry construction is inside the failure handler: a constructor
        # failure produces a FAILED manifest with the reason, never a
        # manifest stuck at RUNNING.
        registry = ExperimentRegistry(config["registry_path"])
        try:
            experiment = registry.get_experiment(config["experiment_name"])
            experiment_id = str(experiment["id"])
        except ExperimentNotFound:
            experiment_id = registry.create_experiment(
                config["experiment_name"],
                description="Autonomous APEX evidence-driven research tournament",
                owner="APEX",
            )

        panel = load_panel(config)
        source_type = next(
            (
                value
                for key, value in panel.provenance.items()
                if _normalized_key(key) == "source_type"
            ),
            None,
        )
        quality = panel.quality()
        folds = make_folds(
            len(panel),
            folds=config["folds"],
            min_test_bars=config["min_test_bars"],
            embargo=config["embargo"],
            fold_bounds=config.get("fold_bounds"),
        )
        data_audit = _data_audit(panel, folds, quality)
        manifest["folds"] = folds
        manifest["data_audit"] = data_audit
        pbo_status = _pbo_status(len(folds), config["min_folds"])
        manifest["pbo_status"] = pbo_status
        for warning in pbo_status["warnings"]:
            warnings.warn(warning, UserWarning, stacklevel=2)
        manifest["validation"] = {
            "pbo": pbo_status,
            "folds_requested": int(config["folds"]),
            "folds_actual": len(folds),
        }
        if not data_audit["passed"]:
            manifest["status"] = "FAILED"
            manifest["failure_reason"] = "data audit failed"
            _atomic_write_json(manifest_path, manifest)
            raise BacktestError(
                "data audit failed: " + "; ".join(data_audit.get("failures", []))
            )

        hypotheses = build_hypotheses()
        variants = build_variants(hypotheses)
        baseline = Variant(
            id="V-BASELINE",
            hypothesis_id="BASELINE",
            name="Equal-weight buy-and-hold",
            strategy_kind="equal_weight",
            params={},
            is_baseline=True,
        )
        all_variants = [baseline, *variants]
        hypotheses_by_id = {hypothesis.id: hypothesis for hypothesis in hypotheses}
        variants_by_id = {variant.id: variant for variant in variants}

        cost_model = CostModel()
        risk_config = RiskConfig()
        fold_results: list[dict[str, Any]] = []
        candidate_fold_records: dict[str, list[dict[str, Any]]] = {
            hypothesis.id: [] for hypothesis in hypotheses
        }
        baseline_fold_records: list[dict[str, Any]] = []
        hypothesis_by_variant = {
            variant.id: variant.hypothesis_id for variant in variants
        }
        invalid_variant_folds: dict[str, list[dict[str, Any]]] = {
            hypothesis.id: [] for hypothesis in hypotheses
        }
        chosen_by_hypothesis: dict[str, str] = {}
        # Per-variant OOS return moments across folds, for the cross-trial
        # Sharpe variance DSR requires (T9): variant_id -> [n, sum, sumsq,
        # folds_valid]. Only complete-coverage variants enter the variance.
        variant_moments: dict[str, list[float]] = {}
        baseline_by_fold: dict[int, dict[str, Any]] = {}

        # Standardized fold execution: every variant is run on train and test,
        # the train objective selects the variant, and only the test fold is
        # used for evidence.  This avoids selecting parameters on OOS data.
        for fold in folds:
            fold_metrics: dict[str, dict[str, Any]] = {}
            for variant in all_variants:
                if variant.id == baseline.id:
                    continue
                metrics = _fold_result(
                    panel,
                    variant,
                    fold,
                    cost_model=cost_model,
                    risk_config=risk_config,
                    run_prefix=f"{cycle_id}-{fold['fold_id']}",
                )
                fold_metrics[variant.id] = metrics
                if not metrics.get("valid"):
                    invalid_variant_folds[variant.hypothesis_id].append(
                        {
                            "variant_id": variant.id,
                            "fold_id": int(fold["fold_id"]),
                            "error": str(metrics.get("error", "invalid fold metrics")),
                        }
                    )
            baseline_metrics = _fold_result(
                panel,
                baseline,
                fold,
                cost_model=cost_model,
                risk_config=risk_config,
                run_prefix=f"{cycle_id}-{fold['fold_id']}",
            )
            if baseline_metrics.get("valid"):
                baseline_fold_records.append(baseline_metrics)
                baseline_by_fold[int(fold["fold_id"])] = baseline_metrics

            valid = {
                variant_id: metrics
                for variant_id, metrics in fold_metrics.items()
                if metrics.get("valid")
            }
            if not valid:
                fold_results.append(
                    {
                        "fold_id": fold["fold_id"],
                        "selection": None,
                        "reason": "no valid variant",
                    }
                )
                continue
            selected_id = max(
                valid,
                key=lambda variant_id: _safe_float(valid[variant_id].get("train_sharpe")),
            )
            selected = valid[selected_id]
            fold_results.append(
                {
                    "fold_id": fold["fold_id"],
                    "selection": selected_id,
                    "train_sharpe": _safe_float(selected.get("train_sharpe")),
                    "test_sharpe": _safe_float(selected.get("test_sharpe")),
                    "test_total_return": _safe_float(selected.get("test_total_return")),
                    "test_trades": int(selected.get("test_trades", 0)),
                    "baseline_test_sharpe": _safe_float(baseline_metrics.get("test_sharpe"))
                    if baseline_metrics.get("valid")
                    else None,
                }
            )
            chosen_by_hypothesis.clear()
            for hypothesis in hypotheses:
                valid_variant_ids = [
                    variant_id
                    for variant_id in valid
                    if hypothesis_by_variant.get(variant_id) == hypothesis.id
                ]
                if valid_variant_ids:
                    chosen_by_hypothesis[hypothesis.id] = max(
                        valid_variant_ids,
                        key=lambda variant_id: _safe_float(
                            valid[variant_id].get("train_sharpe")
                        ),
                    )
            for variant_id, metrics in valid.items():
                hypothesis_id = hypothesis_by_variant.get(variant_id)
                if hypothesis_id is None:
                    raise RuntimeError(
                        f"variant {variant_id} has no hypothesis mapping during fold evidence"
                    )
                is_chosen = chosen_by_hypothesis.get(hypothesis_id) == variant_id
                moments = variant_moments.setdefault(variant_id, [0.0, 0.0, 0.0, 0.0])
                returns = [float(value) for value in metrics.get("test_returns", [])]
                moments[0] += len(returns)
                moments[1] += sum(returns)
                moments[2] += sum(value * value for value in returns)
                moments[3] += 1
                candidate_fold_records[hypothesis_id].append(
                    {
                        "fold_id": fold["fold_id"],
                        "variant_id": variant_id,
                        "train_sharpe": _safe_float(metrics.get("train_sharpe")),
                        "effective_test_start": int(metrics.get("effective_test_start", fold["test_start"])),
                        "effective_test_end": int(metrics["effective_test_end"]),
                        "effective_train_start": int(metrics.get("effective_train_start", fold["train_start"])),
                        "test_sharpe": _safe_float(metrics.get("test_sharpe")),
                        "test_total_return": _safe_float(metrics.get("test_total_return")),
                        "test_max_drawdown": _safe_float(metrics.get("test_max_drawdown")),
                        "test_trades": int(metrics.get("test_trades", 0)),
                        "test_returns": [float(value) for value in metrics.get("test_returns", [])]
                        if is_chosen
                        else [],
                        "selected": is_chosen,
                        "global_selected": variant_id == selected_id,
                    }
                )

        # Candidate evidence is built per hypothesis from that
        # hypothesis's own walk-forward-selected variant on every fold, so
        # each hypothesis has complete fold evidence instead of only the
        # globally winning variant.  ``candidate_fold_records`` also keeps
        # every valid variant-fold observation for parameter sensitivity.
        candidates: list[dict[str, Any]] = []
        coverage_rejections: dict[str, str] = {}
        fold_sharpes_for_testing: dict[str, list[float]] = {}
        fold_sharpes_for_pbo: dict[str, list[float]] = {}

        def _tombstone(hypothesis, reason, selected_records):
            """Candidate record for an attempted hypothesis that failed
            coverage (T7). It is preserved, counted in the multiple-testing
            family with p=1.0, recorded in the registry as REJECTED, and
            can never be promoted. Evidence fields are explicitly null /
            unevaluable rather than absent."""
            return {
                "candidate_id": hypothesis.candidate_id,
                "hypothesis_id": hypothesis.id,
                "title": hypothesis.title,
                "family": hypothesis.family,
                "statement": hypothesis.statement,
                "math": hypothesis.math,
                "rationale": hypothesis.rationale,
                "falsification": hypothesis.falsification,
                "selected_variants": [
                    str(record["variant_id"]) for record in selected_records
                ],
                "selection_frequency": {},
                "fold_sharpes": [],
                "oos_returns": [],
                "summary": None,
                "bootstrap": {"evaluated": False},
                "dsr": {"evaluated": False, "dsr": None, "reason": reason},
                "pbo": {"evaluated": False, "pbo": None, "reason": reason},
                "stress": {"valid": False, "sharpe": None, "total_return": None,
                           "max_drawdown": None, "error": reason},
                "regime": {"evaluated": False, "reason": reason, "regimes": []},
                "risk": {"passed": False, "reason": reason},
                "adversarial": {"survived": False, "reason": reason},
                "statistical": {"pass": False, "reason": reason},
                "parameter_sensitivity": {"evaluated": False, "reason": reason},
                "lifecycle": "REJECTED",
                "source_type": (
                    source_type.strip().lower()
                    if isinstance(source_type, str)
                    and len(source_type) <= 64
                    else None
                ),
                "paper_trading_eligible": False,
                "promotion_requirements": list(_PROMOTION_REQUIREMENTS),
                "lifecycle_cap_reason": "coverage-rejected; never promotable",
                "rejection_stage": "coverage",
                "rejection_reason": f"Coverage rejected: {reason}",
                "rank": None,
                "limitations": [
                    "Coverage-rejected before evidence construction; preserved "
                    "for multiple-testing accounting (T7).",
                ],
                "registry_run_id": None,
            }
        all_fold_ids = {int(fold["fold_id"]) for fold in folds}
        folds_by_id = {int(fold["fold_id"]): fold for fold in folds}
        for hypothesis in hypotheses:
            records = candidate_fold_records.get(hypothesis.id, [])
            selected_records = [record for record in records if record.get("selected")]
            if not selected_records:
                coverage_rejections[hypothesis.id] = "no valid fold selection"
                candidates.append(
                    _tombstone(hypothesis, "no valid fold selection", selected_records)
                )
                continue
            selected_records = sorted(selected_records, key=lambda record: int(record["fold_id"]))
            selected_fold_ids = {int(record["fold_id"]) for record in selected_records}
            missing_folds = sorted(all_fold_ids - selected_fold_ids)
            if missing_folds or len(selected_records) != len(all_fold_ids):
                reason = (
                    "incomplete fold coverage: missing folds "
                    + ", ".join(str(fold_id) for fold_id in missing_folds)
                    + f"; selected {len(selected_records)}/{len(all_fold_ids)}"
                )
                coverage_rejections[hypothesis.id] = reason
                candidates.append(_tombstone(hypothesis, reason, selected_records))
                continue
            oos_returns: list[float] = []
            fold_sharpes: list[float] = []
            oos_timestamps: list[int] = []
            coverage_error: str | None = None
            for record in selected_records:
                fold_id = int(record["fold_id"])
                fold = folds_by_id[fold_id]
                values = [float(value) for value in record.get("test_returns", [])]
                if "effective_test_end" not in record:
                    coverage_error = f"fold {fold_id} selected evidence has no effective_test_end"
                    break
                effective_start = int(record.get("effective_test_start", fold["test_start"]))
                effective_end = int(record["effective_test_end"])
                if (
                    not values
                    or effective_end - effective_start != len(values) + 1
                    or effective_start < int(fold["test_start"])
                    or effective_end > int(fold["test_end"])
                ):
                    coverage_error = (
                        f"fold {fold_id} selected evidence window is "
                        f"[{effective_start}, {effective_end}) for {len(values)} returns; "
                        f"expected [{int(fold['test_start'])}, {int(fold['test_end'])}]"
                    )
                    break
                fold_timestamps = panel.timestamps[effective_start + 1 : effective_end]
                if len(fold_timestamps) != len(values):
                    coverage_error = (
                        f"fold {fold_id} selected evidence has {len(values)} returns "
                        f"over {len(fold_timestamps)} timestamps; expected {len(values)}"
                    )
                    break
                if not all(math.isfinite(value) for value in values):
                    coverage_error = f"fold {fold_id} selected evidence contains non-finite returns"
                    break
                fold_sharpe = _safe_float(record.get("test_sharpe"))
                if not math.isfinite(fold_sharpe):
                    coverage_error = f"fold {fold_id} selected Sharpe is non-finite"
                    break
                oos_returns.extend(values)
                oos_timestamps.extend(int(value) for value in fold_timestamps)
                fold_sharpes.append(fold_sharpe)
            if coverage_error is not None:
                coverage_rejections[hypothesis.id] = coverage_error
                candidates.append(
                    _tombstone(hypothesis, coverage_error, selected_records)
                )
                continue
            if not oos_returns:
                coverage_rejections[hypothesis.id] = "no out-of-sample returns"
                candidates.append(
                    _tombstone(hypothesis, "no out-of-sample returns", selected_records)
                )
                continue
            fold_sharpes_for_testing[hypothesis.id] = fold_sharpes
            fold_sharpes_for_pbo[hypothesis.id] = fold_sharpes

            stable_seed = int(
                hashlib.sha256(hypothesis.id.encode("utf-8")).hexdigest()[:8], 16
            )
            summary_bundle = _summarize(
                oos_returns, seed=config["seed"] + stable_seed % 100000
            )
            summary = summary_bundle["summary"]
            bootstrap = summary_bundle["bootstrap"]
            # DSR, PBO, and the statistical audit are cycle-level (T4/T9):
            # PBO is computed once on the complete-coverage family and DSR
            # needs the cross-trial variance across all variants, so both
            # are filled in pass 2 with identical cycle statistics for
            # every candidate. Placeholders fail closed until then.
            dsr: dict[str, Any] = {"evaluated": False, "dsr": None,
                                   "reason": "pending cycle-level pass"}
            pbo: dict[str, Any] = {"evaluated": False, "pbo": None,
                                   "reason": "pending cycle-level pass"}

            # Cost stress uses the same walk-forward selection, re-run at
            # doubled explicit costs for each selected fold.
            stress_returns: list[float] = []
            stress_ok = True
            stress_error: str | None = None
            for record in selected_records:
                fold_id = int(record["fold_id"])
                fold = folds_by_id[fold_id]
                variant = variants_by_id[str(record["variant_id"])]
                stress = _stress_metrics(
                    panel,
                    variant,
                    fold,
                    cost_model=cost_model,
                    risk_config=risk_config,
                    multiplier=config["cost_stress_multiplier"],
                    seed=config["seed"],
                )
                if not stress.get("valid"):
                    stress_ok = False
                    stress_error = str(stress.get("error", "invalid stress run"))
                    break
                stress_returns.extend(float(value) for value in stress.get("returns", []))
            if stress_ok and len(stress_returns) == len(oos_returns):
                stress_summary = stats_lib.summarize(
                    stress_returns, periods_per_year=PERIODS_PER_YEAR
                )
                stress = {
                    "valid": True,
                    "summary": stress_summary,
                    "total_return": float(stress_summary["total_return"]),
                    "sharpe": float(stress_summary["sharpe"]),
                    "max_drawdown": float(stress_summary["max_drawdown"]),
                }
            else:
                stress_returns = []
                stress = {
                    "valid": False,
                    "summary": {
                        "total_return": 0.0,
                        "sharpe": 0.0,
                        "max_drawdown": 0.0,
                    },
                    "total_return": 0.0,
                    "sharpe": 0.0,
                    "max_drawdown": 0.0,
                    "error": stress_error or "stress evidence is incomplete",
                }

            # Parameter sensitivity: within-fold dispersion across this
            # hypothesis's variants (T5). Incomplete non-selected variants
            # are recorded, not coverage-rejected; sensitivity unevaluable
            # (a fold with <2 valid variants) fails the adversarial gate
            # closed with the candidate preserved as REJECTED.
            hypothesis_variants = [variant for variant in variants if variant.hypothesis_id == hypothesis.id]
            sensitivity = _parameter_sensitivity(
                records,
                [variant.id for variant in hypothesis_variants],
                all_fold_ids,
                invalid_variant_folds.get(hypothesis.id, []),
                selected_records,
            )

            regime = stats_lib.regime_metrics(
                oos_returns,
                timestamps=oos_timestamps,
                close=np.cumprod(1.0 + np.asarray(oos_returns, dtype=float)),
                window=24,
                min_bars=100,
            )
            limits = {
                "min_fold_sharpe": float(config["min_fold_sharpe"]),
                "max_parameter_sensitivity": float(config["max_parameter_sensitivity"]),
                "min_validation_dsr": float(config["min_validation_dsr"]),
                "max_pbo": float(config["max_pbo"]),
                "max_drawdown": float(config["max_drawdown"]),
                "max_cvar_95": float(config["max_cvar_95"]),
                "min_worst_bar": float(config["min_worst_bar"]),
                "min_stress_sharpe": float(config["min_stress_sharpe"]),
            }
            risk = _risk_audit(summary, stress, regime, limits)
            adversarial = _adversarial_audit(
                summary, stress, {str(i): value for i, value in enumerate(fold_sharpes)}, sensitivity, limits
            )
            # Statistical audit needs cycle-level DSR/PBO/multiple-testing;
            # filled in pass 2. Placeholder fails closed.
            statistical = {"pass": False, "reason": "pending cycle-level pass"}
            candidate = {
                "candidate_id": hypothesis.candidate_id,
                "hypothesis_id": hypothesis.id,
                "title": hypothesis.title,
                "family": hypothesis.family,
                "statement": hypothesis.statement,
                "math": hypothesis.math,
                "rationale": hypothesis.rationale,
                "falsification": hypothesis.falsification,
                "selected_variants": [str(record["variant_id"]) for record in selected_records],
                "selection_frequency": sensitivity["selection_frequency"],
                "fold_sharpes": fold_sharpes,
                "oos_returns": [float(value) for value in oos_returns],
                "summary": summary,
                "bootstrap": bootstrap,
                "dsr": dsr,
                "pbo": pbo,
                "stress": stress,
                "regime": regime,
                "risk": risk,
                "adversarial": adversarial,
                "statistical": statistical,
                "parameter_sensitivity": sensitivity,
                "lifecycle": "IN_VALIDATION",
                "source_type": (
                    source_type.strip().lower()
                    if isinstance(source_type, str)
                    and len(source_type) <= 64
                    else None
                ),
                "paper_trading_eligible": False,
                "promotion_requirements": list(_PROMOTION_REQUIREMENTS),
                "lifecycle_cap_reason": None,
                "rejection_stage": None,
                "rejection_reason": None,
                "limitations": [
                    "Synthetic/public 1-hour data; no intraday order book or depth.",
                    "Backtest execution assumes the configured cost and liquidity model.",
                    "Statistical intervals describe sampling variability, not future performance.",
                ],
                "registry_run_id": None,
            }
            candidates.append(candidate)

        # ---- Pass 2: cycle-level statistics (T4/T7/T9) ----
        # PBO once, on the complete-coverage family only; the identical
        # dict goes to every candidate, tombstones included. Computing it
        # inside the per-hypothesis loop (the previous behavior) gave the
        # first candidates a different, unevaluable statistic than later
        # ones for the same cycle.
        complete_ids = [
            candidate["hypothesis_id"]
            for candidate in candidates
            if candidate.get("rejection_stage") != "coverage"
        ]
        cycle_pbo: dict[str, Any] = dict(
            stats_lib.probability_of_backtest_overfitting(
                fold_sharpes_for_pbo, n_groups=4
            )
        )
        cycle_pbo.update(
            {
                "folds": len(folds),
                "min_folds": config["min_folds"],
                "pbo_min_folds": 4,
                "pbo_eligible": bool(pbo_status["eligible"]),
                "n_strategies_attempted": len(candidates),
                "n_strategies_evaluated": len(complete_ids),
            }
        )
        if not pbo_status["eligible"]:
            cycle_pbo["evaluated"] = False
            cycle_pbo["pbo"] = None
            cycle_pbo["reason"] = pbo_status["reason"] or "PBO not evaluable"
        elif not cycle_pbo.get("evaluated"):
            cycle_pbo["reason"] = (
                f"{cycle_pbo.get('reason')}: {len(complete_ids)} of "
                f"{len(candidates)} attempted hypotheses have complete "
                "fold coverage"
            )
        for candidate in candidates:
            candidate["pbo"] = dict(cycle_pbo)

        # Cross-trial Sharpe variance for DSR (T9): per-variant per-bar
        # Sharpe over complete-coverage variants, variance across them.
        # Fewer than 3 such variants -> DSR unevaluable for every
        # candidate; no fabricated fallback.
        variant_sharpes: list[float] = []
        for variant_id, (n, total, total_sq, folds_valid) in variant_moments.items():
            if folds_valid != len(folds) or n < 2:
                continue
            mean = total / n
            variance = (total_sq - n * mean * mean) / (n - 1)
            if variance > 0:
                variant_sharpes.append(mean / math.sqrt(variance))
        if len(variant_sharpes) >= 3:
            trial_sr_variance: float | None = float(
                np.var(variant_sharpes, ddof=1)
            )
        else:
            trial_sr_variance = None
        dsr_trial_info = {
            "n_trials": len(variants),
            "n_variants_in_variance": len(variant_sharpes),
            "trial_sr_variance": trial_sr_variance,
            "trial_sr_sd": (
                math.sqrt(trial_sr_variance)
                if trial_sr_variance is not None
                else None
            ),
            "note": (
                "n_trials is the declared variant count (effective "
                "independent trials unknown; variants are correlated). "
                "Candidate OOS returns are a walk-forward-selected "
                "composite, not a single BLP trial; DSR is a screening "
                "statistic under iid assumptions."
            ),
        }
        limits = {
            "min_fold_sharpe": float(config["min_fold_sharpe"]),
            "max_parameter_sensitivity": float(config["max_parameter_sensitivity"]),
            "min_validation_dsr": float(config["min_validation_dsr"]),
            "max_pbo": float(config["max_pbo"]),
            "max_drawdown": float(config["max_drawdown"]),
            "max_cvar_95": float(config["max_cvar_95"]),
            "min_worst_bar": float(config["min_worst_bar"]),
            "min_stress_sharpe": float(config["min_stress_sharpe"]),
        }
        for candidate in candidates:
            if candidate.get("rejection_stage") == "coverage":
                continue
            summary = candidate["summary"]
            candidate["dsr"] = dict(
                stats_lib.deflated_sharpe_ratio(
                    _safe_float(summary.get("sharpe")) / math.sqrt(PERIODS_PER_YEAR),
                    n_observations=int(len(candidate["oos_returns"])),
                    n_trials=len(variants),
                    skew=_safe_float(summary.get("skewness")),
                    kurtosis=_safe_float(summary.get("kurtosis")),
                    sr_variance=trial_sr_variance,
                )
            )
            candidate["dsr"]["n_variants_in_variance"] = len(variant_sharpes)
            candidate["statistical"] = _statistical_audit(
                summary,
                candidate["bootstrap"],
                candidate["dsr"],
                candidate["pbo"],
                {"rejected_holm_bh": []},
                candidate["hypothesis_id"],
                limits,
            )

        # Multiple testing over the complete attempted family (T7):
        # coverage-rejected tombstones enter with p=1.0 and count in
        # n_tests. An unevaluable candidate fails only itself.
        mt = stats_lib.multiple_testing(
            {candidate["hypothesis_id"]: candidate["fold_sharpes"] for candidate in candidates},
            alpha=0.05,
            min_folds=config["min_folds"],
        )
        mt_not_evaluated = set(mt.get("not_evaluated", []))
        for candidate in candidates:
            candidate["multiple_testing"] = mt
            if candidate.get("rejection_stage") == "coverage":
                continue
            candidate_not_evaluated = candidate["hypothesis_id"] in mt_not_evaluated
            candidate["statistical"]["multiple_testing_evaluated"] = (
                not candidate_not_evaluated
            )
            candidate["statistical"]["multiple_testing_not_evaluated"] = (
                candidate_not_evaluated
            )
            candidate["statistical"]["multiple_testing_rejected"] = (
                candidate["hypothesis_id"] not in mt.get("rejected_holm_bh", [])
                or candidate_not_evaluated
            )
            candidate["statistical"]["multiple_testing_n_tests"] = mt.get("n_tests")
            candidate["statistical"]["pass"] = bool(
                candidate["statistical"]["pass"]
                and not candidate["statistical"]["multiple_testing_rejected"]
            )
            if candidate.get("rejection_stage") == "coverage":
                continue
            pbo_evaluable = bool(candidate["pbo"].get("evaluated", False))
            pbo_reason = candidate["pbo"].get("reason") or "PBO not evaluable"
            validation = bool(
                candidate["statistical"]["pass"]
                and pbo_evaluable
                and candidate["risk"]["passed"]
                and candidate["adversarial"]["survived"]
                and candidate["dsr"].get("evaluated", False)
            )
            if not validation:
                reasons: list[str] = []
                if not candidate["statistical"]["pass"]:
                    reasons.append(
                        "statistical significance/DSR/PBO"
                        if pbo_evaluable
                        else "statistical significance/DSR"
                    )
                if not pbo_evaluable:
                    reasons.append(f"PBO not evaluable: {pbo_reason}")
                reasons.extend(
                    label
                    for label, condition in (
                        ("multiple testing not evaluable", not candidate_not_evaluated),
                        ("risk limits", candidate["risk"]["passed"]),
                        ("adversarial challenge", candidate["adversarial"]["survived"]),
                        ("DSR evaluated", bool(candidate["dsr"].get("evaluated"))),
                    )
                    if not condition
                )
                sensitivity_reason = candidate["adversarial"].get(
                    "parameter_sensitivity_reason"
                )
                if sensitivity_reason and not candidate["adversarial"].get(
                    "parameter_sensitivity_evaluated", True
                ):
                    reasons.append(str(sensitivity_reason))
                candidate["lifecycle"] = "REJECTED"
                candidate["rejection_stage"] = "validation"
                candidate["rejection_reason"] = (
                    "Independent validation failed: " + "; ".join(reasons)
                )
            else:
                # APEX-002: the tournament never assigns PAPER_TRADING.
                # allow_paper_trading is recorded in config but is inert
                # as a lifecycle grant; paper status requires registry
                # promotion after independent validation.
                decision = _lifecycle_decision(
                    validation_passed=True,
                    source_type=source_type,
                    config=config,
                    # Canonical provenance decision (registry.py):
                    # synthetic or otherwise ineligible provenance
                    # caps the lifecycle; no local reinterpretation.
                    synthetic=not _provenance_decision(
                        panel.provenance
                    ).eligible,
                )
                candidate["lifecycle"] = decision["lifecycle"]
                candidate["source_type"] = decision["source_type"]
                candidate["paper_trading_eligible"] = False
                candidate["promotion_requirements"] = decision[
                    "promotion_requirements"
                ]
                candidate["lifecycle_cap_reason"] = decision[
                    "lifecycle_cap_reason"
                ]
                candidate["rejection_reason"] = None

        # T6 evidence tables: selected row per hypothesis x fold, and every
        # attempted variant x fold including invalid rows with their errors.
        # The legacy fold_results (one global winner per fold) is unchanged.
        candidate_fold_results: list[dict[str, Any]] = []
        variant_fold_results: list[dict[str, Any]] = []
        for hypothesis in hypotheses:
            for record in sorted(
                candidate_fold_records.get(hypothesis.id, []),
                key=lambda r: (int(r["fold_id"]), str(r["variant_id"])),
            ):
                fold_id = int(record["fold_id"])
                baseline_metrics = baseline_by_fold.get(fold_id, {})
                row = {
                    "hypothesis_id": hypothesis.id,
                    "candidate_id": hypothesis.candidate_id,
                    "variant_id": record["variant_id"],
                    "fold_id": fold_id,
                    "valid": True,
                    "error": None,
                    "selected": bool(record.get("selected")),
                    "global_selected": bool(record.get("global_selected")),
                    "train_sharpe": record.get("train_sharpe"),
                    "test_sharpe": record.get("test_sharpe"),
                    "test_total_return": record.get("test_total_return"),
                    "test_max_drawdown": record.get("test_max_drawdown"),
                    "test_trades": record.get("test_trades"),
                    "effective_train_start": record.get("effective_train_start"),
                    "effective_test_start": record.get("effective_test_start"),
                    "effective_test_end": record.get("effective_test_end"),
                    "baseline_test_sharpe": (
                        _safe_float(baseline_metrics.get("test_sharpe"))
                        if baseline_metrics.get("valid")
                        else None
                    ),
                }
                variant_fold_results.append(row)
                if record.get("selected"):
                    candidate_fold_results.append(row)
            for invalid in invalid_variant_folds.get(hypothesis.id, []):
                variant_fold_results.append(
                    {
                        "hypothesis_id": hypothesis.id,
                        "candidate_id": hypothesis.candidate_id,
                        "variant_id": invalid["variant_id"],
                        "fold_id": int(invalid["fold_id"]),
                        "valid": False,
                        "error": invalid["error"],
                        "selected": False,
                        "global_selected": False,
                        "train_sharpe": None,
                        "test_sharpe": None,
                        "test_total_return": None,
                        "test_max_drawdown": None,
                        "test_trades": None,
                        "effective_train_start": None,
                        "effective_test_start": None,
                        "effective_test_end": None,
                        "baseline_test_sharpe": None,
                    }
                )
        variant_fold_results.sort(
            key=lambda r: (r["hypothesis_id"], r["fold_id"], str(r["variant_id"]))
        )
        candidate_fold_results.sort(
            key=lambda r: (r["hypothesis_id"], r["fold_id"])
        )
        hypothesis_lifecycle = {
            "attempted": len(candidates),
            "complete_coverage": len(complete_ids),
            "coverage_rejected": len(candidates) - len(complete_ids),
            "by_lifecycle": {
                lifecycle: sum(
                    1 for c in candidates if c["lifecycle"] == lifecycle
                )
                for lifecycle in sorted({c["lifecycle"] for c in candidates})
            },
        }

        # Rank by a transparent, pre-declared composite: DSR first, then
        # net OOS Sharpe, then drawdown quality.  Rejection is not a rank.
        eligible = [candidate for candidate in candidates if candidate["lifecycle"] != "REJECTED"]
        eligible.sort(
            key=lambda candidate: (
                _safe_float(candidate["dsr"].get("dsr")),
                _safe_float(candidate["summary"].get("sharpe")),
                _safe_float(candidate["summary"].get("total_return")),
            ),
            reverse=True,
        )
        for rank, candidate in enumerate(eligible, start=1):
            candidate["rank"] = rank
        for candidate in candidates:
            candidate.setdefault("rank", None)

        # Persist one immutable registry run per candidate with its evidence.
        for candidate in candidates:
            metrics = _jsonable(
                {
                    "candidate_id": candidate["candidate_id"],
                    "hypothesis_id": candidate["hypothesis_id"],
                    "summary": candidate["summary"],
                    "bootstrap": candidate["bootstrap"],
                    "dsr": candidate["dsr"],
                    "pbo": candidate["pbo"],
                    "stress": candidate["stress"],
                    "risk": candidate["risk"],
                    "adversarial": candidate["adversarial"],
                    "statistical": candidate["statistical"],
                    "parameter_sensitivity": candidate["parameter_sensitivity"],
                    "lifecycle": candidate["lifecycle"],
                    "source_type": candidate.get("source_type"),
                    "paper_trading_eligible": False,
                    "promotion_requirements": candidate.get(
                        "promotion_requirements"
                    ),
                    "lifecycle_cap_reason": candidate.get(
                        "lifecycle_cap_reason"
                    ),
                    "rejection_reason": candidate["rejection_reason"],
                    "fold_sharpes": candidate["fold_sharpes"],
                    "selected_variants": candidate["selected_variants"],
                }
            )
            try:
                candidate["registry_run_id"] = registry.record_run(
                    experiment_id,
                    config={
                        "cycle_id": cycle_id,
                        "candidate_id": candidate["candidate_id"],
                        "hypothesis_id": candidate["hypothesis_id"],
                        "selection": "walk-forward per-fold train-Sharpe selection",
                        "folds": folds,
                        "cost_model": cost_model.__dict__,
                        "risk_config": risk_config.__dict__,
                        "data_path": config.get("data_path"),
                    },
                    metrics=metrics,
                    dataset=panel,
                    status=(
                        "REJECTED"
                        if candidate.get("rejection_stage") == "coverage"
                        else "COMPLETED"
                    ),
                    recorded_by="apex-tournament",
                    notes=candidate["rejection_reason"] or candidate["lifecycle"],
                    seed=config["seed"],
                )
            except (RegistryError, ValueError) as exc:
                candidate["registry_error"] = f"{type(exc).__name__}: {exc}"

        ranking = [
            {
                "rank": candidate["rank"],
                "candidate_id": candidate["candidate_id"],
                "hypothesis_id": candidate["hypothesis_id"],
                "title": candidate["title"],
                "lifecycle": candidate["lifecycle"],
                "dsr": candidate["dsr"].get("dsr"),
                "sharpe": _safe_float(candidate["summary"].get("sharpe")),
                "total_return": _safe_float(candidate["summary"].get("total_return")),
                "max_drawdown": _safe_float(candidate["summary"].get("max_drawdown")),
                "pbo": candidate["pbo"].get("pbo"),
                "stress_sharpe": _safe_float(candidate["stress"].get("sharpe")),
            }
            for candidate in sorted(
                eligible, key=lambda item: int(item.get("rank") or 0)
            )
        ]

        manifest.update(
            {
                "data": {
                    "source_type": panel.provenance.get("source_type"),
                    "source": panel.provenance.get("source"),
                    "fingerprint": panel.provenance.get("fingerprint"),
                    "quality": quality.as_dict(),
                    "data_audit": data_audit,
                },
                "folds": folds,
                "fold_results": fold_results,
                "candidate_fold_results": candidate_fold_results,
                "variant_fold_results": variant_fold_results,
                "hypothesis_lifecycle": hypothesis_lifecycle,
                "cycle_pbo": cycle_pbo,
                "dsr_trials": dsr_trial_info,
                "coverage_rejections": coverage_rejections,
                "baseline_fold_records": baseline_fold_records,
                "candidates": candidates,
                "ranking": ranking,
                "multiple_testing": mt,
                "agent_activity": [
                    {
                        "role": "Researcher",
                        "output": f"{len(hypotheses)} hypotheses generated",
                        "approval": False,
                    },
                    {
                        "role": "QuantEngineer",
                        "output": f"{len(variants)} variants implemented",
                        "approval": False,
                    },
                    {
                        "role": "DataAuditor",
                        "output": "panel, fold purging, and ordering checks",
                        "passed": data_audit["passed"],
                        "approval": False,
                    },
                    {
                        "role": "StatisticalAuditor",
                        "output": "DSR, PBO, block bootstrap, multiple testing",
                        "approval": False,
                    },
                    {
                        "role": "AdversarialReviewer",
                        "output": "2x cost stress, per-fold minimum, parameter dispersion",
                        "approval": False,
                    },
                    {
                        "role": "RiskOfficer",
                        "output": "drawdown, CVaR, stress, regime split",
                        "approval": False,
                    },
                ],
                "limitations": [
                    "No live trading path; promotion requires explicit owner approval.",
                    "Synthetic data is not evidence of tradable economic edges.",
                    "The cycle is a research demonstration, not a capital allocation.",
                ],
                "next_objective": "The highest-leverage next step is a purged walk-forward study on a frozen, versioned public dataset with a pre-registered out-of-sample window and a second independent cost/liquidity model.",
            }
        )
        # Evidence first, COMPLETED last. The final manifest write is the
        # single commit point: a crash before it leaves an honest RUNNING
        # manifest (plus possibly complete evidence), never a COMPLETED
        # manifest claiming evidence that does not exist.
        _atomic_write_json(
            output_root / "candidates.json",
            {
                "cycle_id": cycle_id,
                "candidates": candidates,
                "ranking": ranking,
                "multiple_testing": mt,
            },
        )
        evidence_dir = output_root / "evidence"
        _atomic_write_jsonl(evidence_dir / "fold_results.jsonl", fold_results)
        _atomic_write_jsonl(
            evidence_dir / "candidate_fold_results.jsonl", candidate_fold_results
        )
        _atomic_write_jsonl(
            evidence_dir / "variant_fold_results.jsonl", variant_fold_results
        )
        _atomic_write_json(evidence_dir / "coverage_rejections.json", coverage_rejections)
        _atomic_write_jsonl(evidence_dir / "candidate_metrics.jsonl", candidates)

        # COMPLETED must imply the evidence persisted, registry included.
        # A candidate whose registry run could not be recorded fails the
        # cycle (evidence above is already durable; the handler writes the
        # FAILED manifest naming the candidates).
        registry_failures = [
            f"{candidate['candidate_id']}: {candidate['registry_error']}"
            for candidate in candidates
            if candidate.get("registry_error")
        ]
        if registry_failures:
            raise BacktestError(
                "registry persistence failed for "
                + "; ".join(registry_failures)
            )

        _atomic_write_jsonl(
            evidence_dir / "events.jsonl",
            [
                {"event": "agent_activity", **event}
                for event in manifest["agent_activity"]
            ],
        )
        manifest["status"] = "COMPLETED"
        manifest["completed_at"] = _utc_now()
        _atomic_write_json(manifest_path, manifest)
        # Only now may the event log claim completion. The manifest write
        # above is the commit point; this annotation is best-effort and
        # must never un-commit a genuine completion. Failure leaves
        # COMPLETED + parseable events without the final annotation:
        # honest, with the manifest authoritative.
        try:
            _atomic_write_jsonl(
                evidence_dir / "events.jsonl",
                [
                    {"event": "agent_activity", **event}
                    for event in manifest["agent_activity"]
                ]
                + [{"event": "cycle_completed", "cycle_id": cycle_id}],
            )
        except OSError:
            pass

        return {
            "cycle_id": cycle_id,
            "status": "COMPLETED",
            "experiment_id": experiment_id,
            "experiment_name": config["experiment_name"],
            "panel_fingerprint": panel.provenance.get("fingerprint"),
            "data_audit_passed": data_audit["passed"],
            "pbo_eligible": bool(pbo_status["eligible"]),
            "pbo_status": pbo_status,
            "validation": manifest["validation"],
            "candidates": [
                {
                    "candidate_id": candidate["candidate_id"],
                    "hypothesis_id": candidate["hypothesis_id"],
                    "title": candidate["title"],
                    "lifecycle": candidate["lifecycle"],
                    "rank": candidate.get("rank"),
                    "dsr": candidate["dsr"].get("dsr"),
                    "sharpe": (
                        _safe_float(candidate["summary"].get("sharpe"))
                        if candidate["summary"]
                        else None
                    ),
                    "total_return": (
                        _safe_float(candidate["summary"].get("total_return"))
                        if candidate["summary"]
                        else None
                    ),
                    "max_drawdown": (
                        _safe_float(candidate["summary"].get("max_drawdown"))
                        if candidate["summary"]
                        else None
                    ),
                    "pbo": candidate["pbo"].get("pbo"),
                    "stress_sharpe": candidate["stress"].get("sharpe"),
                    "rejection_reason": candidate["rejection_reason"],
                    "registry_run_id": candidate.get("registry_run_id"),
                }
                for candidate in sorted(
                    candidates, key=lambda item: (item.get("rank") is None, item.get("rank") or 0)
                )
            ],
            "ranking": ranking,
            "output_dir": str(output_root),
            "manifest_path": str(manifest_path),
        }
    except Exception as exc:
        manifest["status"] = "FAILED"
        manifest["failure_reason"] = f"{type(exc).__name__}: {exc}"
        manifest["completed_at"] = _utc_now()
        try:
            _atomic_write_json(manifest_path, manifest)
        except OSError:
            pass
        try:
            events_path = output_root / "evidence" / "events.jsonl"
            if events_path.is_file():
                rows = []
                try:
                    if events_path.stat().st_size > _MAX_STORED_JSON_BYTES:
                        lines = []
                    else:
                        lines = events_path.read_text(
                            encoding="utf-8"
                        ).splitlines()
                except (OSError, UnicodeDecodeError):
                    lines = []
                for line in lines:
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                    except (json.JSONDecodeError, RecursionError):
                        continue
                    if isinstance(row, dict) and row.get("event") != "cycle_completed":
                        rows.append(row)
                rows.append(
                    {
                        "event": "cycle_failed",
                        "cycle_id": cycle_id,
                        "failure_reason": manifest["failure_reason"],
                    }
                )
                _atomic_write_jsonl(events_path, rows)
        except OSError:
            pass
        raise
    finally:
        if registry is not None:
            registry.close()