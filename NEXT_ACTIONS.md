# NEXT_ACTIONS — APEX

Priority order depends on the next verified gate. Each action needs a
reproduction/acceptance criterion and a commit only after evidence.

> **Historical snapshot — not current.** This file records the original
> `C:/Users/metta/Desktop/APEX` worktree at commit `617612b` (branch
> `fix/a3-order-lifecycle`). The cleanroom PR #5 is the current work; its
> verification is in `docs/CURRENT_PR5.md`, `docs/DEVELOPMENT_LEDGER.md`, and
> the PR #5 body. Historical counts such as 240/238 are not the current
> cleanroom result. Cleanroom PR #5 supersedes the assess_quality /
> `Panel.quality` entries below: `Panel.quality` now supports
> `expected_rows`/`expected_timeframe` (see `docs/CURRENT_PR5.md`).

## P0 — Audit evidence (completed; findings tracked)

1. **Architecture/risk/execution/API audit — COMPLETED.** Findings are in
   `AUDIT_FINDINGS.md`. A1/A2/A3/A4 are fixed; A5-A11 remain open. Read-only;
   no file modifications. A3 is at `617612b` (168/2).

2. **Tournament/strategy-evaluation audit — COMPLETED.** T1/T2/T3 are fixed;
   T4-T9 remain open. Read-only; no file modifications.

3. **Bounded tournament reproduction — DONE.**
   - 600 bars, 2 symbols, 1h, seed 20261204, folds 2, `min_test_bars=100`,
     `embargo=24`, `bootstrap_n=100`, cost stress 2.0: rc 0, 27.31s,
     status `COMPLETED`, no coverage rejections, all six candidates
     `REJECTED`.
   - Acceptance met. The earlier 90s kill is not reproduced with this config;
     evidence is committed at `c0056d1` in `reports/apex_600_repro/`.

## P1 — Close the data leads

4. **`assess_quality` window completeness — DONE** (`114fac7` fix, `5f83b59`
   hardening).
   - `assess_quality` accepts an optional `expected_rows` total-row contract
     (NumPy integers included); partial/trailing/extra frames fail closed;
     bool/non-integral/negative values fail closed.
   - Regressions: `test_assess_quality_fails_closed_on_partial_window`,
     `test_assess_quality_expected_rows_contract_edges`; module 17/17; full
     suite 240 collected / 2 skipped / 238 passed.
   - Residual: the check is a row count, not a window identity; a same-length
     wrong window can pass. The engine/backtest `Panel.quality()` remains
     window-blind by design (pre-existing; `build_panel` refuses silent drops).
   - Independent review: approve with notes; no blocking change.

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
11. **PBO not-evaluable governance (T4).** Add an explicit config warning when
    `folds < 4` or `folds < min_folds`, and a rejection reason that says PBO
    is not evaluable. Acceptance: 2/3-fold cycles fail closed with the
    specific reason; no false promotion.
12. **Traceability/governance gaps T5-T9 and process/low items A5-A11.**
    Work from `AUDIT_FINDINGS.md`; prioritize T5 (parameter sensitivity),
    T6/T7 (per-hypothesis fold evidence and rejected hypotheses), and T8
    (atomic manifest completion). Acceptance: focused tests, full suite, docs.

## Update rule

After each verified cycle: update `PROJECT_STATE.md`, `VERIFICATION_REPORT.md`,
and `KNOWN_ISSUES.md`, then commit the docs with the code/test evidence. Do
not claim completion of a phase without its acceptance criteria.