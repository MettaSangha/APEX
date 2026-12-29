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
- **Research vs approval:** no strategy may approve itself. Validation and risk
  review are separate stages with explicit rejection reasons.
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
  and fold evidence.
- `src/apex/backtest/engine.py` — next-open execution through one atomic net
  order per bar (`CostModel.execute` -> `FillPlan`), volume-based participation,
  deferral of capped/unfillable orders, weights/risk constraints, cost/ledger
  accounting, equity curve, and residual-exposure reporting at liquidation.
- `src/apex/backtest/metrics.py`, `costs.py`, `signals.py` — returns/metrics,
  explicit cost model, strategy primitives.
- `src/apex/portfolio/` — constraints and cost-aware rebalancing.

### Research and tournament

- `src/apex/tournament/research.py` — hypotheses/variants, `make_folds`,
  per-fold metrics, return derivation.
- `src/apex/tournament/pipeline.py` — `run_cycle`, fold construction, candidate
  assembly, coverage/rejection reasons, multiple-testing and risk gates.
- `src/apex/tournament/stats.py` — bootstrap, DSR/PBO/multiple-testing inputs
  and limits used by the tournament.

### Proof and cost sensitivity

- `src/apex/proof/preregistration.py` — frozen pre-registration loader/validator:
  data SHA-256, row counts, symbol set, per-symbol bars, panel fingerprint,
  contiguous fold grid, and acceptance-criteria coverage. Refuses synthetic data
  as market evidence and fails closed on any mismatch.
- `src/apex/proof/acceptance.py` — manifest evaluator bound to the frozen
  fingerprint/fold grid; a missing or mismatched binding is FAIL, and a candidate
  is admissible only when every criterion passes. It never lowers a threshold.
- `scripts/run_economic_proof.py` — runs the frozen study, writes the manifest,
  acceptance report, and a content-addressed bundle; pins this checkout's source
  tree and refuses a stale editable install.
- `scripts/run_cost_sensitivity.py` — reruns the same frozen study under
  alternative cost presets with isolated outputs/registries/bundles; it does not
  modify or re-threshold the base pre-registration.

### Paper execution and risk

- `src/apex/paper/broker.py` — deterministic paper broker; order IDs are
  idempotent; a re-submission of a filled order returns the original fill.
- `src/apex/paper/ledger.py` — append-only SQLite orders/fills, cash, positions.
- `src/apex/paper/engine.py` — event-driven paper engine; ledger reconciliation.
- `src/apex/risk_engine.py` — tail/exposure/correlation/regime analytics.
- `src/apex/validation.py` — validation contracts/results.

### Governance and API

- `src/apex/registry.py` — append-only experiment/run registry.
- `src/apex/api.py` — local read-only API and embedded dashboard; no order
  creation.
- `src/apex/config.py`, `src/apex/safety.py` — fail-closed config validation,
  credential scanning, Binance.US/paper assertions.
- `src/apex/cli.py` — paper-only command surface.

## Data and execution flow

1. Public Binance.US bars are normalized and upserted with provenance.
2. `ensure_bars` verifies the complete regular grid for the requested range;
   `load_range` now applies the same completeness check on the read path.
3. The tournament builds embargoed walk-forward folds and runs variants.
4. Backtests use next-open fills, explicit costs, and recorded returns.
5. Statistical and adversarial gates produce candidate lifecycle/rejection
   evidence; only an independent risk path may advance a candidate.
6. Paper execution writes to the append-only ledger; the API reads state.

## Current maturity

The core research, proof-harness, paper-execution, and cost-sensitivity paths are
implemented and covered by 491 collected tests across 45 modules (all passing as of
2026-12-28; the suite is long-running, so it is executed in segmented runs). The
full autonomous institution is not yet built: continuous scheduling, monitoring,
performance attribution, dashboard exploration, independent risk approval
workflows, and production recovery need work. The documentation set is split by
concern: `governance/STATE.md`, `governance/DECISIONS.md`, `governance/LEDGER.md`,
and `governance/AUTHORIZATIONS.md` are canonical for state, decisions, work evidence,
and authority; `README.md` and this file are the user-facing overviews;
`docs/ROADMAP.md` is the strategic reference. Root `PROJECT_STATE.md`,
`docs/CURRENT_STATUS_20261223.md`, `docs/DEVELOPMENT_LEDGER.md`, and root
`DECISIONS.md` are historical lineage, not the live record.