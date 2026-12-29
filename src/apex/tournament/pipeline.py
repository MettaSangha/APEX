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
import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from ..backtest.costs import CostModel
from ..backtest.engine import BacktestError, RiskConfig
from ..backtest.panel import DataQuality, Panel
from ..registry import ExperimentNotFound, ExperimentRegistry, RegistryError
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
        "degradation_baseline": None,
    }
    merged = {**base, **dict(config or {})}
    merged["symbols"] = list(merged.get("symbols") or base["symbols"])
    merged["folds"] = int(merged["folds"])
    merged["min_test_bars"] = int(merged["min_test_bars"])
    merged["embargo"] = int(merged["embargo"])
    merged["bootstrap_n"] = int(merged["bootstrap_n"])
    merged["bootstrap_block"] = int(merged["bootstrap_block"])
    merged["seed"] = int(merged["seed"])
    merged["cycle"] = int(merged["cycle"])
    return merged


def _resolve_n_trials(config: Mapping[str, Any], variants: Sequence[Any]) -> int:
    """Return the DSR trial count, never below this run's variant count.

    A config-supplied n_trials may account for prior or program trials, but it
    must never reduce the count for variants actually evaluated here.
    """
    configured = int(config.get("n_trials") or len(variants))
    return max(len(variants), configured)


_COST_FIELDS = frozenset(
    {"fee_bps", "spread_bps", "slippage_bps", "impact_coef_bps", "max_participation"}
)
_RISK_FIELDS = frozenset({"max_weight", "max_leverage", "allow_short", "drawdown_stop"})


def _validate_cost_config(value: Any) -> dict[str, Any]:
    """Return a CostModel kwargs dict, rejecting unknown/typo'd keys."""
    if not value:
        return {}
    unknown = set(value) - _COST_FIELDS
    if unknown:
        raise BacktestError(f"unknown cost_model keys: {sorted(unknown)}")
    return dict(value)


def _validate_risk_config(value: Any) -> dict[str, Any]:
    """Return a RiskConfig kwargs dict, rejecting unknown/typo'd keys."""
    if not value:
        return {}
    unknown = set(value) - _RISK_FIELDS
    if unknown:
        raise BacktestError(f"unknown risk_config keys: {sorted(unknown)}")
    return dict(value)


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item) for item in value]
    if isinstance(value, np.ndarray):
        return _jsonable(value.tolist())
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


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(_jsonable(payload), indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def _atomic_write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    """Atomically write newline-delimited JSON, leaving no partial row file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(_jsonable(row), sort_keys=True) + "\n")
    temporary.replace(path)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _evidence_files(output_root: Path) -> list[Path]:
    """Return the files whose bytes make a cycle complete, in stable order."""
    files: list[Path] = []
    candidates = output_root / "candidates.json"
    if candidates.is_file():
        files.append(candidates)
    evidence_dir = output_root / "evidence"
    if evidence_dir.is_dir():
        files.extend(
            sorted(
                path
                for path in evidence_dir.iterdir()
                if path.is_file()
                and path.suffix in {".json", ".jsonl"}
                and not path.name.endswith(".tmp")
            )
        )
    return sorted(files, key=lambda path: path.relative_to(output_root).as_posix())


def _compute_evidence_digest(
    output_root: Path,
) -> tuple[str, dict[str, str]]:
    """Hash the relative path and content of every evidence file."""
    files = _evidence_files(output_root)
    if not files:
        raise RuntimeError("no evidence files to hash")
    digest = hashlib.sha256()
    files_digest: dict[str, str] = {}
    for path in files:
        relative = path.relative_to(output_root).as_posix()
        file_digest = _sha256_file(path)
        files_digest[relative] = file_digest
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(file_digest.encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest(), files_digest


def _manifest_payload_digest(manifest: Mapping[str, Any]) -> str:
    """Digest the manifest's authoritative payload, excluding integrity fields.

    The evidence digest covers candidates/evidence files; this digest covers
    the manifest's embedded candidates/ranking/fold_results/coverage/MT data and
    the duplicate completion metadata so accidental edits are detected. It is
    tamper-evident for accidental/crash consistency, not a signature: a local
    writer that can recompute both digests can make a tampered manifest
    self-consistent. Integrity fields and diagnostic timestamps are excluded and
    are themselves covered by the evidence/completion checks or the FAILED status.
    """
    excluded = {
        "manifest_payload_digest",
        "evidence_digest",
        "evidence_files",
        "completed_at",
        "failure_at",
        "failure_reason",
        "evidence_status",
    }
    payload = {key: value for key, value in manifest.items() if key not in excluded}
    canonical = json.dumps(_jsonable(payload), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def manifest_completion_status(output_root: str | Path) -> dict[str, Any]:
    """Report manifest completion and evidence integrity.

    ``complete`` is strict: it is true only for status ``COMPLETED`` with a
    valid payload and evidence digest. ``COMPLETED_WITH_REGISTRY_WARNING`` has
    ``evidence_intact`` true when its payload/evidence verify but ``complete``
    false, so consumers that gate on ``complete`` cannot mistake a registry
    warning for a clean completion.

    This is a read-only check; it does not modify or delete outputs.
    """
    root = Path(output_root)
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        return {
            "complete": False,
            "evidence_intact": False,
            "status": "MISSING",
            "reason": "manifest.json missing",
        }
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {
            "complete": False,
            "evidence_intact": False,
            "status": "INVALID_MANIFEST",
            "reason": f"{type(exc).__name__}: {exc}",
        }
    if not isinstance(manifest, dict):
        return {
            "complete": False,
            "evidence_intact": False,
            "status": "INVALID_MANIFEST",
            "reason": "manifest.json is not a JSON object",
        }
    status = manifest.get("status")
    if status not in {"COMPLETED", "COMPLETED_WITH_REGISTRY_WARNING"}:
        return {
            "complete": False,
            "evidence_intact": False,
            "status": str(status),
            "reason": "manifest is not completed",
        }
    expected_payload = manifest.get("manifest_payload_digest")
    if not expected_payload:
        return {
            "complete": False,
            "evidence_intact": False,
            "status": status,
            "reason": "manifest lacks payload digest",
        }
    if _manifest_payload_digest(manifest) != expected_payload:
        return {
            "complete": False,
            "evidence_intact": False,
            "status": status,
            "reason": "manifest payload digest mismatch",
            "expected_manifest_payload_digest": expected_payload,
            "actual_manifest_payload_digest": _manifest_payload_digest(manifest),
        }
    expected_digest = manifest.get("evidence_digest")
    expected_files = manifest.get("evidence_files")
    if not expected_digest or not isinstance(expected_files, dict) or not expected_files:
        return {
            "complete": False,
            "evidence_intact": False,
            "status": status,
            "reason": "manifest lacks evidence digest/files",
        }
    try:
        digest, files = _compute_evidence_digest(root)
    except (OSError, RuntimeError) as exc:
        return {
            "complete": False,
            "evidence_intact": False,
            "status": status,
            "reason": f"evidence unreadable: {exc}",
        }
    if digest != expected_digest or files != expected_files:
        return {
            "complete": False,
            "evidence_intact": False,
            "status": status,
            "reason": "evidence digest/file set mismatch",
            "expected_evidence_digest": expected_digest,
            "actual_evidence_digest": digest,
        }
    warning_ids = manifest.get("registry_warning_ids") or []
    missing_ids = manifest.get("registry_missing_run_ids") or []
    return {
        "complete": status == "COMPLETED",
        "evidence_intact": True,
        "status": status,
        "manifest_payload_digest": expected_payload,
        "evidence_digest": digest,
        "evidence_files": files,
        "registry_warning_ids": warning_ids,
        "registry_missing_run_ids": missing_ids,
        "registry_warning_count": manifest.get(
            "registry_warning_count", len(warning_ids)
        ),
    }


def _missing_registry_runs(
    registry: ExperimentRegistry, candidates: Iterable[Mapping[str, Any]]
) -> list[str]:
    """Return candidate IDs whose registry run is absent/invalid.

    A REJECTED candidate with a registry_error and no run id is exempt: its
    write failed, so there is no run to read. Any candidate with a run id must
    be readable, including a REJECTED candidate whose run exists but cannot be
    read; accepted/conditionally-accepted candidates without a run id are
    missing. The caller decides whether a missing run is a hard failure.
    """
    missing: list[str] = []
    for candidate in candidates:
        candidate_id = str(candidate.get("candidate_id"))
        run_id = candidate.get("registry_run_id")
        if not run_id:
            if candidate.get("registry_error") and candidate.get("lifecycle") == "REJECTED":
                continue
            missing.append(candidate_id)
            continue
        try:
            registry.get_run(str(run_id))
        except Exception:
            missing.append(candidate_id)
    return missing


def _cycle_id(config: Mapping[str, Any]) -> str:
    if config.get("cycle_id"):
        return str(config["cycle_id"])
    stable = {
        "cycle": config["cycle"],
        "bars": config["bars"],
        "symbols": config["symbols"],
        "timeframe": config["timeframe"],
        "seed": config["seed"],
        "folds": config["folds"],
        "min_test_bars": config["min_test_bars"],
        "embargo": config["embargo"],
        "bootstrap_n": config["bootstrap_n"],
        "bootstrap_block": config["bootstrap_block"],
        "min_fold_sharpe": config["min_fold_sharpe"],
        "max_parameter_sensitivity": config["max_parameter_sensitivity"],
        "min_folds": config.get("min_folds"),
        "cost_stress_multiplier": config.get("cost_stress_multiplier"),
        "min_validation_dsr": config.get("min_validation_dsr"),
        "max_pbo": config.get("max_pbo"),
        "max_drawdown": config.get("max_drawdown"),
        "max_cvar_95": config.get("max_cvar_95"),
        "min_worst_bar": config.get("min_worst_bar"),
        "min_stress_sharpe": config.get("min_stress_sharpe"),
        "fold_bounds": config.get("fold_bounds"),
        "data_path": config.get("data_path"),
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


def _data_limitation(config: dict[str, Any]) -> str:
    """Provenance-aware data limitation.

    The frozen pre-registration records whether the panel is synthetic.  A
    hard-coded "Synthetic" claim would misstate real-market evidence (and the
    reverse), so the text is derived from the effective configuration instead.
    """
    if config.get("synthetic") is True:
        return (
            "Synthetic 1-hour panel; pipeline evidence, not market evidence. "
            "No intraday order book or depth."
        )
    return (
        "Local 1-hour market panel; no intraday order book or depth. "
        "Provenance and the synthetic flag are recorded in the pre-registration "
        "and cycle manifest."
    )


def _pbo_status(folds: int, min_folds: int) -> dict[str, Any]:
    """Return the explicit PBO eligibility status for a fold count.

    PBO requires at least four folds. A cycle may also require a configured
    ``min_folds`` that exceeds the actual fold geometry. Either condition
    makes PBO not evaluable; the reason names every failed condition so a
    low-fold cycle is not reported as a failed statistical test.
    """
    folds = int(folds)
    min_folds = int(min_folds)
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


def _parameter_sensitivity(
    records: Sequence[Mapping[str, Any]],
    selected_records: Sequence[Mapping[str, Any]],
    all_fold_ids: set[int],
    hypothesis_variants: list[Any],
) -> tuple[str | None, dict[str, Any] | None]:
    """Compute selected-walk-forward sensitivity and parameter-grid reporting.

    Coverage is the union of selected per-fold records: exactly one selected
    record per fold. A variant selected on one fold may be missing other
    folds where another variant was selected; only the selected per-fold
    evidence must cover every fold. The gate statistic is the dispersion of
    the selected per-fold out-of-sample Sharpes, not the full parameter grid,
    whose dispersion includes deliberately poor alternatives.
    """
    variant_folds: dict[str, list[float]] = {
        str(variant.id): [] for variant in hypothesis_variants
    }
    variant_fold_ids: dict[str, set[int]] = {
        str(variant.id): set() for variant in hypothesis_variants
    }
    for record in records:
        fold_id = int(record.get("fold_id", -1))
        if fold_id not in all_fold_ids:
            continue
        variant_id = str(record.get("variant_id"))
        if variant_id not in variant_folds:
            continue
        value = record.get("test_sharpe")
        if value is None:
            return f"variant {variant_id} fold {fold_id} has no test Sharpe", None
        value = float(value)
        if not math.isfinite(value):
            return f"variant {variant_id} fold {fold_id} has non-finite test Sharpe", None
        variant_folds[variant_id].append(value)
        variant_fold_ids[variant_id].add(fold_id)

    selected_variant_ids = {str(record["variant_id"]) for record in selected_records}
    selected_fold_ids = {int(record["fold_id"]) for record in selected_records}
    if len(selected_records) != len(all_fold_ids) or selected_fold_ids != all_fold_ids:
        return "selected parameter evidence does not cover every fold", None

    selected_incomplete = {
        variant_id: sorted(all_fold_ids - fold_ids)
        for variant_id, fold_ids in variant_fold_ids.items()
        if variant_id in selected_variant_ids and fold_ids != all_fold_ids
    }

    selected_values = [float(record["test_sharpe"]) for record in selected_records]
    if not all(math.isfinite(value) for value in selected_values):
        return "selected parameter evidence contains non-finite Sharpes", None

    complete_variant_ids = [
        variant_id
        for variant_id, fold_ids in variant_fold_ids.items()
        if fold_ids == all_fold_ids
    ]
    grid_values = [
        value
        for variant_id in complete_variant_ids
        for value in variant_folds[variant_id]
    ]
    grid_available = bool(grid_values)
    if grid_available:
        grid_mean = float(np.mean(grid_values))
        grid_std = float(np.std(grid_values, ddof=1)) if len(grid_values) > 1 else 0.0
        grid_min = float(np.min(grid_values))
        grid_max = float(np.max(grid_values))
    else:
        grid_mean = grid_std = grid_min = grid_max = 0.0

    incomplete_non_selected = {
        variant_id: sorted(all_fold_ids - fold_ids)
        for variant_id, fold_ids in variant_fold_ids.items()
        if variant_id not in selected_variant_ids and fold_ids != all_fold_ids
    }
    sensitivity = {
        "variant_count": len(hypothesis_variants),
        "selected_variant_count": len(selected_variant_ids),
        "selected_variant_ids": sorted(selected_variant_ids),
        "selected_folds": len(selected_records),
        "grid_variant_count": len(complete_variant_ids),
        "grid_available": grid_available,
        "selection_frequency": {
            variant_id: sum(
                1
                for selected in selected_records
                if str(selected["variant_id"]) == variant_id
            )
            for variant_id in variant_folds
        },
        "test_sharpe_mean": grid_mean,
        "test_sharpe_std": grid_std,
        "test_sharpe_min": grid_min,
        "test_sharpe_max": grid_max,
        "selected_test_sharpe_mean": float(np.mean(selected_values)),
        "selected_test_sharpe_std": float(np.std(selected_values, ddof=1))
        if len(selected_values) > 1
        else 0.0,
        "selected_test_sharpe_min": float(np.min(selected_values)),
        "selected_test_sharpe_max": float(np.max(selected_values)),
        "selected_incomplete_variants": selected_incomplete,
        "non_selected_incomplete_variants": incomplete_non_selected,
    }
    return None, sensitivity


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
        error = (
            result.get("error")
            if isinstance(result, dict) and result.get("error")
            else "variant did not produce valid fold metrics"
        )
        return {"valid": False, "error": error}
    return result


def _validation_rejection_reasons(
    *,
    pre_mt_pass: bool,
    pbo_evaluable: bool,
    pbo_reason: str,
    mt_rejected: bool,
    mt_not_evaluated: bool,
    risk_passed: bool,
    adversarial_survived: bool,
    dsr_evaluated: bool,
) -> list[str]:
    reasons: list[str] = []
    if not pre_mt_pass:
        reasons.append(
            "statistical significance/DSR/PBO" if pbo_evaluable else "statistical significance/DSR"
        )
    if not pbo_evaluable:
        reasons.append(f"PBO not evaluable: {pbo_reason}")
    if mt_rejected:
        reasons.append(
            "multiple testing not evaluable" if mt_not_evaluated else "multiple testing: not significant after Holm/BH"
        )
    if not risk_passed:
        reasons.append("risk limits")
    if not adversarial_survived:
        reasons.append("adversarial challenge")
    if not dsr_evaluated:
        reasons.append("DSR evaluated")
    return reasons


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


def _data_audit(
    panel: Panel,
    folds: list[dict[str, Any]],
    quality: DataQuality,
    expected_fold_ids: Iterable[int] | None = None,
) -> dict[str, Any]:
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
    fold_ids_set = set(fold_ids)
    expected_ids_set = (
        None if expected_fold_ids is None else {int(value) for value in expected_fold_ids}
    )
    missing_expected_folds = (
        sorted(expected_ids_set - fold_ids_set)
        if expected_ids_set is not None
        else []
    )
    unexpected_folds = (
        sorted(fold_ids_set - expected_ids_set)
        if expected_ids_set is not None
        else []
    )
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
        "missing_expected_folds": bool(missing_expected_folds),
        "unexpected_folds": bool(unexpected_folds),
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
    if checks["missing_expected_folds"]:
        failures.append("missing_expected_folds")
    if checks["unexpected_folds"]:
        failures.append("unexpected_folds")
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


def _fold_evidence(selected_records: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Serialize a hypothesis's selected per-fold evidence for lineage/T6."""
    evidence: list[dict[str, Any]] = []
    for record in sorted(selected_records, key=lambda item: int(item["fold_id"])):
        evidence.append(
            {
                "fold_id": int(record["fold_id"]),
                "variant_id": str(record["variant_id"]),
                "effective_test_start": int(record["effective_test_start"]),
                "effective_test_end": int(record["effective_test_end"]),
                "effective_train_start": int(
                    record.get("effective_train_start", record["effective_test_start"])
                ),
                "test_sharpe": _safe_float(record.get("test_sharpe")),
                "test_total_return": _safe_float(record.get("test_total_return")),
                "test_max_drawdown": _safe_float(record.get("test_max_drawdown")),
                "test_trades": int(record.get("test_trades", 0)),
                "selected": True,
                "test_returns": [float(value) for value in record.get("test_returns", [])],
            }
        )
    return evidence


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
    # Gate on the selected walk-forward fold dispersion. The full grid
    # dispersion includes deliberately poor alternatives and is reported
    # separately; it must not veto a stable selected strategy.
    sensitivity = parameter_sensitivity.get(
        "selected_test_sharpe_std",
        parameter_sensitivity.get("test_sharpe_std", math.inf),
    )
    min_fold_limit = float(limits["min_fold_sharpe"])
    max_sensitivity = float(limits["max_parameter_sensitivity"])
    survived = bool(
        stress_sharpe > 0
        and min_fold > min_fold_limit
        and math.isfinite(float(sensitivity))
        and float(sensitivity) < max_sensitivity
    )
    return {
        "challenge": "2x cost stress, per-fold minimum, parameter dispersion",
        "min_fold_sharpe": min_fold,
        "stress_sharpe": stress_sharpe,
        "parameter_sensitivity": float(sensitivity) if math.isfinite(float(sensitivity)) else None,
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
        "deflated_sharpe": _safe_float(dsr.get("dsr")),
        "pbo": _safe_float(pbo.get("pbo")),
        "pbo_eligible": bool(pbo.get("pbo_eligible", pbo.get("evaluated", False))),
        "pbo_evaluated": bool(pbo.get("evaluated", False)),
        "pbo_reason": pbo.get("reason"),
        "multiple_testing_rejected": candidate_id in multiple_testing.get("rejected_holm_bh", []),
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


class ResumeIntegrityError(RuntimeError):
    """Raised when a resume request cannot be verified against existing evidence."""


class ResumeIdentityError(ResumeIntegrityError):
    """Raised when a resume request's cycle identity does not match the manifest."""


RESEARCH_ENGINE_VERSION = "1"


def _research_id(
    config: Mapping[str, Any],
    cycle_id: str,
    experiment_name: str,
    registry_path: str,
    cost_model: Any,
    risk_config: Any,
    data_path: str | None,
) -> str:
    """Canonical identity for a research configuration and its result-affecting inputs."""
    payload = {
        "engine_version": RESEARCH_ENGINE_VERSION,
        "cycle_id": cycle_id,
        "experiment_name": experiment_name,
        "registry_path": str(Path(registry_path).resolve()),
        "cycle": {
            "cycle": config.get("cycle"),
            "bars": config.get("bars"),
            "symbols": config.get("symbols"),
            "timeframe": config.get("timeframe"),
            "seed": config.get("seed"),
            "folds": config.get("folds"),
            "min_test_bars": config.get("min_test_bars"),
            "embargo": config.get("embargo"),
            "bootstrap_n": config.get("bootstrap_n"),
            "bootstrap_block": config.get("bootstrap_block"),
            "min_fold_sharpe": config.get("min_fold_sharpe"),
            "max_parameter_sensitivity": config.get("max_parameter_sensitivity"),
            "min_folds": config.get("min_folds"),
            "cost_stress_multiplier": config.get("cost_stress_multiplier"),
            "min_validation_dsr": config.get("min_validation_dsr"),
            "max_pbo": config.get("max_pbo"),
            "max_drawdown": config.get("max_drawdown"),
            "max_cvar_95": config.get("max_cvar_95"),
            "min_worst_bar": config.get("min_worst_bar"),
            "min_stress_sharpe": config.get("min_stress_sharpe"),
            "fold_bounds": config.get("fold_bounds"),
            "data_path": str(Path(data_path).resolve()) if data_path else None,
        },
        "cost_model": dict(cost_model.__dict__),
        "risk_config": dict(risk_config.__dict__),
    }
    canonical = json.dumps(_jsonable(payload), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def run_cycle(config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Run a full APEX research cycle and return a compact, serializable result.

    The returned mapping includes the full evidence bundle path and the final
    lifecycle decision.  No live-trading path is exposed by this module.
    """
    config = _default_config(config)
    cycle_id = _cycle_id(config)
    output_root = Path(str(config["output_dir"])) / cycle_id
    manifest_path = output_root / "manifest.json"
    cost_model = CostModel(**_validate_cost_config(config.get("cost_model")))
    risk_config = RiskConfig(**_validate_risk_config(config.get("risk_config")))
    # Record the effective configuration so the manifest/research identity bind
    # the frozen cost and risk contract, not just the inputs that produced it.
    config = {
        **config,
        "cost_model": {name: float(getattr(cost_model, name)) for name in _COST_FIELDS},
        "risk_config": {name: getattr(risk_config, name) for name in _RISK_FIELDS},
    }
    if manifest_path.exists() and config.get("resume") and not config.get("force"):
        try:
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = None
        if isinstance(existing, dict):
            stored_status = str(existing.get("status") or "").upper()
            if stored_status in {"COMPLETED", "COMPLETED_WITH_REGISTRY_WARNING"}:
                current_research_id = _research_id(
                    config,
                    cycle_id,
                    config["experiment_name"],
                    config["registry_path"],
                    cost_model,
                    risk_config,
                    config.get("data_path"),
                )
                if existing.get("research_id") != current_research_id:
                    raise ResumeIdentityError(
                        "refusing to resume: cycle identity mismatch "
                        f"(manifest={existing.get('research_id')}, "
                        f"current={current_research_id})"
                    )
                verification = manifest_completion_status(output_root)
                acceptable = (
                    verification.get("evidence_intact") is True
                    and (
                        verification.get("complete") is True
                        or stored_status == "COMPLETED_WITH_REGISTRY_WARNING"
                    )
                )
                if not acceptable:
                    raise ResumeIntegrityError(
                        "refusing to resume unverified manifest: "
                        f"{verification.get('reason', 'unknown reason')}"
                    )
                return {
                    **existing,
                    "resumed": True,
                    "verified": True,
                    "manifest_completion": verification,
                }

    manifest: dict[str, Any] = {
        "cycle_id": cycle_id,
        "status": "RUNNING",
        "started_at": _utc_now(),
        "config": _jsonable(config),
        "cycle": config["cycle"],
        "completed_at": None,
    }
    output_root.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(manifest_path, manifest)

    registry = ExperimentRegistry(config["registry_path"])
    evidence_complete = False
    try:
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
        quality = panel.quality()
        folds = make_folds(
            len(panel),
            folds=config["folds"],
            min_test_bars=config["min_test_bars"],
            embargo=config["embargo"],
            fold_bounds=config.get("fold_bounds"),
        )
        data_audit = _data_audit(
            panel,
            folds,
            quality,
            expected_fold_ids=set(range(1, int(config["folds"]) + 1)),
        )
        manifest["folds"] = folds
        manifest["data_audit"] = data_audit
        pbo_status = _pbo_status(len(folds), int(config["min_folds"]))
        manifest["pbo_status"] = pbo_status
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

        fold_results: list[dict[str, Any]] = []
        candidate_fold_records: dict[str, list[dict[str, Any]]] = {
            hypothesis.id: [] for hypothesis in hypotheses
        }
        candidate_attempted_records: dict[str, list[dict[str, Any]]] = {
            hypothesis.id: [] for hypothesis in hypotheses
        }
        baseline_fold_records: list[dict[str, Any]] = []
        hypothesis_by_variant = {
            variant.id: variant.hypothesis_id for variant in variants
        }
        chosen_by_hypothesis: dict[str, str] = {}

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
                candidate_attempted_records[variant.hypothesis_id].append(
                    {
                        "fold_id": fold["fold_id"],
                        "variant_id": variant.id,
                        "valid": bool(metrics.get("valid")),
                        "error": None if metrics.get("valid") else metrics.get("error"),
                        "test_sharpe": _safe_float(metrics.get("test_sharpe")),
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
                candidate_fold_records[hypothesis_id].append(
                    {
                        "fold_id": fold["fold_id"],
                        "variant_id": variant_id,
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
        all_fold_ids = {int(fold["fold_id"]) for fold in folds}
        folds_by_id = {int(fold["fold_id"]): fold for fold in folds}
        for hypothesis in hypotheses:
            records = candidate_fold_records.get(hypothesis.id, [])
            selected_records = [record for record in records if record.get("selected")]
            if not selected_records:
                coverage_rejections[hypothesis.id] = "no valid fold selection"
                continue
            selected_records = sorted(selected_records, key=lambda record: int(record["fold_id"]))
            selected_fold_ids = {int(record["fold_id"]) for record in selected_records}
            missing_folds = sorted(all_fold_ids - selected_fold_ids)
            if missing_folds or len(selected_records) != len(all_fold_ids):
                coverage_rejections[hypothesis.id] = (
                    "incomplete fold coverage: missing folds "
                    + ", ".join(str(fold_id) for fold_id in missing_folds)
                    + f"; selected {len(selected_records)}/{len(all_fold_ids)}"
                )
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
                continue
            if not oos_returns:
                coverage_rejections[hypothesis.id] = "no out-of-sample returns"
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
            dsr = stats_lib.deflated_sharpe_ratio(
                _safe_float(summary.get("sharpe")) / math.sqrt(PERIODS_PER_YEAR),
                n_observations=int(len(oos_returns)),
                n_trials=_resolve_n_trials(config, variants),
                skew=_safe_float(summary.get("skewness")),
                kurtosis=_safe_float(summary.get("kurtosis")),
            )
            pbo: dict[str, Any] = dict(
                stats_lib.probability_of_backtest_overfitting(
                    fold_sharpes_for_pbo, n_groups=4
                )
            )
            pbo.update(
                {
                    "folds": len(folds),
                    "min_folds": int(config["min_folds"]),
                    "pbo_min_folds": 4,
                    "pbo_eligible": bool(pbo_status["eligible"]),
                }
            )
            if not pbo_status["eligible"]:
                pbo["evaluated"] = False
                pbo["reason"] = pbo_status["reason"] or "PBO not evaluable"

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

# Parameter sensitivity: the selected walk-forward fold evidence
            # is the validation sample. The full parameter grid is reported,
            # but a non-selected variant missing a fold must not veto a
            # complete selected coverage, and grid dispersion includes poor
            # alternatives that are not the selected strategy.
            hypothesis_variants = [variant for variant in variants if variant.hypothesis_id == hypothesis.id]
            if not hypothesis_variants:
                coverage_rejections[hypothesis.id] = "no parameter variants for hypothesis"
                continue
            coverage_error, sensitivity = _parameter_sensitivity(
                records,
                selected_records,
                all_fold_ids,
                hypothesis_variants,
            )
            if coverage_error is not None:
                coverage_rejections[hypothesis.id] = coverage_error
                continue
            sensitivity["incomplete_variant_coverage"] = {
                **sensitivity["selected_incomplete_variants"],
                **sensitivity["non_selected_incomplete_variants"],
            }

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
            statistical = _statistical_audit(
                summary,
                bootstrap,
                dsr,
                pbo,
                {"rejected_holm_bh": []},
                hypothesis.id,
                limits,
            )
            # Multiple testing is cross-candidate and needs all summaries, so
            # it is filled after all candidates have fold evidence.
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
                "fold_evidence": _fold_evidence(selected_records),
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
                "rejection_reason": None,
                "limitations": [
                    _data_limitation(config),
                    "Backtest execution assumes the configured cost and liquidity model.",
                    "Statistical intervals describe sampling variability, not future performance.",
                ],
                "registry_run_id": None,
            }
            candidates.append(candidate)

        # PBO must be scored against the complete strategy set, not incrementally.
        # Computing it inside the per-hypothesis loop above scored each candidate
        # against only the hypotheses processed so far, so the earliest candidates
        # were marked "not evaluable: fewer than 3 strategies" even when the
        # study had six.  Recompute once, after every hypothesis has contributed.
        for candidate in candidates:
            fold_sharpes = fold_sharpes_for_pbo.get(candidate.get("hypothesis_id"))
            if fold_sharpes is None:
                continue
            recomputed = dict(
                stats_lib.probability_of_backtest_overfitting(
                    fold_sharpes_for_pbo, n_groups=4
                )
            )
            recomputed.update(
                {
                    "folds": len(folds),
                    "min_folds": int(config["min_folds"]),
                    "pbo_min_folds": 4,
                    "pbo_eligible": bool(pbo_status["eligible"]),
                }
            )
            if not pbo_status["eligible"]:
                recomputed["evaluated"] = False
                recomputed["reason"] = pbo_status["reason"] or "PBO not evaluable"
            candidate["pbo"] = recomputed

        # T7: retain coverage-rejected hypotheses as rejected lifecycle
        # records with structured coverage evidence and a registry run.  They
        # are intentionally excluded from eligible ranking/multiple-testing
        # p-values but remain part of the auditable research universe.
        rejected_candidates: list[dict[str, Any]] = []
        registry_warnings: list[dict[str, str]] = []
        for hypothesis in hypotheses:
            reason = coverage_rejections.get(hypothesis.id)
            if reason is None:
                continue
            records = candidate_fold_records.get(hypothesis.id, [])
            selected_for_rejection = [record for record in records if record.get("selected")]
            selected_fold_ids = {int(record["fold_id"]) for record in selected_for_rejection}
            attempted_records = candidate_attempted_records.get(hypothesis.id, [])
            per_fold_evidence: list[dict[str, Any]] = []
            for fold_id in sorted(all_fold_ids):
                fold_attempts = [
                    record for record in attempted_records if int(record["fold_id"]) == fold_id
                ]
                fold_selected = next(
                    (
                        record
                        for record in selected_for_rejection
                        if int(record["fold_id"]) == fold_id
                    ),
                    None,
                )
                per_fold_evidence.append(
                    {
                        "fold_id": fold_id,
                        "attempted_variant_ids": sorted(
                            {str(record["variant_id"]) for record in fold_attempts}
                        ),
                        "valid_variant_ids": sorted(
                            {
                                str(record["variant_id"])
                                for record in fold_attempts
                                if record.get("valid")
                            }
                        ),
                        "selected_variant_id": (
                            str(fold_selected["variant_id"]) if fold_selected else None
                        ),
                        "error": next(
                            (
                                record.get("error")
                                for record in fold_attempts
                                if not record.get("valid") and record.get("error")
                            ),
                            None,
                        ),
                    }
                )
            first_error = next(
                (
                    record.get("error")
                    for record in attempted_records
                    if not record.get("valid") and record.get("error")
                ),
                None,
            )
            coverage = {
                "reason": reason,
                "all_fold_ids": sorted(all_fold_ids),
                "selected_record_count": len(selected_for_rejection),
                "selected_fold_ids": sorted(selected_fold_ids),
                "missing_fold_ids": sorted(all_fold_ids - selected_fold_ids),
                "observed_variant_ids": sorted(
                    {str(record["variant_id"]) for record in records}
                ),
                "attempted_variant_ids": sorted(
                    {str(record["variant_id"]) for record in attempted_records}
                ),
                "attempted_records": attempted_records,
                "per_fold": per_fold_evidence,
                "first_error": first_error,
            }
            rejected_metrics = {
                "candidate_id": hypothesis.candidate_id,
                "hypothesis_id": hypothesis.id,
                "title": hypothesis.title,
                "lifecycle": "REJECTED",
                "rejection_reason": reason,
                "coverage": coverage,
                "status": "REJECTED",
            }
            rejected_config = {
                "cycle_id": cycle_id,
                "candidate_id": hypothesis.candidate_id,
                "hypothesis_id": hypothesis.id,
                "selection": "coverage rejection",
                "folds": folds,
                "data_path": config.get("data_path"),
            }
            registry_run_id = None
            registry_error = None
            try:
                registry_run_id = registry.record_run(
                    experiment_id,
                    config=rejected_config,
                    metrics=rejected_metrics,
                    dataset=panel,
                    status="REJECTED",
                    notes=reason,
                    seed=config["seed"],
                )
            except (RegistryError, ValueError, sqlite3.Error) as exc:
                registry_error = f"{type(exc).__name__}: {exc}"
                registry_warnings.append(
                    {
                        "scope": "rejected_candidate",
                        "candidate_id": hypothesis.candidate_id,
                        "hypothesis_id": hypothesis.id,
                        "error": registry_error,
                    }
                )
            rejected_candidates.append(
                {
                    "candidate_id": hypothesis.candidate_id,
                    "hypothesis_id": hypothesis.id,
                    "title": hypothesis.title,
                    "lifecycle": "REJECTED",
                    "rejection_reason": reason,
                    "coverage": coverage,
                    "registry_run_id": registry_run_id,
                    "registry_error": registry_error,
                }
            )

        # T6: per-hypothesis selected fold evidence.  The global fold_results
        # remains the global per-fold selection; this mapping is the
        # hypothesis-level lineage used by audits/replay.
        per_hypothesis_fold_evidence = {
            candidate["hypothesis_id"]: candidate["fold_evidence"]
            for candidate in candidates
        }

        # Multiple testing across the candidate set, using each candidate's
        # per-fold walk-forward selected Sharpe.
        if candidates:
            mt = stats_lib.multiple_testing(
                {candidate["hypothesis_id"]: candidate["fold_sharpes"] for candidate in candidates},
                alpha=0.05,
                min_folds=int(config["min_folds"]),
            )
        else:
            mt = {
                "method": "no candidates",
                "alpha": 0.05,
                "p_values": {},
                "holm_p": {},
                "bh_q": {},
                "rejected_holm_bh": [],
                "n_tests": 0.0,
                "evaluated": False,
            }
        mt_not_evaluated = set(mt.get("not_evaluated", []))
        for candidate in candidates:
            candidate["multiple_testing"] = mt
            pre_mt_pass = bool(candidate["statistical"]["pass"])
            candidate["statistical"]["multiple_testing_evaluated"] = (
                candidate["hypothesis_id"] not in mt_not_evaluated
            )
            candidate["statistical"]["multiple_testing_not_evaluated"] = (
                candidate["hypothesis_id"] in mt_not_evaluated
            )
            # ``rejected_holm_bh`` contains candidates that are significant
            # after Holm/BH adjustment; they are eligible, not rejected.
            # A candidate not in that list, or with no evaluable test, is
            # rejected for multiple testing.
            candidate["statistical"]["multiple_testing_rejected"] = (
                candidate["hypothesis_id"] in mt_not_evaluated
                or candidate["hypothesis_id"]
                not in mt.get("rejected_holm_bh", [])
            )
            candidate["statistical"]["multiple_testing_n_tests"] = mt.get("n_tests")
            mt_rejected = bool(candidate["statistical"]["multiple_testing_rejected"])
            candidate["statistical"]["pass"] = bool(pre_mt_pass and not mt_rejected)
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
                reasons = _validation_rejection_reasons(
                    pre_mt_pass=pre_mt_pass,
                    pbo_evaluable=pbo_evaluable,
                    pbo_reason=pbo_reason,
                    mt_rejected=mt_rejected,
                    mt_not_evaluated=bool(
                        candidate["statistical"]["multiple_testing_not_evaluated"]
                    ),
                    risk_passed=bool(candidate["risk"]["passed"]),
                    adversarial_survived=bool(candidate["adversarial"]["survived"]),
                    dsr_evaluated=bool(candidate["dsr"].get("evaluated", False)),
                )
                candidate["lifecycle"] = "REJECTED"
                candidate["rejection_reason"] = (
                    "Independent validation failed: " + "; ".join(reasons)
                )
            elif config["allow_paper_trading"]:
                candidate["lifecycle"] = "PAPER_TRADING"
                candidate["rejection_reason"] = None
            elif config["approve_for_review"] and config.get("approved_by") and config.get("approval_ref"):
                candidate["lifecycle"] = "APPROVED_FOR_REVIEW"
                candidate["rejection_reason"] = None
            else:
                candidate["lifecycle"] = "CONDITIONALLY_ACCEPTED"
                candidate["rejection_reason"] = None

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

        # Final research-universe counts must reconcile exactly: every
        # hypothesis is either an eligible candidate, a validation-rejected
        # candidate, or a coverage-rejected hypothesis.  Coverage rejections
        # are not eligible candidates and must not appear in MT p-values.
        eligible_candidate_count = len(eligible)
        validation_rejected_candidate_count = len(candidates) - eligible_candidate_count
        coverage_rejected_hypothesis_count = len(rejected_candidates)
        rejected_candidate_count = (
            validation_rejected_candidate_count + coverage_rejected_hypothesis_count
        )
        candidate_count = len(candidates) + coverage_rejected_hypothesis_count
        hypothesis_count = len(hypotheses)
        if hypothesis_count != candidate_count:
            raise RuntimeError(
                "research universe counts do not reconcile: "
                f"hypotheses={hypothesis_count}, candidates={candidate_count}"
            )
        if coverage_rejected_hypothesis_count != len(coverage_rejections):
            raise RuntimeError(
                "coverage rejection count does not reconcile: "
                f"rejected={coverage_rejected_hypothesis_count}, "
                f"reasons={len(coverage_rejections)}"
            )
        research_universe = {
            "hypothesis_count": hypothesis_count,
            "candidate_count": candidate_count,
            "eligible_candidate_count": eligible_candidate_count,
            "validation_rejected_candidate_count": validation_rejected_candidate_count,
            "coverage_rejected_hypothesis_count": coverage_rejected_hypothesis_count,
            "rejected_candidate_count": rejected_candidate_count,
            "coverage_rejection_count": len(coverage_rejections),
        }
        mt.update(
            {
                "hypothesis_count": hypothesis_count,
                "candidate_count": candidate_count,
                "eligible_candidate_count": eligible_candidate_count,
                "validation_rejected_candidate_count": validation_rejected_candidate_count,
                "coverage_rejected_hypothesis_count": coverage_rejected_hypothesis_count,
                "rejected_hypothesis_count": rejected_candidate_count,
                "coverage_rejection_count": len(coverage_rejections),
            }
        )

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
                    "rejection_reason": candidate["rejection_reason"],
                    "fold_sharpes": candidate["fold_sharpes"],
                    "fold_evidence": candidate.get("fold_evidence"),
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
                    status="COMPLETED",
                    notes=candidate["rejection_reason"] or candidate["lifecycle"],
                    seed=config["seed"],
                )
            except (RegistryError, ValueError, sqlite3.Error) as exc:
                candidate["registry_error"] = f"{type(exc).__name__}: {exc}"
                registry_warnings.append(
                    {
                        "scope": "candidate",
                        "candidate_id": candidate["candidate_id"],
                        "hypothesis_id": candidate["hypothesis_id"],
                        "error": candidate["registry_error"],
                    }
                )

        ranking = [
            {
                "rank": candidate["rank"],
                "candidate_id": candidate["candidate_id"],
                "hypothesis_id": candidate["hypothesis_id"],
                "title": candidate["title"],
                "lifecycle": candidate["lifecycle"],
                "dsr": _safe_float(candidate["dsr"].get("dsr")),
                "sharpe": _safe_float(candidate["summary"].get("sharpe")),
                "total_return": _safe_float(candidate["summary"].get("total_return")),
                "max_drawdown": _safe_float(candidate["summary"].get("max_drawdown")),
                "pbo": _safe_float(candidate["pbo"].get("pbo")),
                "stress_sharpe": _safe_float(candidate["stress"].get("sharpe")),
            }
            for candidate in sorted(
                eligible, key=lambda item: int(item.get("rank") or 0)
            )
        ]

        manifest.update(
            {
                "status": "COMPLETED_WITH_REGISTRY_WARNING" if registry_warnings else "COMPLETED",
                "completed_at": _utc_now(),
                "data": {
                    "source_type": panel.provenance.get("source_type"),
                    "source": panel.provenance.get("source"),
                    "fingerprint": panel.provenance.get("fingerprint"),
                    "quality": quality.as_dict(),
                    "data_audit": data_audit,
                },
                "folds": folds,
                "fold_results": fold_results,
                "per_hypothesis_fold_evidence": per_hypothesis_fold_evidence,
                "fold_evidence_scope": (
                    "per-hypothesis selected fold evidence; "
                    "fold_results remains the global per-fold selection; "
                    "coverage-rejected hypotheses are excluded (T7)"
                ),
                "coverage_rejections": coverage_rejections,
                "rejected_candidates": rejected_candidates,
                "research_universe": research_universe,
                "registry_warnings": registry_warnings,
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
                    _data_limitation(config),
                    "The cycle is a research demonstration, not a capital allocation.",
                ],
                "next_objective": "The highest-leverage next step is a purged walk-forward study on a frozen, versioned public dataset with a pre-registered out-of-sample window and a second independent cost/liquidity model.",
            }
        )
        from apex.monitoring.manifest import apply_monitoring

        apply_monitoring(manifest, config)
        _atomic_write_json(
            output_root / "candidates.json",
            {
                "cycle_id": cycle_id,
                "candidates": candidates,
                "ranking": ranking,
                "multiple_testing": mt,
                "rejected_candidates": rejected_candidates,
                "research_universe": research_universe,
                "registry_warnings": registry_warnings,
            },
        )
        evidence_dir = output_root / "evidence"
        evidence_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_jsonl(evidence_dir / "fold_results.jsonl", fold_results)
        _atomic_write_json(evidence_dir / "coverage_rejections.json", coverage_rejections)
        _atomic_write_json(evidence_dir / "rejected_candidates.json", rejected_candidates)
        _atomic_write_jsonl(evidence_dir / "candidate_metrics.jsonl", candidates)
        events = [
            _jsonable({"event": "agent_activity", **event})
            for event in manifest["agent_activity"]
        ]
        events.append(_jsonable({"event": "cycle_completed", "cycle_id": cycle_id}))
        _atomic_write_jsonl(evidence_dir / "events.jsonl", events)

        evidence_digest, evidence_files = _compute_evidence_digest(output_root)
        evidence_complete = True
        missing_registry = _missing_registry_runs(registry, manifest["candidates"])
        if missing_registry:
            raise RuntimeError(f"missing/invalid registry runs: {missing_registry}")
        registry_warning_ids = sorted(
            {
                str(candidate["candidate_id"])
                for candidate in manifest["candidates"]
                if candidate.get("registry_error")
            }
            | {
                str(warning["candidate_id"])
                for warning in registry_warnings
                if warning.get("candidate_id")
            }
        )
        if registry_warning_ids:
            manifest["status"] = "COMPLETED_WITH_REGISTRY_WARNING"
            manifest["registry_warning_ids"] = registry_warning_ids
            # No successful run exists in an outage: this list holds candidate
            # IDs, not registry run IDs.
            manifest["registry_exempt_run_ids"] = registry_warning_ids
            manifest["registry_warning_count"] = len(registry_warning_ids)
        else:
            manifest["status"] = "COMPLETED"
            manifest["registry_warning_ids"] = []
            manifest["registry_exempt_run_ids"] = []
            manifest["registry_warning_count"] = 0
        manifest["completed_at"] = _utc_now()
        manifest["research_id"] = _research_id(
            config,
            cycle_id,
            config["experiment_name"],
            config["registry_path"],
            cost_model,
            risk_config,
            config.get("data_path"),
        )
        manifest["evidence_digest"] = evidence_digest
        manifest["evidence_files"] = evidence_files
        manifest["registry_run_ids"] = {
            str(candidate["candidate_id"]): candidate.get("registry_run_id")
            for candidate in manifest["candidates"]
        }
        manifest["registry_missing_run_ids"] = missing_registry
        manifest["completion"] = {
            "protocol": "evidence-then-manifest-v1",
            "evidence_digest": evidence_digest,
            "evidence_file_count": len(evidence_files),
        }
        manifest["manifest_payload_digest"] = _manifest_payload_digest(manifest)
        _atomic_write_json(manifest_path, manifest)
        verification = manifest_completion_status(output_root)
        if verification.get("status") not in {
            "COMPLETED",
            "COMPLETED_WITH_REGISTRY_WARNING",
        } or verification.get("evidence_intact") is not True:
            raise RuntimeError("completed manifest verification failed")

        return {
            "cycle_id": cycle_id,
            "status": manifest["status"],
            "experiment_id": experiment_id,
            "experiment_name": config["experiment_name"],
            "panel_fingerprint": panel.provenance.get("fingerprint"),
            "data_audit_passed": data_audit["passed"],
            "pbo_eligible": bool(pbo_status["eligible"]),
            "pbo_status": pbo_status,
            "validation": manifest["validation"],
            "monitoring": manifest.get("monitoring"),
            "candidates": [
                {
                    "candidate_id": candidate["candidate_id"],
                    "hypothesis_id": candidate["hypothesis_id"],
                    "title": candidate["title"],
                    "lifecycle": candidate["lifecycle"],
                    "rank": candidate.get("rank"),
                    "dsr": _safe_float(candidate["dsr"].get("dsr")),
                    "sharpe": _safe_float(candidate["summary"].get("sharpe")),
                    "total_return": _safe_float(candidate["summary"].get("total_return")),
                    "max_drawdown": _safe_float(candidate["summary"].get("max_drawdown")),
                    "pbo": _safe_float(candidate["pbo"].get("pbo")),
                    "stress_sharpe": _safe_float(candidate["stress"].get("sharpe")),
                    "rejection_reason": candidate["rejection_reason"],
                    "registry_run_id": candidate.get("registry_run_id"),
                }
                for candidate in sorted(
                    candidates, key=lambda item: (item.get("rank") is None, item.get("rank") or 0)
                )
            ],
            "ranking": ranking,
            "rejected_candidates": [
                {
                    "candidate_id": rejected["candidate_id"],
                    "hypothesis_id": rejected["hypothesis_id"],
                    "title": rejected["title"],
                    "lifecycle": rejected["lifecycle"],
                    "rejection_reason": rejected["rejection_reason"],
                    "coverage": rejected["coverage"],
                    "missing_fold_ids": rejected["coverage"]["missing_fold_ids"],
                    "registry_run_id": rejected["registry_run_id"],
                    "registry_error": rejected["registry_error"],
                }
                for rejected in rejected_candidates
            ],
            "research_universe": research_universe,
            "registry_warnings": registry_warnings,
            "multiple_testing": mt,
            "output_dir": str(output_root),
            "manifest_path": str(manifest_path),
            "evidence_digest": evidence_digest,
            "evidence_files": evidence_files,
            "registry_missing_run_ids": missing_registry,
            "registry_warning_ids": registry_warning_ids,
            "manifest_completion": manifest_completion_status(output_root),
        }
    except Exception as exc:
        manifest["status"] = "FAILED"
        manifest["failure_reason"] = f"{type(exc).__name__}: {exc}"
        manifest["completed_at"] = _utc_now()
        manifest["failure_at"] = manifest["completed_at"]
        if evidence_complete:
            try:
                digest, files = _compute_evidence_digest(output_root)
                manifest["evidence_status"] = "complete_unmanifested"
                manifest["evidence_digest"] = digest
                manifest["evidence_files"] = files
            except (OSError, RuntimeError):
                manifest["evidence_status"] = "partial"
        else:
            manifest["evidence_status"] = (
                "partial"
                if (output_root / "candidates.json").is_file()
                or (output_root / "evidence").is_dir()
                else "not_started"
            )
        try:
            _atomic_write_json(manifest_path, manifest)
        except OSError:
            pass
        raise
    finally:
        registry.close()
