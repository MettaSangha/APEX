# PROJECT_STATE — APEX

Last updated: 2026-12-04 (Haiti Standard Time, UTC-05:00)
Repository: `C:/Users/metta/Desktop/APEX`
Branch: `main`
Last verified commit: `bc74a0f` — “Add verified 1996 anomaly evidence and reproduction harness”
Prior verified commit: `f5c7f26` — “Fail closed on incomplete local data ranges”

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
  returning it silently.
- **Backtest** — next-open execution, explicit cost/side accounting, fold-window
  evidence, and the exit-cost side regression.
- **Paper execution** — order-ID idempotency, ledger accounting, and a
  read-only API/dashboard surface.
- **Tournament** — `run_cycle`, `make_folds`, candidate lifecycle/rejection
  reasons, fold coverage, and a committed 1996 evidence bundle.
- **Verification** — full suite: **132 passed, 2 skipped** at `f5c7f26`
  (25.08s) and at `bc74a0f` (28.71s); the evidence commit adds no source
  changes.

## Active tasks

1. Complete the architecture, risk, execution, and API audit.
2. Complete the tournament/strategy-evaluation audit.
3. Investigate the data 1w Monday-open rejection and `assess_quality`
   window-completeness gap.
4. Reproduce the suspected 2-fold/600-bar tournament stall with a bounded
   timeout and stack capture.
5. Clean untracked diagnostics and keep the working tree source-clean.

## Blockers and open risks

- The architecture and tournament audits were interrupted by background
  activity; no final audit reports exist.
- The 2-fold/600-bar stall is unconfirmed. The 900-bar 1996 reproduction
  completed with all candidates rejected.
- The data 1w Monday-open rejection and `assess_quality` window-blindness are
  audit-reported leads, not independently reproduced fixes.
- The 1996 evidence commit is intentionally evidence-heavy (manifests,
  candidates, SQLite, and a `SUMMARY.md`); raw artifacts are retained for
  reproducibility. If repository size becomes a concern, split raw evidence
  out of tracked history.
- The §182 HARD HOLD remains active for SoloEmpire commercial/financial
  actions. No such action was taken.

## Next highest-priority action

Complete the architecture/risk/API audit using a read-only sandbox and a hard
timeout, then run a bounded tournament reproduction. The documentation set is
the current cycle’s deliverable; the next implementation priority is the
data-completeness follow-up only after the audit confirms the defect.