# NEXT_ACTIONS — APEX

Priority order depends on the next verified gate. Each action needs a
reproduction/acceptance criterion and a commit only after evidence.

## P0 — Audit evidence

1. **Architecture/risk/execution/API audit — IN PROGRESS** (read-only agent
   `sa-0-c6c7f9b1`; results pending).
   - Scope: `src/apex/api.py`, `paper/*`, `risk_engine.py`, `config.py`,
     `safety.py`, `registry.py`, config/README/baseline audit.
   - Acceptance: final file/line findings, severity, reproduction; no
     modifications; full suite green.
   - Known lead: rejected paper orders remain in the ledger without fills.

2. **Tournament/strategy-evaluation audit — IN PROGRESS** (read-only agent
   `sa-1-11e0024d`; results pending).
   - Scope: `pipeline.py`, `research.py`, `stats.py`, fold coverage,
     candidate lifecycle, DSR/PBO/multiple-testing inputs.
   - Acceptance: final findings and the 2-fold/600-bar repro result.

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

6. **Rejected paper orders.**
   - Decide tombstone/status/purge semantics; add a ledger reconciliation test.
   - Acceptance: duplicate IDs, rejections, partial fills, and restarts
     reconcile; no silent cash/position changes.

7. **Harness/evidence decision.**
   - PID 23064 is still RUNNING: run1 COMPLETED at 21:19:49Z, run2 RUNNING,
     no comparison. Preserve the locked evidence and decide whether to let it
     finish or stop/restart it.
   - Acceptance: recorded comparison/result or a clean stop with the partial
     evidence preserved; no deletion of locked files.

## P3 — Research institution

8. **Experiment lifecycle/registry completeness** — hypotheses, configs,
   strategy/dataset versions, seeds, rejection reasons, replay.
9. **Monitoring/attribution/dashboard exploration** — traceable evidence, not
   only performance charts.
10. **Independent risk approval workflow** — separate from generation and
    backtesting; no self-approval.

## Update rule

After each verified cycle: update `PROJECT_STATE.md`, `VERIFICATION_REPORT.md`,
and `KNOWN_ISSUES.md`, then commit the docs with the code/test evidence. Do
not claim completion of a phase without its acceptance criteria.