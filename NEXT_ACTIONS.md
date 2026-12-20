# NEXT_ACTIONS — APEX

Priority order depends on the next verified gate. Each action needs a
reproduction/acceptance criterion and a commit only after evidence.

## P0 — Audit evidence (completed; findings tracked)

1. **Architecture/risk/execution/API audit — COMPLETED.** Findings are in
   `AUDIT_FINDINGS.md`. A1/A2/A3/A4 are fixed; A5-A11 remain open. Read-only;
   no file modifications. A3 is at `617612b` (168/2).

2. **Tournament/strategy-evaluation audit — COMPLETED.** T1-T4 are fixed;
   T5-T9 remain open. Read-only; no file modifications.

3. **Bounded tournament reproduction — DONE.**
   - 600 bars, 2 symbols, 1h, seed 20261204, folds 2, `min_test_bars=100`,
     `embargo=24`, `bootstrap_n=100`, cost stress 2.0: rc 0, 27.31s,
     status `COMPLETED`, no coverage rejections, all six candidates
     `REJECTED`.
   - Acceptance met. The earlier 90s kill is not reproduced with this config;
     evidence is committed at `c0056d1` in `reports/apex_600_repro/`.

## P1 — Close the data leads

4. **`assess_quality` window completeness.**
   - Reproduce an 8-bar frame for a 10-bar request; add an expected-rows/window
     parameter or equivalent; ensure a partial frame fails closed.
   - Acceptance: focused test, full suite, no silent partial frames.

5. **Monday-opened 1w series — DONE** (`b420636`).
   - The weekly grid now uses Monday 00:00 UTC; positive, negative, `load_range`,
     and `_count_for_range` regressions pass. Focused data suite 20/20; full
     suite 136/2.

## P2 — Execution semantics and evidence

6. **Rejected paper orders — DONE (`617612b`).**
   - Tombstone contract: rejected orders persist with status, reason, and
     timestamp; duplicate same-ID/same-payload is idempotent; a different
     payload is a conflict; restarts preserve the terminal outcome.
   - Ledger hardening: `record_fill` refuses a second or mismatched fill,
     `record_filled_order` validates before writing, and the legacy backfill
     runs only when the `status` column is absent.
   - Acceptance: duplicate IDs, rejections, restart, rollback, and ledger
     reconciliation pass; full suite 168/2.

7. **5000-bar 6-fold harness — DONE.**
   - run1/run2 COMPLETED; substantive comparison equal; raw differences only
     volatile metadata; evidence committed at `793dd00`.
   - Acceptance met. No running harness and no ongoing CPU/memory load.

## P3 — Research institution

8. **Experiment lifecycle/registry completeness** — hypotheses, configs,
   strategy/dataset versions, seeds, rejection reasons, replay.
9. **Monitoring/attribution/dashboard exploration** — traceable evidence, not
   only performance charts.
10. **Independent risk approval workflow** — separate from generation and
    backtesting; no self-approval.
11. **PBO not-evaluable governance (T4) — DONE (`8f99145`).** `pbo_status`
    exposes folds/min_folds/eligible/status/reason/warnings in the manifest
    and result; the statistical gate fails closed when PBO is not evaluable;
    rejection reasons name the condition. Acceptance met: 2/3-fold cycles
    fail closed with the specific reason; 174/2.
12. **Traceability/governance gaps T5-T9 and process/low items A5-A11.**
    Work from `AUDIT_FINDINGS.md`; prioritize T5 (parameter sensitivity),
    T6/T7 (per-hypothesis fold evidence and rejected hypotheses), and T8
    (atomic manifest completion). T5 and T6 are committed (`5dc46f1`/`7f2b63d`
    and `af6d396`/`0c721bf`); T7 fixes are applied on `APEX-t7` (rejected
    lifecycle/registry records, full coverage, reconciled counts, `sqlite3.Error`
    retention/warnings, mixed cycle, MT inversion fix, F1 candidate-level MT reason branch, and corrected docs) and are pending independent re-review. T8 fixes are applied on `APEX-t8` with 11 tests (full 189/2/189), independent review pending, and T8 must be rebased onto T7 after T7 commits. Acceptance:
    focused tests, full suite, docs.

## Update rule

After each verified cycle: update `PROJECT_STATE.md`, `VERIFICATION_REPORT.md`,
and `KNOWN_ISSUES.md`, then commit the docs with the code/test evidence. Do
not claim completion of a phase without its acceptance criteria.