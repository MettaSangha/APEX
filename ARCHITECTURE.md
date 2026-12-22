# ARCHITECTURE — APEX

APEX is a local, paper-trading-only research harness for Binance.US spot public
data. It is organized as a sequence of stage-owned modules with explicit
input/output contracts. The goal is a full research lifecycle; the current
implementation covers the core research, validation, paper-execution, registry,
and API stages, with operations and monitoring still maturing.

## Core boundaries

- **Market/exchange:** Binance.US spot only; public market data only.
- **Execution:** paper trading only. No live order path, no credential fields,
  no capital allocation.
- **Research vs approval:** validation and risk review are separate stages
  with explicit rejection reasons. Promotion requires evidence-linked
  validation and distinct approver/recorder/validator names; these are
  attested strings, not authenticated humans (attestation is not
  authentication), and no independent risk-approval workflow exists yet.
- **Data:** point-in-time, timestamp-normalized, duplicate/missing-aware; local
  SQLite store plus a public Binance.US adapter.
- **Reproducibility:** registry records code/version, config, dataset
  provenance, seeds, and attempt IDs.

## Component map

### Data

- `src/apex/data/adapter.py` — public Binance.US client, normalization,
  pagination, duplicate/conflict rejection, retry classification.
- `src/apex/data/store.py` — `LocalDataStore` (SQLite), UTC integer
  millisecond timestamps, half-open ranges, completeness checks, and a
  Monday-opened anchor for 1w weekly grids.
- `src/apex/data/pipeline.py` — `ensure_bars` (fetch/write/verify) and
  `load_range` (fail-closed local read). `load_range` now rejects gaps or
  partial grids instead of returning them silently.
- `src/apex/data/synthetic.py`, `timeframes.py` — synthetic bars and timeframe
  normalization for tests and local experiments.

### Backtest and portfolio

- `src/apex/backtest/panel.py` — panel construction, `DataQuality`, provenance
  and fold evidence. `PanelView` (APEX-003) carries copied bars through the
  current bar only, with no reference to the full panel: future bars are
  unreachable through the strategy interface.
- `src/apex/backtest/engine.py` — next-open execution, weights/risk constraints,
  cost/ledger accounting, equity curve.
- `src/apex/backtest/metrics.py`, `costs.py`, `signals.py` — returns/metrics,
  explicit cost model, strategy primitives.
- `src/apex/portfolio/` — constraints and cost-aware rebalancing.

### Research and tournament

- `src/apex/tournament/research.py` — hypotheses/variants, `make_folds`,
  per-fold metrics, return derivation.
- `src/apex/tournament/pipeline.py` — `run_cycle`, two-pass cycle: pass 1
  per-hypothesis evidence or tombstone candidates for coverage failures;
  pass 2 cycle-level PBO (complete-coverage family, identical result for
  every candidate), BLP DSR from measured cross-trial variance, Student-t
  multiple testing over the complete attempted family. Atomic completion
  (evidence durable first, COMPLETED manifest last) and verified resume.
  T6 fold evidence: `candidate_fold_results` and `variant_fold_results`
  (including invalid rows with errors) in manifest and evidence JSONL.
- `src/apex/tournament/stats.py` — bootstrap, BLP DSR, PBO (ties count half;
  non-finite/ragged input unevaluable), Student-t multiple testing.
  Unevaluable statistics are `null`, never floats that read as passes.

### Paper execution and risk

- `src/apex/paper/broker.py` — deterministic paper broker; order IDs are
  idempotent; a re-submission of a filled order returns the original fill.
  The public API has no reference-price parameter (APEX-003): execution
  prices come from the configured price source or, in the engine, bar data.
- `src/apex/paper/ledger.py` — append-only SQLite orders/fills, cash, positions.
- `src/apex/paper/engine.py` — event-driven paper engine; ledger reconciliation.
  Decisions on bar *t* fill at bar *t+1*'s open; final-bar orders expire
  unfilled. Strategies get an immutable `PaperContext` snapshot, never the
  broker. Pre-APEX-003 paper results (same-bar fills) are not comparable.
- `src/apex/risk_engine.py` — tail/exposure/correlation/regime analytics.
- `src/apex/validation.py` — validation contracts/results.

### Governance and API

- `src/apex/registry.py` — append-only experiment/run registry;
  evidence-linked promotion gate with separation of duties over attested
  identities; `best_run` never returns REJECTED/FAILED runs unless
  explicitly requested.
- `src/apex/api.py` — local API and embedded dashboard; no order creation.
  GETs open the registry read-only (missing registry creates nothing);
  loopback bind by default, `--allow-remote` opt-in for non-loopback, with
  Host/Origin/Content-Type containment. No authentication: the bound
  interface and local processes are trusted.
- `src/apex/config.py`, `src/apex/safety.py` — strict fail-closed config
  validation at load and construction, credential scanning,
  Binance.US/paper assertions. Enforcement is against malformed files and
  ordinary construction; it is not an in-process security boundary.
- `src/apex/cli.py` — paper-only command surface.

## Data and execution flow

1. Public Binance.US bars are normalized and upserted with provenance.
2. `ensure_bars` verifies the complete regular grid for the requested range;
   `load_range` now applies the same completeness check on the read path.
3. The tournament builds embargoed walk-forward folds and runs variants.
4. Backtests and paper execution use next-open fills, explicit costs, and
   recorded returns; strategy information boundaries are enforced by
   construction (`PanelView`, `PaperContext`), not by convention.
5. Statistical and adversarial gates produce candidate lifecycle/rejection
   evidence, including tombstones for coverage-rejected hypotheses.
   Promotion is a separate explicit, evidence-linked action; no candidate
   advances automatically.
6. Paper execution writes to the append-only ledger (unique fill per order,
   reconciliation via `PaperLedger.reconcile()`); the API serves local state
   read-only.

## Current maturity

The core research and paper-execution paths are implemented. (Historical:
273 passing tests, 2 skipped, at the Wave 0 commit `fdf1819`.) Wave 0
hardening (A10, A6, T5, T8, T4/T7/T9/T6) is closed with independent
adversarial ACCEPT verdicts; Wave 1 (APEX-002 lifecycle binding, APEX-003
information isolation) and Wave 2 (A5, A7, A8, A9, A11 closed locally with
residuals in `KNOWN_ISSUES.md`) are integrated locally at `8ae38f3`
(**unpublished, not on origin; GitHub Actions has not run**). Gate 3
(2026-12-21) ran the complete combined suite locally at that commit:
**3,002 passed, 2 skipped** on both Python 3.12.3 (47m08s) and Python
3.11.18 (47m20s) — local results, not CI results; counts are pytest
progress-marker tallies, as the evidence logs contain no pytest summary
line. Gate 4 (2026-12-21), an independent adversarial review of the merged
tree, returned **CONDITIONAL PASS** (no merge-introduced contract break or
critical bypass), conditional on a CI timeout decision, this
documentation update, and fix-or-waive decisions on pre-existing Medium
findings. Two Gate 4 Medium code findings (Series price source ignoring
the requested symbol; `PaperEngine` flags silently ignored with a supplied
broker) are fixed in the Gate-4 remediation, pending verification by the
final complete suites on both Pythons at the final HEAD (see
`CHANGELOG.md`; no final count claimed until verified);
interaction-seam coverage (D5) is fixed on the unpublished
`apex/d5-seam-coverage` branch, blank-source `load_panel` handling
(C-F1) on the unpublished `apex/cf1-blank-source` branch, and
substantive resume-bundle verification (C-F3) on the unpublished
`apex/cf3-resume-bundle` branch (internal consistency, not
authenticity); D1 (CI timeout) staged remediation is implemented
locally on the unpublished `apex/d1-ci-timeout` branch (see
`KNOWN_ISSUES.md`). The CI workflow's previous 45-minute timeout was a
whole-job budget that the locally measured suite alone (47m08s /
47m20s) already exceeds, with `tests/test_lifecycle_binding.py` at
2,483 of 3,191 items (77.8%); the branch raises the interim ceiling to
90 minutes, runs a fixed 4 pytest-xdist workers (`--dist worksteal`),
and reports `--durations=50` non-gating. CI hardware may differ, so
remote CI is unverified until Gate 5 is separately authorized and
executed and D1 is not closed; re-tighten after at least 3 consecutive
green CI runs per Python leg with whole-job duration <= ~70% of the
timeout. Tests are never weakened to fit a timeout. APEX is not
profitability-validated and not live-trading-ready, and Gate 3/Gate 4
results are not evidence of a tradable edge. The full autonomous institution is not yet built: continuous
scheduling, monitoring, performance attribution, dashboard exploration,
independent risk approval workflows, and production recovery need work. The
documentation set (`PROJECT_STATE.md`, `IMPLEMENTATION_PLAN.md`,
`KNOWN_ISSUES.md`, `VERIFICATION_REPORT.md`, `NEXT_ACTIONS.md`) is the current
authoritative state.
## Statistical limitations

- DSR and PBO are screening statistics, not proof of edge or profitability.
- Variants are correlated; the effective number of independent trials is
  unknown and `n_trials=19` is a declared convention.
- Candidate OOS returns are a walk-forward-selected composite, not a single
  Bailey–López de Prado trial; iid/independent-trials assumptions are
  approximations.
- PBO (CSCV) uses per-fold annualized Sharpes of unequal fold lengths.
- Survivorship/missingness from incomplete variants is recorded with
  errors and tombstones, not calibrated or corrected.
- Evidence verification establishes internal consistency, not authenticity;
  registry identities are attested strings, not authenticated humans.
- Thresholds are pre-declared and were not tuned against evaluation data.
