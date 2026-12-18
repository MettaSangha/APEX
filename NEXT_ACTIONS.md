# NEXT_ACTIONS — APEX

Priority order depends on the next verified gate. Each action needs a
reproduction/acceptance criterion and a commit only after evidence.

## P0 — Audit evidence (completed; findings tracked)

1. **Architecture/risk/execution/API audit — COMPLETED.** Findings are in
   `AUDIT_FINDINGS.md`. A1/A2/A3/A4 fixed; Wave 0 (2026-12-18) closed A6
   and A10. Still open: A5, A7, A8, A9, A11. A3 is at `617612b` (168/2,
   historical; current suite 272/2 at `fdf1819`).

2. **Tournament/strategy-evaluation audit — COMPLETED.** T1/T2/T3 fixed;
   Wave 0 closed T4/T5/T6/T7/T8/T9 with independent adversarial review.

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
11. **PBO not-evaluable governance (T4) — DONE** (`7d2ecce`, `fdf1819`).
    Cycle-level PBO, null when unevaluable, `min_folds` validated,
    cycle-start warning; review ACCEPT.
12. **Traceability/governance gaps T5-T9 — DONE** (Wave 0, see
    `AUDIT_FINDINGS.md`). Remaining process/low items: A5 (exposure caps),
    A7 (ledger schema uniqueness), A8 (dead `action` branch), A9
    (read-only API state creation), A11 (API exposure). Acceptance for each:
    reproduction, focused tests, full suite, independent adversarial
    review, docs. No threshold changes without separate authorization.

## Update rule

After each verified cycle: update `PROJECT_STATE.md`, `VERIFICATION_REPORT.md`,
and `KNOWN_ISSUES.md`, then commit the docs with the code/test evidence. Do
not claim completion of a phase without its acceptance criteria.