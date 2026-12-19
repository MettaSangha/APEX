# PROJECT_STATE — APEX

Last updated: 2026-12-04 (Haiti Standard Time, UTC-05:00)
Repository: `C:/Users/metta/Desktop/APEX`
Branch: `fix/a3-order-lifecycle` (not merged to main)
Last verified commit: `617612b` — "Complete A3 order lifecycle and ledger hardening"
Prior verified: `721c3bd` (engine dedupe), `d92c92d` (order-ID fingerprint),
  `29b247d` (tournament validation gaps), `809ca10` (paper sell-fee sign),
  `793dd00` (larger 6-fold reproducibility), `b420636` (1w grid),
  `7a38aab` (harness), `bc74a0f` (1996 evidence), `f5c7f26` (load_range)

> **Historical snapshot — not current.** This file records the original
> `C:/Users/metta/Desktop/APEX` worktree at commit `617612b` (branch
> `fix/a3-order-lifecycle`). The cleanroom PR #5 is the current work; its
> verification is in `docs/CURRENT_PR5.md`, `docs/DEVELOPMENT_LEDGER.md`, and
> the PR #5 body. Historical counts such as 168/2 are not the current
> cleanroom result. Cleanroom PR #5 supersedes the assess_quality /
> `Panel.quality` entries below: `Panel.quality` now supports
> `expected_rows`/`expected_timeframe` (see `docs/CURRENT_PR5.md`).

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
- **Verification** — full suite: **168 passed, 2 skipped** (45.75s) at
  `617612b` (A3); earlier `721c3bd` was 146/2 (26.50s). Focused
  `tests/test_data.py`: 20 passed (4.78s). Earlier `b420636` (136/2),
  `f5c7f26` (132/2), and `bc74a0f` (132/2) remain valid for their commits.

## Active tasks

1. Review the completed audit findings (`AUDIT_FINDINGS.md`); A1/A2/A3/A4 and
   T1/T2/T3 are fixed. Track the open items, starting with T4.
2. assess_quality window-completeness lead closed (`114fac7`/`5f83b59`):
   optional `expected_rows` total-row contract, NumPy integers, trailing/
   multi-symbol/empty/non-DataFrame regressions; independent review approve
   with notes. Residual: count vs window identity; engine/backtest
   `Panel.quality()` window-blind by design.
3. **A3 order lifecycle — DONE (`617612b`).** Tombstone contract, legacy
   migration guard, ledger fill guards, and restart/conflict/rollback
   regressions pass; full suite 168/2. No remaining A3 action.
4. PBO not-evaluable governance (T4) — add the explicit config warning and
   rejection reason; 2/3-fold cycles must fail closed with a clear reason.
5. Traceability/governance gaps T5-T9 and the low/process items A5-A11.
6. The 5000-bar 6-fold harness is DONE: run1/run2 COMPLETED, substantive
   comparison equal, raw differences only volatile metadata; evidence
   committed at `793dd00`. The 600-bar repro remains at `c0056d1`.

## Blockers and open risks

- The audits are complete; findings are in `AUDIT_FINDINGS.md`. Fixed: A1,
  A2, A3, A4, T1, T2, T3. Open: T4 (PBO not-evaluable governance), T5-T9,
  and A5-A11.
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

Close T4 (PBO not-evaluable governance) and then T5 (parameter sensitivity);
A3 is done at `617612b` (168/2). The assess_quality window-completeness lead
is closed (`114fac7`/`5f83b59`) with the expected_rows total-row contract and
regressions; the count-vs-window-identity and engine/backtest `Panel.quality()`
window-blind residual is documented. The 1w grid, audit fixes, 600-bar repro,
and 5000-bar harness verification are complete. Separate security follow-up:
gateway child PYTHONPATH is rebuilt from trusted roots (inherited entries dropped; optional `trusted_pythonpath` for external commands), the default gateway command uses `-P`, and regression tests cover both; residual a custom `gateway_command` without `-P`, editable/zip installs, SSL_CERT_FILE trust-store, and parent-env trust (see `docs/security/gateway-hardening.md`).
