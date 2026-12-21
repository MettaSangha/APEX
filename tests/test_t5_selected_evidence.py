"""Regression test for T5 selected-evidence parameter sensitivity."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest


def test_parameter_sensitivity_uses_selected_records_and_reports_incomplete_variants():
    """T5 must not reject a hypothesis because a non-selected variant lacks folds.

    The selected records cover all folds exactly once.  The incomplete V-B
    variant is a robustness/coverage diagnostic only; sensitivity is computed
    from the selected per-fold observations.  The old gate rejected the whole
    hypothesis for this reason.
    """
    from apex.tournament.pipeline import _parameter_sensitivity

    all_fold_ids = {1, 2, 3}
    records = [
        {"fold_id": 1, "variant_id": "V-A", "test_sharpe": 1.0, "selected": True},
        {"fold_id": 2, "variant_id": "V-A", "test_sharpe": 1.2, "selected": True},
        {"fold_id": 3, "variant_id": "V-A", "test_sharpe": 1.4, "selected": True},
        {"fold_id": 1, "variant_id": "V-B", "test_sharpe": 99.0, "selected": False},
        # V-B has no folds 2 or 3; it must not block T5.
    ]
    selected_records = [record for record in records if record["selected"]]

    error, sensitivity = _parameter_sensitivity(
        records,
        selected_records,
        all_fold_ids,
        [SimpleNamespace(id="V-A"), SimpleNamespace(id="V-B")],
    )

    assert error is None
    assert sensitivity is not None
    assert sensitivity["selected_variant_count"] == 1
    assert sensitivity["selected_test_sharpe_std"] == pytest.approx(
        float(np.std([1.0, 1.2, 1.4], ddof=1))
    )
    assert sensitivity["selection_frequency"] == {"V-A": 3, "V-B": 0}
    # The helper reports incomplete coverage; it does not emit a rejection.
    assert "rejection" not in sensitivity
    assert sensitivity["non_selected_incomplete_variants"] == {"V-B": [2, 3]}
