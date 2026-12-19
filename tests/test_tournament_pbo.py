"""Regression tests for explicit PBO eligibility and fail-closed cycles."""

from __future__ import annotations

import json

import numpy as np
import pytest

from apex.tournament.pipeline import _pbo_status, run_cycle
from apex.tournament.stats import deflated_sharpe_ratio as tournament_dsr


@pytest.mark.parametrize(
    "folds,min_folds,eligible,reason",
    [
        (2, 3, False, "fewer than 4 folds; fewer than min_folds (3)"),
        (3, 3, False, "fewer than 4 folds"),
        (3, 4, False, "fewer than 4 folds; fewer than min_folds (4)"),
        (4, 3, True, None),
        (4, 4, True, None),
    ],
)
def test_pbo_status_boundaries(folds, min_folds, eligible, reason):
    status = _pbo_status(folds, min_folds)
    assert status["eligible"] is eligible
    assert status["status"] == ("EVALUABLE" if eligible else "NOT_EVALUABLE")
    if reason is None:
        assert status["reason"] is None
        assert status["warnings"] == []
    else:
        assert status["reason"] == reason
        assert status["warnings"]


def test_run_cycle_marks_pbo_not_evaluable_for_two_folds_and_min_folds(tmp_path):
    config = {
        "cycle": 9101,
        "cycle_id": "TEST-PBO-2FOLD",
        "experiment_name": "APEX-TEST-PBO-2FOLD",
        "registry_path": str(tmp_path / "registry.sqlite3"),
        "output_dir": str(tmp_path / "reports"),
        "bars": 400,
        "symbols": ["AAA/USD", "BBB/USD"],
        "timeframe": "1h",
        "seed": 1,
        "folds": 2,
        "min_test_bars": 100,
        "embargo": 24,
        "bootstrap_n": 10,
        "bootstrap_block": 10,
        "min_folds": 3,
    }

    result = run_cycle(config)
    manifest = json.loads(
        (tmp_path / "reports" / "TEST-PBO-2FOLD" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )

    assert result["status"] == "COMPLETED"
    assert result["pbo_eligible"] is False
    assert result["pbo_status"]["status"] == "NOT_EVALUABLE"
    assert result["pbo_status"]["folds"] == 2
    assert result["pbo_status"]["min_folds"] == 3
    assert "fewer than 4 folds" in result["pbo_status"]["reason"]
    assert "min_folds (3)" in result["pbo_status"]["reason"]
    assert manifest["pbo_status"]["status"] == "NOT_EVALUABLE"
    assert manifest["validation"]["folds_requested"] == 2
    assert manifest["validation"]["folds_actual"] == 2

    assert result["candidates"], "expected candidate evidence for the 2-fold cycle"
    assert all(candidate["lifecycle"] == "REJECTED" for candidate in result["candidates"])
    assert any(
        "PBO not evaluable" in (candidate["rejection_reason"] or "")
        for candidate in result["candidates"]
    )
    for candidate in manifest["candidates"]:
        assert candidate["pbo"]["evaluated"] is False
        assert candidate["pbo"]["pbo_eligible"] is False
        assert candidate["statistical"]["pbo_evaluated"] is False
        assert candidate["statistical"]["pass"] is False
        assert "PBO not evaluable" in candidate["rejection_reason"]


def test_tournament_dsr_normal_approximation_fallback_and_trial_sensitivity() -> None:
    """T9 closure: document approximation, exercise fallback and trial sensitivity.

    The tournament DSR uses a normal approximation to E[max]; ``sr_variance`` is
    a reported observed-variance diagnostic/fallback.  This test pins the
    fallback and the trial-count sensitivity without changing the statistical
    formula.  A formula change requires independent statistical review.
    """
    returns = np.array(
        [0.001 + 0.00015 * np.sin(i / 7.0) + 0.00005 * np.cos(i / 3.0) for i in range(240)]
    )
    mean = float(np.mean(returns))
    std = float(np.std(returns, ddof=1))
    assert std > 0
    observed = mean / std
    centered = (returns - mean) / std
    skew = float(np.mean(centered**3))
    kurtosis = float(np.mean(centered**4))

    one = tournament_dsr(
        observed,
        n_observations=len(returns),
        n_trials=1,
        skew=skew,
        kurtosis=kurtosis,
    )
    many = tournament_dsr(
        observed,
        n_observations=len(returns),
        n_trials=50,
        skew=skew,
        kurtosis=kurtosis,
    )
    fallback = tournament_dsr(
        observed,
        n_observations=len(returns),
        n_trials=10,
        skew=skew,
        kurtosis=kurtosis,
        sr_variance=None,
    )
    finite = tournament_dsr(
        observed,
        n_observations=len(returns),
        n_trials=10,
        skew=skew,
        kurtosis=kurtosis,
        sr_variance=1e-6,
    )
    invalid = tournament_dsr(
        observed,
        n_observations=len(returns),
        n_trials=10,
        skew=skew,
        kurtosis=kurtosis,
        sr_variance=float("nan"),
    )
    zero = tournament_dsr(
        observed,
        n_observations=len(returns),
        n_trials=10,
        skew=skew,
        kurtosis=kurtosis,
        sr_variance=0.0,
    )
    negative = tournament_dsr(
        observed,
        n_observations=len(returns),
        n_trials=10,
        skew=skew,
        kurtosis=kurtosis,
        sr_variance=-1.0,
    )

    assert one["evaluated"] is True
    assert 0.0 <= one["dsr"] <= 1.0
    assert many["dsr"] <= one["dsr"]
    assert many["n_trials"] == 50
    assert fallback["evaluated"] is True
    assert fallback["sr_variance"] == pytest.approx(max(observed**2, 1e-12))
    assert finite["evaluated"] is True
    assert finite["sr_variance"] == pytest.approx(1e-6)
    assert invalid["evaluated"] is True
    assert invalid["sr_variance"] == pytest.approx(max(observed**2, 1e-12))
    assert zero["evaluated"] is True
    assert zero["sr_variance"] == pytest.approx(max(observed**2, 1e-12))
    assert negative["evaluated"] is True
    assert negative["sr_variance"] == pytest.approx(max(observed**2, 1e-12))
    # The docstring says sr_variance is a reported/fallback-only diagnostic:
    # for the same observed/skew/kurtosis/trials, it must not move z/DSR.
    assert fallback["z"] == pytest.approx(finite["z"])
    assert fallback["dsr"] == pytest.approx(finite["dsr"])
    # n_trials=2 is the code's max(n_trials, 2) boundary.
    two = tournament_dsr(
        observed,
        n_observations=len(returns),
        n_trials=2,
        skew=skew,
        kurtosis=kurtosis,
    )
    assert two["evaluated"] is True
    assert 0.0 <= two["dsr"] <= 1.0
    assert two["dsr"] <= one["dsr"]
