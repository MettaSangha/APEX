# NEXT_ACTIONS — APEX

Priority order depends on the next verified gate. Each action needs a
reproduction/acceptance criterion and a commit only after evidence.

## P0 — Finish the audit evidence

1. **Architecture/risk/execution/API audit** (read-only sandbox, hard timeout).
   - Scope: `src/apex/api.py`, `paper/*`, `risk_engine.py`, `config.py`,
     `safety.py`, `registry.py`, config/README/baseline audit.
   - Acceptance: file/line findings, severity, reproduction command; no
     modifications; full suite green.
   - Known lead: rejected paper orders remain in the ledger without fills.

2. **Tournament/strategy-evaluation audit** (read-only, bounded).
   - Scope: `pipeline.py`, `research.py`, `stats.py`, fold coverage,
     candidate lifecycle, DSR/PBO/multiple-testing inputs.
   - Acceptance: final findings and the 2-fold/600-bar repro result.

3. **Bounded tournament reproduction.**
   - Run a 600-bar/2-fold cycle with a hard timeout and faulthandler stack
     capture; compare with the completed 900-bar 1996 reproduction.
   - Acceptance: recorded runtime and either a clean completion or a stack
     identifying the stall.

## P1 — Close the data leads

4. **`assess_quality` window completeness.**
   - Reproduce an 8-bar frame for a 10-bar request; add an expected-rows/window
     parameter or equivalent; ensure a partial frame fails closed.
   - Acceptance: focused test, full suite, no silent partial frames.

5. **Monday-opened 1w series.**
   - Reproduce the reported `ensure_bars`/`ensure_complete` rejection; decide
     whether it is a grid-timezone bug or a legitimate rejection.
   - Acceptance: a valid Monday 1w series passes with an explicit explanation,
     or is rejected with a precise reason and a test.

## P2 — Execution semantics

6. **Rejected paper orders.**
   - Decide tombstone/status/purge semantics; add a ledger reconciliation test.
   - Acceptance: duplicate IDs, rejections, partial fills, and restarts
     reconcile; no silent cash/position changes.

7. **Diagnostics cleanup (done).** The larger-evidence diagnostic and script were quarantined on 2026-12-04. Keep new diagnostics out of tracked source; if new evidence is needed, commit only the summary/manifests or store raw artifacts separately.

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