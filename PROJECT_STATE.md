# PROJECT_STATE — APEX

Last updated: 2026-12-04 (Haiti Standard Time, UTC-05:00)
Repository: `C:/Users/metta/Desktop/APEX`
Branch: `main`
Last verified commit: `721c3bd` — “Deduplicate paper engine result rows”
Prior verified: `d92c92d` (order-ID fingerprint), `29b247d` (tournament
  validation gaps), `809ca10` (paper sell-fee sign), `793dd00` (larger 6-fold
  reproducibility), `b420636` (1w grid), `7a38aab` (harness), `bc74a0f`
  (1996 evidence), `f5c7f26` (load_range)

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
- **Verification** — full suite: **146 passed, 2 skipped** (26.50s) at
  `721c3bd`; focused `tests/test_data.py`: **20 passed** (4.78s). Earlier
  `b420636` (136/2), `f5c7f26` (132/2), and `bc74a0f` (132/2) remain valid
  for their commits.

## Active tasks

1. Review the completed audit findings (`AUDIT_FINDINGS.md`); A1/A2/A4 and
   T1/T2/T3 are fixed. Track the open items, starting with A3 and T4.
2. Close the `assess_quality` window-completeness lead.
3. Rejected paper-order status (A3) — decide tombstone/status/purge semantics
   and add a reconciliation test.
4. PBO not-evaluable governance (T4) — add the explicit config warning and
   rejection reason; 2/3-fold cycles must fail closed with a clear reason.
5. Traceability/governance gaps T5-T9 and the low/process items A5-A11.
6. The 5000-bar 6-fold harness is DONE: run1/run2 COMPLETED, substantive
   comparison equal, raw differences only volatile metadata; evidence
   committed at `793dd00`. The 600-bar repro remains at `c0056d1`.

## Blockers and open risks

- The audits are complete; findings are in `AUDIT_FINDINGS.md`. Fixed: A1,
  A2, A4, T1, T2, T3. Open: A3 (rejected order status), T4 (PBO
  not-evaluable governance), T5-T9, and A5-A11.
- The 2-fold/600-bar stall is not reproduced in a bounded 27.31s run; the
  900-bar 1996 reproduction also completed with all candidates rejected. The
  earlier 90s kill may have been a different config or resource contention.
- The `assess_quality` window-blindness is an open lead. The 1w Monday-open
  rejection is fixed and covered by `b420636`.
- The 5000-bar 6-fold determinism harness is DONE: run1/run2 COMPLETED,
  substantive comparison equal, raw differences only volatile metadata;
  evidence committed at `793dd00`. It is no longer consuming CPU.
- The 1996 evidence commit is intentionally evidence-heavy (manifests,
  candidates, SQLite, and a `SUMMARY.md`); raw artifacts are retained for
  reproducibility. If repository size becomes a concern, split raw evidence
  out of tracked history.
- The §182 HARD HOLD remains active for SoloEmpire commercial/financial
  actions. No such action was taken.

## Next highest-priority action

Close the rejected-paper-order contract (A3) and add the PBO-not-evaluable
warning/reason (T4), then track T5-T9 and A5-A11. The
`assess_quality` window-completeness lead remains. The 1w grid, audit fixes,
600-bar repro, and 5000-bar harness verification are complete.