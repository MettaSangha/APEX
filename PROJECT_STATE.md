# PROJECT_STATE — APEX

Last updated: 2026-12-18
Branch: `main`
Last verified commit: `fdf1819` — "fix(tournament): two-pass cycle
statistics, tombstones, fold evidence (T4/T7/T6)". Full suite at
`fdf1819`: **273 passed, 2 skipped**. Wave 0 hardening (A10, A6, T5, T8,
T4/T7/T9/T6) is closed with independent adversarial ACCEPT verdicts; see
`AUDIT_FINDINGS.md`. Still open: A5, A7, A8, A9, A11.

Historical record (2026-12-04, preserved): branch `fix/a3-order-lifecycle`,
last verified commit then `617612b` — "Complete A3 order lifecycle and
ledger hardening", full suite 168/2 at that commit.
Prior verified: `721c3bd` (engine dedupe), `d92c92d` (order-ID fingerprint),
  `29b247d` (tournament validation gaps), `809ca10` (paper sell-fee sign),
  `793dd00` (larger 6-fold reproducibility), `b420636` (1w grid),
  `7a38aab` (harness), `bc74a0f` (1996 evidence), `f5c7f26` (load_range)

## Current phase

Foundational hardening and evidence collection. APEX is a local, paper-trading-only
quantitative research harness with data ingestion, panel quality gates, a
tournament/research cycle, backtesting, statistical validation, paper execution,
a registry, and a local API (A9/A11 open: not yet read-only in effect; do not expose beyond loopback). It is not yet a fully autonomous research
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
  local API/dashboard surface (A9/A11 open: not yet read-only in effect).
- **Tournament** — `run_cycle`, `make_folds`, candidate lifecycle/rejection
  reasons, fold coverage, and a committed 1996 evidence bundle.
- **Verification** — current full suite: **273 passed, 2 skipped** at
  `fdf1819`. Historical results, valid for their commits: **168 passed, 2
  skipped** (45.75s) at `617612b` (A3); `721c3bd` 146/2 (26.50s); focused
  `tests/test_data.py` 20 passed (4.78s); `b420636` 136/2, `f5c7f26`
  132/2, `bc74a0f` 132/2.

## Active tasks

1. Wave 0 closed A6, A10, T4-T9 (see `AUDIT_FINDINGS.md`). Open items:
   A5, A7, A8, A9, A11.
2. Close the `assess_quality` window-completeness lead.
3. **A3 order lifecycle — DONE (`617612b`).** Tombstone contract, legacy
   migration guard, ledger fill guards, and restart/conflict/rollback
   regressions pass; full suite 168/2. No remaining A3 action.
4. PBO not-evaluable governance (T4) — DONE in Wave 0 (`7d2ecce`,
   `fdf1819`): cycle-level PBO, null when unevaluable, validated
   `min_folds`, cycle-start warning.
5. Remaining low/process items A5, A7, A8, A9, A11 (see
   `AUDIT_FINDINGS.md`).
6. The 5000-bar 6-fold harness is DONE: run1/run2 COMPLETED, substantive
   comparison equal, raw differences only volatile metadata; evidence
   committed at `793dd00`. The 600-bar repro remains at `c0056d1`.

## Blockers and open risks

- The audits are complete; findings are in `AUDIT_FINDINGS.md`. Fixed: A1,
  A2, A3, A4, A6, A10, T1-T9. Open: A5, A7, A8, A9, A11.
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
- APEX is paper-only, not profitability-validated, and not
  live-trading-ready. No live or capital action is authorized.

## Next highest-priority action

Wave 0 is closed at `fdf1819` (273/2). Next engineering items are the open
findings A5, A7, A8, A9, A11, each requiring reproduction, regression tests,
full suite, and independent adversarial review. The `assess_quality`
window-completeness lead remains. Historical verification (A3 at `617612b`,
168/2; 600-bar repro; 5000-bar harness) is preserved above as dated record.