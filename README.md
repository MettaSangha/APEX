# APEX v2

APEX is a local, paper-trading-only research harness for Binance.US spot public
market data. It builds point-in-time features, runs purged walk-forward
validation, backtests timestamp-safe strategies, and records reproducible runs
in a local registry. It does not place live orders and has no credential fields.

APEX is a research-integrity platform, not a trading system. It is **not
profitability-validated** and **not live-trading-ready**: no strategy in this
repository has demonstrated a monetizable edge, statistical outputs are
screening statistics (see Statistical limitations), and live trading is
disabled by design.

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
walk-forward folds. Features and labels are constructed point-in-time and splits are purged with
embargoes so training rows do not use future data; this is a design invariant
covered by regression tests, not a proof over every possible code path.

## What is implemented

- **Data:** public bar ingestion with completeness checks, local SQLite store, range completeness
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
  caps-only exposure limits (renormalization never exceeds `max_weight`;
  unabsorbable target remains cash), correlation stress, and regime stress.
- **Portfolio:** equal-weight and risk-parity allocation, target rebalancing,
  turnover limits, cost-aware accounting, and portfolio constraints.
- **Paper execution:** simulated order lifecycle, limit/market fills, fees and
  slippage, positions/cash, and reconciliation. Decisions on bar *t* fill at
  bar *t+1*'s open (never the decision bar); strategies receive an immutable
  snapshot, never the broker, and cannot supply execution prices. No live
  path exists.
- **API/dashboard:** REST surface and embedded dashboard served by `apex api`,
  loopback by default; read endpoints open the registry read-only and create
  no state on a missing registry. Non-loopback binding requires explicit
  `--allow-remote`; Host/Origin/Content-Type checks contain browser CSRF.
  There is still **no authentication**: anyone who can reach the bound
  interface can read registry summaries and run synthetic backtests, so
  `--allow-remote` is for trusted networks only.

## Repository layout

```text
src/apex/
  backtest/   execution, signals, panel, costs, risk metrics
  config.py   strict fail-closed TOML validation and safety assertions
              (enforcement vs malformed files/ordinary construction;
              not an in-process security boundary)
  data/       public adapter, pipeline, local SQLite store
  research/   features, labels, datasets, purged splits, model report
  tournament/ hypothesis tournament: two-pass cycle pipeline, statistics
  registry.py experiment and run records
  validation.py statistical validation and multiple-testing
  risk_engine.py tail, exposure, correlation, and regime risk
  portfolio.py allocation and constrained rebalancing
  paper/      simulated order lifecycle and ledger reconciliation
  api.py      local API and dashboard (read-only GETs; no authentication)
  cli.py      documented commands
tests/        unit, regression, integration, and end-to-end tests
```

## Research tournament

`src/apex/tournament/` runs hypothesis tournaments: 6 hypotheses, 19 variants,
embargoed walk-forward folds, per-fold train-Sharpe variant selection, and
candidate lifecycle gates. The cycle is two-pass. Pass 1 builds per-hypothesis
evidence; a hypothesis that fails fold coverage becomes a **tombstone**
candidate — preserved in the manifest, compact result, and registry (status
REJECTED), rank null, evidence explicitly null/unevaluable, unpromotable.
Pass 2 computes cycle-level statistics once:

- **PBO** (probability of backtest overfitting) is computed once on the
  complete-coverage family; every candidate carries the identical result with
  attempted/evaluated counts. Unevaluable PBO is `null`, never a float that
  reads as a pass.
- **Multiple testing** covers the complete attempted family: tombstones enter
  at p=1.0 and count in `n_tests`. Raw p-values are one-sided Student-t across
  folds; an unevaluable candidate fails only itself.
- **Deflated Sharpe (Bailey & López de Prado)** uses SR0 from measured
  cross-trial variance across complete-coverage variants; without it DSR is
  unevaluable. `n_trials=19` is a declared convention (see limitations).
- **Parameter sensitivity** is within-fold dispersion across variants at an
  unchanged threshold; incomplete non-selected variants are recorded with
  their errors, not silently dropped or allowed to veto.
- **Fold evidence (T6):** `candidate_fold_results` (selected row per
  hypothesis × fold) and `variant_fold_results` (every attempted variant ×
  fold, including invalid rows with verbatim errors) are recorded in the
  manifest and mirrored to evidence JSONL.
- **Atomic completion:** evidence is written durably first and the COMPLETED
  manifest last as the single commit point. Resume verifies status, cycle and
  config binding, and every evidence file before trusting a prior cycle;
  failed or interrupted cycles cannot be resumed as successful, and failure
  history is preserved across reruns.

## Reproducibility

Every registry run stores a canonical configuration hash, dataset provenance
(including the panel fingerprint and store path), code version, timestamp, and
immutable metrics. `run_id` is a SHA-256 digest of the identity inputs, so the
same run cannot silently overwrite an earlier record. Promotion is a separate
explicit action and never happens automatically from a favorable metric. A
promotion-eligible (VALIDATED-family) run must carry evidence-linked
validation: a named validator, a timestamp, and an `evidence_ref` resolving to
an existing COMPLETED run in the same experiment, plus a named recorder.
Promotion re-verifies the evidence against current registry state and requires
approver, recorder, and validator to be distinct. A tournament cycle never
assigns `PAPER_TRADING` itself: it caps candidates at
`APPROVED_FOR_REVIEW` (non-synthetic source plus named review approval) or
`CONDITIONALLY_ACCEPTED`, and synthetic, conflicting, malformed,
or unknown provenance is categorically ineligible for both paper trading
and review approval — explicit synthetic markers in any form within
the documented normalization contract fail closed at recording,
evidence qualification, promotion, and best-run selection. Matching
folds keys and values (Unicode NFKC, accents, zero-width characters,
camelCase, case/separators, confusable homoglyphs) and scans every
string value in the provenance structure under any key, except
free-text `notes`/`description` strings; a synthetic-bearing key with
any value that is not an explicit false form (empty containers
included) also fails closed. Substring matching is deliberately
fail-closed: a filename or unrelated word containing "synthetic"
outside free text is treated as synthetic. One canonical provenance
decision function in `registry.py`, under a documented normalization
contract (Unicode NFKC/accent folding, zero-width removal, camelCase
and separator/case folding, malformed/ambiguous declarations fail
closed), governs recording, evidence qualification, promotion,
best-run selection, tournament lifecycle capping, and resume-claim
refusal; no path reinterprets provenance downstream. The free-text
allowlist is narrow: only `notes`/`description` strings (or lists of
strings) are exempt from the synthetic scan. Promotion-eligible
provenance must additionally match a recognized schema: structured
keys outside the documented allowlist, wrong value shapes, duplicate
normalized keys with differing values, non-ASCII keys, and non-ASCII
string values outside path-like fields (`path`/`store_path`/`source`)
and free text are ineligible, as is any `mixed`/`unknown` token in a
string value outside free text. Confusable folding covers a defined
subset; the schema and non-ASCII rules — not the homoglyph list — are
the boundary, so exotic lookalikes in structured (non-path-like)
fields fail closed regardless of resemblance; path-like fields
(`path`/`store_path`/`source`) may carry non-ASCII filenames and are
exempt from that rule, though synthetic/mixed/unknown markers in them
still fail closed. Provenance/dataset containers must be mappings or
lists of mappings — bare scalar items are malformed, never unscanned;
every declaration key's values must agree across nesting levels; and
declaration fields are substring-scanned for synthetic synonyms
(simulated, simulator, simulation, fake, artificial, mock,
fabricated, dummy, generated, test-data/testnet, sandbox), concatenated forms included (fakedata,
mockdata, sandboxed), so simulated origin declared in synonym
form fails closed identically; unrelated words containing a synonym
(mockingbird, regenerated) also fail closed in declaration fields.
Identity-bearing fields (fingerprint, source_sha256, path,
store_path, timeframe, symbol) must agree exactly across nesting
levels — punctuation/case variants are distinct identities — while
declaration-name fields keep normalized agreement. Cyclic
provenance is malformed and ineligible; recording a cyclic
config/dataset/metrics structure fails with RegistryError. All
provenance/config/dataset/metrics/manifest walks are iterative or
depth-bounded (nesting bound 100, expansion budget 100,000 nodes
and 8,000,000 expanded UTF-8 string bytes counted per occurrence,
so aliased/shared strings expand rather than hide) with DAG
memoization and byte-bounded memoized string folding (only ASCII strings
<=512 chars cached, 128 entries per cache, under ~2MB retained
worst case; non-ASCII/larger strings folded uncached, declaration
strings >4,096 chars, long non-ASCII structured manifest strings,
and aggregate structured non-ASCII beyond 32,768 chars across the
whole structure (per expanded occurrence) fail closed before
folding, free text exempt and uncounted): excessive depth or
expansion fails closed — ineligible decision, RegistryError on
record, resume refusal — never a crash, exponential scan, or
aliasing-amplified scan/storage. Stored registry JSON is read back
under a 64,000,000-byte bound (canonical escaping overhead allowed);
deep or oversized legacy rows surface RegistryError, never
RecursionError. Free text and the path-like
locations `path`/`store_path` are not declaration fields for the
synonym scan; `source` is path-like only for the non-ASCII rule and
remains a declaration field, so a synonym filename in `source`
fails closed. Promotion thresholds have
immutable policy floors — configuration may tighten them, never weaken them.
These identities are
attested strings, **not authenticated humans** — separation of duties is
enforced over names, and attestation is not authentication. Direct database
access is outside the registry boundary.

## Testing

```bash
pytest -q
```

The suite covers regressions in multi-asset signals, benchmark construction,
equity-curve indexing, rebalancing tolerance, validation math, risk calculations,
portfolio accounting, paper fills/reconciliation, API responses, tournament
statistics and completion integrity, and a synthetic end-to-end workflow.
Wave 0 result at `fdf1819`: **273 passed, 2 skipped** (the skips are opt-in
network integration tests). Wave 1 combined-tree check (historical, pre-integration):
**2,764 passed, 2 skipped** on local Python 3.12. Wave 2 branch at `ae6fd75`:
**511 passed, 2 skipped** on local Python 3.12, and the same counts on
local Python 3.11.18 in the Gate 1 full-suite run at that commit. Wave 1 and
Wave 2 are integrated locally on `apex/integration-wave1-wave2` at
`8ae38f3` (**unpublished, not on origin; GitHub Actions has not run**).

Gate 3 (2026-12-21) ran the complete combined suite locally at `8ae38f3`:
**3,002 passed, 2 skipped** (3,004 items; the skips are the opt-in network
tests) on **both** Python 3.12.3 (47m08s) and Python 3.11.18 (47m20s),
exit 0 in each run. These are local results, not CI results. Counts are
tallies of pytest progress markers in the evidence logs; the logs contain
no pytest summary line. The Gate 1 and Gate 3 logs carry full headers,
exit codes, and durations supporting the claims above; the earlier Gate 2
targeted-run logs are byte-identical dots-only files that support only the
2,811-passed targeted count, not per-Python exit codes or durations (see
`KNOWN_ISSUES.md`, evidence-integrity note).

Gate 4 (2026-12-21), an independent adversarial review of the merged tree
at `8ae38f3`, returned **CONDITIONAL PASS**: no merge-introduced contract
break or critical bypass was found, with conditions before any publication
gate. In summary: the CI timeout risk below needs a decision; these docs
needed the post-Gate-3 update; and several pre-existing Medium findings
need fix-or-explicit-waive decisions. Two Medium code findings from Gate 4
(a Series price source ignoring the requested symbol, and `PaperEngine`
flags silently ignored when a broker is supplied) are fixed in the Gate-4
remediation, pending verification by the final complete suites on both
Pythons at the final HEAD — see `CHANGELOG.md`; no post-remediation/final
test count is claimed here until those suites are verified.
Blank-source handling in `load_panel` (C-F1) is fixed on the
unpublished `apex/cf1-blank-source` branch, and resume-bundle
verification (C-F3) is substantive (evidence cross-bound to the
manifest, family identity/counts, aggregates, lifecycle schema, and
provenance cap) on the unpublished `apex/cf3-resume-bundle` branch;
a fully self-consistent fabricated bundle can still pass, since
verification establishes internal consistency, not authenticity.
Interaction-seam test coverage (D5) is fixed on the unpublished
`apex/d5-seam-coverage` branch (`tests/test_d5_interaction_seams.py`),
including a fail-closed fix for price fields buried in order metadata
and `limit_price` on market orders; the CI timeout risk (D1) has a staged remediation implemented
locally on the unpublished `apex/d1-ci-timeout` branch, with remote CI
unverified until Gate 5. See `KNOWN_ISSUES.md`.

**CI timeout risk (measured; staged remediation implemented locally,
remote unverified).** The GitHub Actions workflow previously set a
45-minute whole-job timeout (`timeout-minutes: 45`, covering checkout,
Python setup, install, and the suite). The Gate 3 suite alone took
47m08s / 47m20s locally — already over that budget before any setup
steps — and `tests/test_lifecycle_binding.py` accounts for 2,483 of
3,191 items (77.8%), so file-level sharding alone would not be
sufficient. On the unpublished `apex/d1-ci-timeout` branch the staged
remediation is implemented: a 90-minute interim whole-job ceiling, a
fixed 4 pytest-xdist workers with `--dist worksteal`, and non-gating
`--durations=50` reporting. CI hardware may differ from this machine,
so the remote outcome is unverified until Gate 5 (push/PR/CI run) is
separately authorized and executed; D1 is not closed. Re-tighten the
timeout to measured whole-job duration plus ~50% headroom after at
least 3 consecutive green CI runs per Python leg with whole-job
duration <= ~70% of the timeout. Tests are never weakened, skipped,
or removed to fit a timeout.

## Statistical limitations

- **DSR and PBO are screening statistics, not proof of edge or
  profitability.** Passing them means a result survived specific
  multiple-testing and overfitting screens under stated assumptions; it does
  not establish a tradable edge.
- **Variants are correlated**, so the effective number of independent trials
  is unknown. `n_trials=19` (the declared variant count) is a convention, not
  a measurement.
- Candidate out-of-sample returns are a **walk-forward-selected composite**,
  not a single Bailey–López de Prado trial; DSR's iid and independent-trials
  assumptions are approximations.
- PBO (CSCV) operates on per-fold annualized Sharpes of unequal fold lengths
  with a fixed group count — an approximation, documented in code.
- **Survivorship/missingness:** incomplete variants are recorded with errors
  and incomplete hypotheses are preserved as tombstones, but missingness is
  not calibrated or corrected; it is evidence to inspect, not a solved
  problem.
- **Evidence provenance:** resume verification establishes internal
  consistency of an evidence bundle, not authenticity. A fully
  self-consistent forged bundle would still resume; closing that requires
  signing or a registry cross-check.
- Thresholds are pre-declared and were not tuned against evaluation data.

## Limitations

Synthetic panels prove the plumbing, not trading skill. Paper results
produced before APEX-003 (same-bar close fills) are not comparable with
current next-bar-open fills. Paper fills are
simplified and do not model queue position, exchange downtime, partial liquidity,
or real market impact. Research reports describe the configured sample and
feature set; they are not investment advice. Statistical outputs assume the
documented null models and should be read alongside the raw returns and fold
diagnostics. A5/A7/A8/A9/A11 are closed locally in Wave 2 (unpublished,
GitHub Actions pending, integrated locally with Wave 1) with residuals
tracked in `KNOWN_ISSUES.md`; blank-source `load_panel` handling
(C-F1), substantive resume-bundle verification (C-F3), and
interaction-seam test coverage (D5) are fixed on the unpublished
`apex/cf1-blank-source`, `apex/cf3-resume-bundle`, and
`apex/d5-seam-coverage` branches respectively, and the measured
CI whole-job timeout risk (D1; staged remediation implemented locally
on `apex/d1-ci-timeout`, remote CI unverified until Gate 5) is described
under Testing.
APEX is not profitability-validated and not live-trading-ready; nothing in
the Gate 3/Gate 4 results is evidence of a tradable edge.

## Historical evidence

`reports/` contains pre-hardening evidence bundles preserved as historical
records. Their PBO, DSR, and multiple-testing values were produced by
statistical code later found defective and corrected; they are superseded
and must not be cited as current validation. See `reports/README.md`.
