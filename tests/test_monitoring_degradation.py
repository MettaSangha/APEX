"""Tests for read-only strategy degradation detection."""

from dataclasses import FrozenInstanceError

import pytest

from apex.monitoring import (
    DegradationPolicy,
    Snapshot,
    check_degradation,
)


def _base(**overrides):
    values = {
        "sharpe": 1.00,
        "dsr": 0.90,
        "max_drawdown": 0.15,
        "pbo": 0.30,
        "n_observations": 1000,
    }
    values.update(overrides)
    return Snapshot(**values)


def test_ok_when_metrics_match():
    report = check_degradation(_base(), _base())
    assert report.status == "ok"
    assert report.reasons == ()
    assert set(report.evaluated) == {"sharpe", "dsr", "pbo", "max_drawdown"}


def test_ok_within_thresholds():
    current = _base(
        sharpe=0.80,  # 20% relative drop, exactly at tolerance
        dsr=0.80,  # 0.10 absolute drop
        pbo=0.40,  # 0.10 increase
        max_drawdown=0.20,  # within 0.25 limit
    )
    report = check_degradation(current, _base())
    assert report.status == "ok"
    assert report.reasons == ()


def test_degraded_on_sharpe_drop():
    report = check_degradation(_base(sharpe=0.50), _base())
    assert report.degraded
    assert any("sharpe" in reason for reason in report.reasons)


def test_sharpe_boundary_is_not_degraded():
    # Exactly 30% relative drop equals the threshold; strict comparison holds.
    report = check_degradation(_base(sharpe=0.70), _base())
    assert report.status == "ok"


def test_degraded_on_dsr_drop():
    report = check_degradation(_base(dsr=0.60), _base())
    assert report.degraded
    assert any("dsr" in reason for reason in report.reasons)


def test_degraded_on_pbo_increase():
    report = check_degradation(_base(pbo=0.60), _base())
    assert report.degraded
    assert any("pbo" in reason for reason in report.reasons)


def test_degraded_on_drawdown_breach():
    report = check_degradation(_base(max_drawdown=0.30), _base())
    assert report.degraded
    assert any("max_drawdown" in reason for reason in report.reasons)


def test_insufficient_data_on_small_sample():
    report = check_degradation(_base(n_observations=100), _base())
    assert report.status == "insufficient_data"
    assert report.degraded is False
    assert any("n_observations" in reason for reason in report.reasons)


def test_insufficient_data_when_no_metrics_comparable():
    report = check_degradation(Snapshot(), _base())
    assert report.status == "insufficient_data"
    assert report.evaluated == ()


def test_skips_metrics_missing_from_current():
    current = _base(sharpe=0.90, dsr=None, pbo=None, max_drawdown=None)
    report = check_degradation(current, _base())
    assert report.status == "ok"
    assert report.evaluated == ("sharpe",)


def test_nan_metric_is_not_evaluated():
    current = Snapshot(sharpe=float("nan"), n_observations=1000)
    report = check_degradation(current, _base())
    assert report.status == "insufficient_data"
    assert "sharpe" not in report.evaluated


def test_nan_metric_does_not_block_other_metrics():
    report = check_degradation(_base(sharpe=float("nan")), _base())
    assert report.status == "ok"
    assert "sharpe" not in report.evaluated


def test_policy_rejects_invalid_tolerances():
    with pytest.raises(ValueError):
        DegradationPolicy(max_sharpe_drop=-0.1)
    with pytest.raises(ValueError):
        DegradationPolicy(min_observations=0)


def test_report_reports_all_breaches():
    report = check_degradation(
        _base(sharpe=0.40, dsr=0.50, pbo=0.70, max_drawdown=0.40),
        _base(),
    )
    assert report.degraded
    assert len(report.reasons) == 4
    assert set(report.evaluated) == {"sharpe", "dsr", "pbo", "max_drawdown"}


def test_snapshots_are_immutable():
    snapshot = _base()
    with pytest.raises(FrozenInstanceError):
        snapshot.sharpe = 0.0  # type: ignore[misc]
