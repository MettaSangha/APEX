# IMPLEMENTATION_PLAN — APEX

Dependency-aware progression. Each phase must end with tests, an independent
check, and a commit only after evidence. Do not weaken thresholds to produce
passing results.

## Phase 0 — Foundation and evidence (current)

- Inspect repository state, tests, and persistent docs.
- Confirm the actual data/completeness behavior before changing it.
- Fix one verified defect per commit.
- Evidence: full suite, focused regression, reproduction command, commit hash.

Status: data fail-closed fix `f5c7f26` complete; 1996 evidence bundle
`bc74a0f` committed; 132 passed / 2 skipped.

Exit criteria: source clean apart from the intended change; focused and full
suites green; evidence recorded; no unverified claim.

## Phase 1 — Data integrity hardening

Dependencies: Phase 0.

- Reproduce the reported `assess_quality` window-blindness with a focused test.
- Investigate the valid Monday-opened 1w rejection in `ensure_bars`/
  `ensure_complete`; distinguish a grid-timezone issue from a real data gap.
- Add fail-closed coverage for partial/gapped ranges on both the read and fetch
  paths.
- Acceptance: a gapped 9-of-10 range raises; a valid 1w Monday series either
  passes with an explicit explanation or is rejected with a precise reason;
  no silent partial frames.

## Phase 2 — Research lifecycle and registry

Dependencies: Phase 1.

- Complete experiment registration, hypothesis records, strategy versions,
  dataset versions, and rejection reasons.
- Ensure every candidate has a reproducible manifest, code/commit reference,
  seed, and dataset provenance.
- Add scheduling/checkpoint/recovery primitives only after the core lifecycle is
  verified.
- Acceptance: an experiment can be replayed from its recorded inputs; negative
  results are retained; no self-approval path exists.

## Phase 3 — Validation and adversarial review

Dependencies: Phase 2.

- Complete the architecture/risk/API and tournament/strategy audits with
  read-only enforcement and hard timeouts.
- Verify fold coverage, embargo/final-fold handling, DSR/PBO/multiple-testing
  inputs, and parameter sensitivity.
- Add independent adversarial tests for leakage, look-ahead, survivorship, and
  selection bias.
- Acceptance: findings have file/line and reproduction commands; no candidate
  is promoted without evidence; audit results are recorded in
  `KNOWN_ISSUES.md`/`VERIFICATION_REPORT.md`.

## Phase 4 — Risk, portfolio, and paper execution

Dependencies: Phase 3.

- Independent risk authority: sizing, exposure, concentration, drawdown,
  correlation, liquidity, stress, suspension/kill switches.
- Paper order lifecycle: partial fills, cancellations, rejection/cancellation
  semantics, ledger reconciliation, recovery.
- Paper order-ID idempotency is fixed; define whether rejected orders are
  tombstones, purged, or retained with an explicit status.
- Acceptance: ledger invariants hold under duplicate IDs, partial fills,
  rejections, and restarts; cash/position/equity reconcile.

## Phase 5 — Operations and autonomy

Dependencies: Phases 1–4.

- Monitoring, alerts, performance attribution, dashboard exploration,
  experiment budgets, retries, and recovery.
- Continuous research scheduling with explicit budgets and human/risk gates.
- Dashboard exposes traceable evidence, not only performance charts.
- Acceptance: a scheduled cycle can run, checkpoint, recover, and report
  negative results; no unauthorized order or capital path exists.

## Current next actions

1. Finish the architecture/risk/API and tournament audits (Phase 3, read-only).
2. Resolve the data 1w and `assess_quality` leads (Phase 1).
3. Run the bounded tournament reproduction (Phase 3).
4. Define paper rejection semantics (Phase 4).
5. Update these docs after each verified cycle.