# APEX v2

APEX is a local, paper-trading-only research harness for Binance.US spot public
market data. It builds point-in-time features, runs purged walk-forward
validation, backtests timestamp-safe strategies, and records reproducible runs
in a local registry. It does not place live orders and has no credential fields.

## Safety boundary

- Binance.US spot only.
- Public data only.
- Paper trading only; `paper.live_enabled` must be `false`.
- No API keys, no live order paths, no broker credentials.
- Synthetic data results are pipeline evidence, never market evidence.

## Install

```bash
python -m pip install -e ".[dev]"
```

The package uses setuptools and a `src/` layout. `pytest` is the test runner.

## Quick start

```bash
apex doctor --config config.example.toml
apex init
apex backtest --strategy momentum --lookback 20 --out reports/synthetic.json
apex research --synthetic --out reports/research.json
apex registry run reports/research.json --experiment synthetic-study
```

The first synthetic commands use deterministic synthetic panels and do not touch
the network. Real research uses the local data store:

```bash
apex data fetch --symbol BTC/USD --timeframe 1h   --start 2024-01-01T00:00:00Z --end 2024-06-01T00:00:00Z
apex research --config config.example.toml --out reports/research.json
```

`apex research` fetches public bars from Binance.US into `data/apex.sqlite3`,
builds features and labels, and runs a purged chronological split plus
walk-forward folds. It never uses future data in a training row.

## What is implemented

- **Data:** verified public bar ingestion, local SQLite store, range completeness
  checks, and synthetic test bars.
- **Backtesting:** event-driven next-open execution, cost model with fees, spread,
  slippage, and square-root impact; risk caps; rebalancing tolerance; equal-weight
  buy-and-hold benchmark; equity and trade ledgers.
- **Research:** features, labels, purged chronological splits, purged walk-forward
  folds, model fitting/importance, and JSON reports.
- **Experiment registry:** append-only SQLite records with canonical config hashes,
  dataset provenance, code version, metrics, and explicit promotion approvals.
- **Validation:** multiple-testing corrections, deflated Sharpe, probability of
  backtest overfitting, and stationary bootstrap confidence intervals.
- **Risk:** drawdown/recovery analysis, historical VaR/expected shortfall,
  exposure limits, correlation stress, and regime stress.
- **Portfolio:** equal-weight and risk-parity allocation, target rebalancing,
  turnover limits, cost-aware accounting, and portfolio constraints.
- **Paper execution:** simulated order lifecycle, limit/market fills, fees and
  slippage, positions/cash, and reconciliation. No live path exists.
- **Pre-registered proof:** frozen contract (data hash, row counts, fold grid,
  fingerprint) with a fail-closed evaluator, a content-addressed result bundle,
  and a NEGATIVE/APEX-EP-0001 record on real data.
- **Cost sensitivity:** reruns the frozen study under alternative cost presets
  with isolated outputs; the base pre-registration is never modified or
  re-thresholded.
- **API/dashboard:** local read-only REST surface and embedded dashboard served
  by `apex api`.

## Repository layout

```text
src/apex/
  backtest/   execution, signals, panel, costs, risk metrics
  config.py   fail-closed TOML validation and safety assertions
  data/       public adapter, pipeline, local SQLite store
  research/   features, labels, datasets, purged splits, model report
  proof/      frozen pre-registration and acceptance evaluation
  registry.py experiment and run records
  validation.py statistical validation and multiple-testing
  risk_engine.py tail, exposure, correlation, and regime risk
  portfolio.py allocation and constrained rebalancing
  paper/      simulated order lifecycle and ledger reconciliation
  api.py      local read-only API and dashboard
  cli.py      documented commands
scripts/
  run_economic_proof.py   frozen study runner + bundle
  run_cost_sensitivity.py alternative-cost diagnostic
tests/        unit, regression, integration, and end-to-end tests
governance/   canonical state, decisions, ledger, authorizations, handoff
```

## Reproducibility

Every registry run stores a canonical configuration hash, dataset provenance
(including the panel fingerprint and store path), code version, timestamp, and
immutable metrics. `run_id` is a SHA-256 digest of the identity inputs, so the
same run cannot silently overwrite an earlier record. Promotion is a separate
explicit action; it requires an approver and an approval reference and never
happens automatically from a favorable metric.

## Testing

```bash
pytest -q
```

The suite contains 491 collected tests across 45 modules and covers regressions in
multi-asset signals, benchmark construction, equity-curve indexing, rebalancing
tolerance, validation math, risk calculations, portfolio accounting, paper
fills/reconciliation, API responses, proof-contract binding, cost sensitivity,
and a synthetic end-to-end workflow. The full run is long-running (roughly 12+ minutes),
so it is executed in segmented runs with every module covered exactly once;
each segment must exit 0.

## Limitations

Synthetic panels prove the plumbing, not trading skill. Paper fills are
simplified and do not model queue position, exchange downtime, partial liquidity,
or real market impact. Research reports describe the configured sample and
feature set; they are not investment advice. Statistical outputs assume the
documented null models and should be read alongside the raw returns and fold
diagnostics.
