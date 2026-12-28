# NEXT_ACTIONS — APEX

Date: 2026-12-28. Prioritized next phase after the T5–T9 reconciliation and the
APEX-EP-0001 economic proof. Nothing here is authorized as trading execution;
APEX remains paper/research only, and the §182 hold for SoloEmpire
commercial/financial actions remains active.

## Current state (2026-12-28)

- Branch `research/net-cost-evaluation` @ `d2b9c02`; **not merged to `main`**
  (main remains at the 2026-12-21 baseline `7266afe`).
- The execution model now uses one atomic path (`CostModel.execute` ->
  `FillPlan`, `_ExecutionBook._apply` single net order per bar, capped orders
  deferred rather than partially filled), volume-based participation, and the
  correct exit side. `synthetic_bars` default volume is 1e6 (was 10, which
  caused equity explosion and a permanently binding cap).
- Data adapter honors `on_gap=report` (stops and reports an incomplete range
  instead of treating a short page as a stall); `on_gap=raise` still fails
  closed.
- `run_cycle` honors frozen `cost_model`/`risk_config`, validates unknown keys,
  records the effective config, and binds it into the research identity.
- The proof runner pins this checkout, passes the frozen fold bounds, and writes
  a SHA-256 bundle; the evaluator fails closed when the data fingerprint is
  missing from both manifest and frozen metadata.
- **APEX-EP-0001 (real 40,149-bar panel, 4 folds, 6 candidates) is NEGATIVE**:
  all study checks pass; 60 candidate checks (13 passed / 52 failed / 0 not
  evaluable); no admissible candidate. C-001 is closest (+30.1% net, sharpe
  0.779) but fails confidence, DSR, PBO, multiple testing, risk, adversarial,
  fold consistency (2/4 positive) and lifecycle. See the report and bundle in
  `reports/economic_proof/`.
- Test status: `test_pipeline_cost_config.py` 4/4, `test_execution_model.py`
  6/6, `test_cost_exit_side.py` 2/2, `test_preregistration_harness.py` 5/5,
  `test_proof_acceptance.py` 7/7, `test_import_integrity.py` 3/3,
  `test_tournament_pbo.py` 14/14. Full suite excluding PBO is 100% exit 0
  (`suite_rest.log`, 100% line, `EXIT=0`; no summary line captured). The single
  failing test in older logs (`test_fetch_range_gap_reports_and_can_raise`)
  predates `01fd85c` and passes now. Full suite including PBO is 100% exit 0
  (`full_final.log`, reaches 100%, `EXIT=0`; no summary line captured).
- Golden Sharpe in `test_backtest_regressions.py` updated
  8.48673449660157 -> 8.549196046322438 to reflect the new execution model.

## Next work packages, in priority order

1. **Merge `research/net-cost-evaluation` to `main` via PR #19.** It carries
   the execution-model behavior change (golden Sharpe) and the proof harness.
   Merge only after CI is green and independent review approves; do not bypass
   branch protection. The delegated reviewer provider is down (HTTP 404), so a
   direct review found no BLOCKER/MAJOR but an independent/owner approval is
   still required.
2. **Regenerate or retire the 1996/larger evidence** under the new execution
   model; the old reports are stale relative to the engine.
3. **Follow-up study (APEX-EP-0002)** if the owner wants to pursue a signal:
   freeze a new pre-registration with a new hypothesis/grid/cost sensitivity;
   do not re-threshold EP-0001 after seeing the NEGATIVE.
4. **Cost-sensitivity sweep — blocked by the runtime, not the code.**
   `zero_cost` vs `high_cost` on EP-0001 via `scripts/run_cost_sensitivity.py`.
   The harness and 5/5 tests pass, and a reduced-scale smoke completed
   `zero_cost`, but a full 4-fold preset exceeds the 600s foreground cap and
   background jobs are reaped here. Run the documented command in a runtime
   that keeps long jobs alive (or split presets across such a runtime), using
   a fresh `--out` if the killed run left locked registry files in
   `reports/economic_sensitivity`, then use the table to decide whether
   transaction costs bind before EP-0002.
5. **Done — single full-suite record:** full suite including PBO 100% exit 0
   (`full_final.log`).
6. **A6 — promotion identity** remains an owner decision (see 2026-12-21).

## Verified baseline

- `main` HEAD `7266afe`: A5 fix, T6/T7/T8 integration, T9 variance-aware DSR,
  T9 review, task ledger, and documentation reconciliation.
- Tests: `test_risk_engine.py` 14/14 (3 new tests fail on old code);
  `test_tournament_pbo.py` 14/14 (6m28s); focused T9 set 31/31; full suite
  pre-T9 full run 100%/exit 0 (no F/E; slowest 132.11s); final code verified
  on the 90% prefix (no failures), the full tournament file (14/14), and
  focused 31/31. A `--timeout=180` run produced a false timeout on the 132s
  T6 6-fold test; it passes in 126s with `--timeout=300`. A final-code full
  run with the six heaviest deselected exited 0 at 100% with no F/E; the
  deselected tests are covered by the tournament file (14/14) and the T8
  file (15/15). A7/A11 focused suite: 47/47.
- Untracked `data/`, `.idea/`, `.mypy_cache/`, and the `.git.bak-...` directory
  were preserved and are not committed.

## Next work packages, in priority order

1. **A6 — promotion identity (governance decision).**
   - Current state: `promote` requires `approved_by`, `approval_ref`, and a
     passing validation metric. Residual: approver identity is self-asserted.
   - Options: (a) require `metrics["validation"]["validated_by"]` to differ
     from `approved_by` and reference an external decision/approval id;
     (b) document the local-registry residual and rely on the external
     approval ref. Choose with the owner; implement only the chosen option
     with a migration/back-compat path and tests.
   - Acceptance: existing promotion tests updated intentionally; unauthorized
     promotion (missing/mismatched validation or approver) refused.

2. **Independent T7/T8 re-review (read-only).**
   - Re-review the merged T7/T8 diffs against their contracts, especially
     atomic completion ordering, registry-warning statuses, and rejected-candidate
     reconciliation. Do not modify during review; file findings, then fix in a
     bounded package and re-run.

3. **Data-window integration coverage (remaining).**
   - Boundary validation is DONE (`4fad9fd`): exact-grid completeness, duplicate
     rejection, leading/trailing gaps, inverted range, missing weekly bar; 6 new
     tests, mutation-checked.
   - Stubbed integration coverage is DONE (`539eb6f`/merge `c6c8adc`): partial
     stub response fails closed (mutation-checked), Monday-opened 1w alignment,
     and complete-store no-network short-circuit.
   - Remaining only: live-network integration tests, kept opt-in/skipped by
     default; and no silent partial frames.

4. **Full-suite runtime and a single 100% record (process).**
   - The heaviest tests are 132s (T6 6-fold), 106s, 96s (T8), 68s, 64s, 61s.
     Mark them `slow` and/or parallelize (`pytest-xdist` not installed); use a
     300s+ per-test limit or none. A 180s global limit produced false timeouts.
   - Produce one uninterrupted full-suite record with counts and wall time, and
     update `PROJECT_STATE.md`.

5. **T9 monitoring (follow-up).**
   - Log/observe `sr_variance_assumed` and realized estimator variance across
     research cycles; if the moment-based estimator is used persistently,
     evaluate a bootstrap variance and a threshold review (0.95) with the owner.

## Guardrails

- No live orders, credentials, real-capital allocation, or uncontrolled
  autonomy. Paper trading only. No strategy self-approval.
- No destructive Git/filesystem operations; preserve branches, worktrees, and
  untracked work. Escalate any action outside this scope.
- Evidence before completion; small reversible changes; stop on failed
  preconditions or scope ambiguity.

## Next phase — degradation monitoring

- Implemented: `check_degradation` (Sharpe relative drop, DSR absolute drop, PBO increase, drawdown breach) with `ok`/`degraded`/`insufficient_data`; 15 tests, mutation-checked.
- Next: wire the detector into cycle completion/reporting (read-only), add alerting/retention, and a live-network opt-in data check.
- Acceptance: flags known breaches, stays ok within tolerance, never promotes or orders.
- Integrated: manifest-level checks (`check_manifest_files`) for any cycle output; the detector remains read-only and never changes status or promotion.
- CLI integrated: `python -m apex.monitoring` for alerting/ops; exit codes 0 ok, 1 degraded, 3 insufficient, 2 error.
- Integrated: optional `degradation_baseline` config surfaces monitoring in the manifest/result without changing status; missing baselines are insufficient_data, not cycle failures.
- Live integration extended: ensure_bars 1h/1w against Binance.US passes under APEX_ALLOW_NETWORK=1 (4/4); default runs skip these opt-in tests.
- Alerting integrated: `python -m apex.monitoring ... --alert-log PATH` retains JSONL records; non-ok alerts by default, `--always-alert` for ok.
- Retention integrated: `--max-log-bytes N` caps alert-log growth via PATH.1 rotation; default remains unlimited.
- Retention extended: `--log-backups N` preserves N generations (.1-.N);
default remains 1.
