# PROJECT_STATE — APEX

Last updated: 2026-12-04 (Haiti Standard Time, UTC-05:00)
Repository: `C:/Users/metta/Desktop/APEX`
Branch: `main`
Last verified commit: `b420636` — “Align weekly grid with Monday-opened Binance candles”
Prior verified: `7a38aab` (harness), `3d89cbf` (docs), `bc74a0f` (1996 evidence), `f5c7f26` (load_range)

## Current phase

Foundational hardening and evidence collection. APEX is a local, paper-trading-only
quantitative research harness with data ingestion, panel quality gates, a
tournament/research cycle, backtesting, statistical validation, paper execution,
a registry, and a read-only API. It is not yet a fully autonomous research
institution: continuous research scheduling, monitoring, attribution, dashboard
exploration, and independent risk approval workflows are not complete.

The repository is explicitly paper-only. There are no live order paths, no
capital allocation, and no verified performance claims.

## Completed deliverables

- **Data foundation** — Binance.US public adapter, local SQLite bar store,
  complete-range fetch/verification, and fail-closed local range reads.
  `f5c7f26` makes `load_range` reject a gapped or partial frame instead of
  returning it silently. `b420636` aligns the 1w grid to Binance's
  Monday-opened weekly candles via a shared `first_grid_bar` anchor and adds
  positive/negative/load/count regressions.
- **Backtest** — next-open execution, explicit cost/side accounting, fold-window
  evidence, and the exit-cost side regression.
- **Paper execution** — order-ID idempotency, ledger accounting, and a
  read-only API/dashboard surface.
- **Tournament** — `run_cycle`, `make_folds`, candidate lifecycle/rejection
  reasons, fold coverage, and a committed 1996 evidence bundle.
- **Verification** — full suite: **136 passed, 2 skipped** (38.87s) at
  `b420636`; focused `tests/test_data.py`: **20 passed** (4.78s). Earlier
  `f5c7f26` (132/2) and `bc74a0f` (132/2) runs remain valid for their commits.

## Active tasks

1. Review the two dispatched read-only architecture/risk/API and
   tournament/strategy audits (results pending) and verify any findings.
2. Close the `assess_quality` window-completeness lead.
3. Bounded 600-bar/2-fold tournament repro — DONE (27.31s, `COMPLETED`, all
   candidates `REJECTED`; evidence `c0056d1`); the earlier 90s kill was not
   reproduced.
4. Monitor the 5000-bar 6-fold determinism harness (PID 23064): run1 is
   COMPLETED at 21:19:49Z; run2 is RUNNING and no comparison exists. It is
   slowing full-suite runs; decide whether to let it finish or stop/restart.
5. Keep diagnostics clean and preserve locked evidence while the harness runs.

## Blockers and open risks

- The architecture/risk/API and tournament/strategy audits are in progress
  (two read-only agents dispatched); their results are pending, so no final
  audit reports exist yet.
- The 2-fold/600-bar stall is not reproduced in a bounded 27.31s run; the
  900-bar 1996 reproduction also completed with all candidates rejected. The
  earlier 90s kill may have been a different config or resource contention.
- The `assess_quality` window-blindness is an open lead. The 1w Monday-open
  rejection is fixed and covered by `b420636`.
- The 5000-bar 6-fold determinism harness is still RUNNING: run1 COMPLETED at
  21:19:49Z, run2 RUNNING, no comparison. It consumes CPU/memory and is
  slowing test runs. It is a background diagnostic, not a correctness blocker.
- The 1996 evidence commit is intentionally evidence-heavy (manifests,
  candidates, SQLite, and a `SUMMARY.md`); raw artifacts are retained for
  reproducibility. If repository size becomes a concern, split raw evidence
  out of tracked history.
- The §182 HARD HOLD remains active for SoloEmpire commercial/financial
  actions. No such action was taken.

## Next highest-priority action

Review the dispatched read-only audit results, verify any findings, and close
the `assess_quality` window-completeness lead. The 1w Monday-grid fix and the
bounded 600-bar/2-fold tournament repro are complete; the harness decision
and the audit findings remain.