# T9 statistical review — Deflated Sharpe Ratio in the tournament gate

- Date: 2026-12-21 (Haiti Standard Time, UTC-05:00)
- Scope: `src/apex/tournament/stats.py::deflated_sharpe_ratio` and its use in
  `src/apex/tournament/pipeline.py` as the `min_validation_dsr` promotion gate.
- Status: **RESOLVED** by `6e003c1`, merged in `7266afe`.
- Method: source review, independent re-derivation of the estimator, numerical
  comparison against the existing `apex.validation` implementation, and a
  parity/sensitivity test. No synthetic results were treated as evidence of
  profitability.

## FACT

1. Before the fix, `tournament/stats.py` accepted `sr_variance` but did not use
   it in the z statistic. It computed
   `expected_max = sqrt(2*ln(N))/sqrt(T)` and
   `z = (SR - expected_max) / (denom/sqrt(T))`.
2. That formula has no Euler-Mascheroni term, no `1/(N*e)` term, no estimator
   variance, and uses `T` rather than `T-1` in the scaling.
3. `apex/validation.py::deflated_sharpe_ratio` already implemented the Lo (2002)
   / Bailey & Lopez de Prado (2014) formula: estimator variance from the
   observed moments, Euler-Mascheroni correction, and `sqrt(T-1)` scaling.
4. The tournament value feeds a hard gate: `pipeline.py` sets
   `min_validation_dsr = 0.95` and rejects candidates whose DSR is below it.
5. The pipeline called the tournament function with `sr_variance=None`, so the
   live path used the unit-variance approximation even though the parameter
   existed.

## Numerical evidence (T=240, N=16, observed SR≈0.25, skew/kurtosis from the
## same returns sample)

| sr_variance assumption | implementation (old) | reference (1/T) | reference (4/T) |
|---|---|---|---|
| DSR | 0.933 | 0.979 | 0.611 |
| expected max SR0 | 0.152 | 0.116 | 0.232 |

At SR≈0.25 the old statistic sat just below the 0.95 gate while the
variance-aware statistic was on either side of it depending on the true
estimator variance.

## INFERENCE

- The old statistic was **not variance-aware**. In low-variance regimes it was
  conservative (0.933 vs 0.979); in high-variance regimes it was
  **anti-conservative** (0.933 vs 0.611). Because the value is a promotion
  gate, that is a false-promotion path, not just a reporting difference.
- Root cause: two implementations diverged, the gate used the simpler one, and
  the unused parameter was documented as a "diagnostic/fallback" rather than
  wired into the decision. The docstring's explicit warning did not prevent
  the divergence because the gate consumed the number regardless.
- The old statistic was not wrong in sign or scale for the unit-variance null;
  it was the wrong null for a gate whose threshold is absolute (0.95).

## Resolution

`6e003c1` makes the tournament function use the same estimator as
`apex/validation.py`:

- estimator variance from the observed moments by default (`sr_variance=None`),
  or an explicit valid override;
- Euler-Mascheroni expected maximum with `1/(N*e)`;
- `sqrt(T-1)` scaling;
- result includes `sr_variance_assumed` so manifests can label when the
  moment-based estimator was used instead of an observed override.

The T9 test was rewritten from "pins the approximation" to
"asserts parity, variance sensitivity, trial sensitivity, and explicit
fallback labeling". It now imports `pandas` only to reproduce the validation
path's moment estimators, then asserts:

- `z` equals `deflated_sharpe_ratio_zscore` within 1e-9;
- `dsr` equals `deflated_sharpe_ratio` within 1e-12;
- quadrupling `sr_variance` lowers DSR and is flagged as observed;
- NaN/0/negative variance fall back to the moment estimator and are flagged
  `sr_variance_assumed=True`;
- 60 trials do not increase DSR over 16;
- a 20-observation series is not evaluable.

## Acceptance criteria and evidence

- Parity with `apex.validation`: 1e-12 on DSR, 1e-9 on z (test-enforced).
- Monotonic variance sensitivity and trial sensitivity (test-enforced).
- Focused suite: 31/31 passed (`test_tournament_pbo.py`,
  `test_validation.py`, `test_tournament_parameter_sensitivity.py`).
- Tournament PBO file: 14/14 passed (6m28s wall on this host).
- No strategy, capital, or live-order path was touched or enabled.

## Remaining / UNKNOWN

- The distribution of realized estimator variance across live research cycles
  has not been measured; `sr_variance_assumed` is now emitted so this can be
  monitored rather than assumed.
- The Lo estimator assumes finite moments and approximate iid sampling. For
  heavy-tailed or cross-fold-dependent returns, a bootstrap variance may be
  preferable; that is a separate methodological change requiring its own
  review.
- The 0.95 threshold was not re-tuned. With the corrected statistic, cycle
  outcomes can change; that is expected and is why the formula fix is a
  validation change, not a performance claim.

## Acceptance status

T9 is closed for the methodological defect identified: the gate now uses a
variance-aware, internally consistent DSR. Any future formula change requires
a fresh independent review and an explicit decision on the 0.95 threshold.