# NEXT_ACTIONS — APEX

Date: 2026-12-21. Prioritized next phase after the T5–T9 reconciliation.
Nothing here is authorized as trading execution; APEX remains paper/research
only, and the §182 hold for SoloEmpire commercial/financial actions remains
active.

## Verified baseline

- `main` HEAD `7266afe`: A5 fix, T6/T7/T8 integration, T9 variance-aware DSR,
  T9 review, task ledger, and documentation reconciliation.
- Tests: `test_risk_engine.py` 14/14 (3 new tests fail on old code);
  `test_tournament_pbo.py` 14/14 (6m28s); focused T9 set 31/31; full suite
  pre-T9 full run 100%/exit 0 (no F/E; slowest 132.11s); final code verified
  on the 90% prefix (no failures), the full tournament file (14/14), and
  focused 31/31. A `--timeout=180` run produced a false timeout on the 132s
  T6 6-fold test; it passes in 126s with `--timeout=300`. A final-code full
  run with `--timeout=300` is in background for exact counts.
- Untracked `data/`, `.idea/`, `.mypy_cache/`, and the `.git.bak-...` directory
  were preserved and are not committed.

## Next work packages, in priority order

1. **A7 — DB-level fill uniqueness (low).**
   - Add a migration/guard in `src/apex/paper/ledger.py`: detect duplicate
     `fills(order_id)` rows, fail closed with a clear error if present, then
     create a unique index on `fills(order_id)`.
   - Add a regression test that a second fill for one order is refused at the
     database level, and that an existing duplicate is reported rather than
     silently allowed.
   - Acceptance: focused ledger/paper tests pass; duplicate pre-check behavior
     covered; no change to the synchronous broker's atomic path.

2. **A11 — API bind/origin controls (low).**
   - Refuse non-loopback `--host` unless an explicit `--allow-non-loopback`
     flag is supplied; document the risk.
   - If `do_POST` mutates state, require an allowed `Origin`/`Host` and return
     403 otherwise; if it is read-only, document that and add a test for the
     bind guard only.
   - Add an API test for the default loopback bind and the refusal path.
   - Acceptance: `test_api.py` passes; no behavior change for local clients.

3. **A6 — promotion identity (governance decision).**
   - Current state: `promote` requires `approved_by`, `approval_ref`, and a
     passing validation metric. Residual: approver identity is self-asserted.
   - Options: (a) require `metrics["validation"]["validated_by"]` to differ
     from `approved_by` and reference an external decision/approval id;
     (b) document the local-registry residual and rely on the external
     approval ref. Choose with the owner; implement only the chosen option
     with a migration/back-compat path and tests.
   - Acceptance: existing promotion tests updated intentionally; unauthorized
     promotion (missing/mismatched validation or approver) refused.

4. **Independent T7/T8 re-review (read-only).**
   - Re-review the merged T7/T8 diffs against their contracts, especially
     atomic completion ordering, registry-warning statuses, and rejected-candidate
     reconciliation. Do not modify during review; file findings, then fix in a
     bounded package and re-run.

5. **Data-window validation and integration coverage (medium).**
   - Strengthen `assess_quality`/`load_range` gap/partial-frame rejection tests
     with boundary cases: single missing bar, leading/trailing gaps, duplicate
     timestamps, weekly-grid Monday anchoring, embargo edges.
   - Add integration coverage for `load_range` fail-closed behavior and for
     1w grid alignment; keep network integration tests opt-in/skipped by default.
   - Acceptance: new boundary tests pass; existing data tests unchanged in
     intent; no silent partial frames.

6. **Full-suite runtime and a single 100% record (process).**
   - Measure per-test durations; mark genuinely slow tests (`slow`) and consider
     `pytest-xdist` (not installed) or reducing redundant 6-fold cycles in
     tests. Use a per-test limit of 300s+ (or none): the heaviest test is a
     132s T6 6-fold cycle, so a 180s global limit produces false timeouts.
     Do not weaken assertions to gain speed.
   - Produce one uninterrupted full-suite record with counts and wall time, and
     update `PROJECT_STATE.md`.

7. **T9 monitoring (follow-up).**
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
