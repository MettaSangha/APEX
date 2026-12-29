# EP-0002 Gate Review — 2026-12-29

**Status:** GATE REVIEW / NO CANDIDATE SELECTED. Ledger infrastructure verified; discovery prerequisites partially blocked.
**Scope:** pre-decision packet. No candidate selection, pre-registration freeze, strategy execution, or fold 4 access.

## 1. Verified ledger integrity

| Item | Result |
|---|---|
| Commit | `eb105a0` (branch `research/ep0002-program`) |
| Targeted ledger tests | 18/18, exit 0 |
| Full suite | 529 collected: 524 passed, 5 skipped, 0 failed, 0 errors; exit 0; 1047s; 100% |
| Environment | Python 3.14.9; pytest 9.1.1; Windows |
| Log | `C:\Users\metta\AppData\Local\Temp\pytest_full_20261229.log` (progress + exit/duration markers; no final summary line; counts cross-checked to `--collect-only` 529) |
| Diff scope | 5 files, 1183 insertions, 0 deletions |
| Integration status | PASS for ledger infrastructure; trial ledger usable again |

Fixes: ASCII-only CLI JSON; schema-version guard; non-tautological `verify()`;
budget-column regression; legacy migration. Adjacent audit covered initialization,
persistence, schema migration, and CLI paths; interfaces and budget semantics
were preserved.

## 2. Point-in-time universe availability and construction requirements

- Current panel: 3 symbols (BTC/ETH/SOL), 13,383 hourly bars each, 40,149 rows,
  2025-02-19 → 2026-08-31, fingerprint
  `sha256:2f184a5d3df77e082bc94dad2cf74a70e93ecb3228c02f0355adfd1bc6266aea`;
  aligned, gap-free, consistent. It is **not** top-10 or point-in-time.
- Historical constituent/listing/delisting/symbol-change data: **UNKNOWN/INSUFFICIENT**;
  not present. Do not substitute a current top-10 list.
- Requirements: source versioning; effective-date membership manifest; timestamped
  eligibility/liquidity; point-in-time computation; gap/delist/symbol-change
  handling; fingerprint; fail closed; long-only.
- Status: construction specification ready; expansion blocked on data availability.

## 3. Execution and capacity constraints

- Long-only spot; weights [0,1]; max leverage 1.0; max weight 1.0;
  `allow_short=False`; no short leg.
- Costs on executable notional: fee, half-spread, slippage, square-root impact;
  next-bar open fills; zero volume no fill; 5% participation cap in presets;
  `zero_cost` vs `high_cost` (10/10/25/50 bps).
- Screen: C2 high turnover/cost-fragile (V-001 24h coefficient −0.000839,
  t −2.65, incremental R² 0.000041); C3/C6 low turnover but effect/independence
  unproven; C4/C5 medium and require pre-registered sign/definition.
- Capacity: 3-symbol cross-section/liquidity is limited; a top-10 universe would
  change capacity but is unavailable. Estimates are order-of-magnitude until size
  and turnover are fixed.

## 4. Candidate mechanisms and falsification criteria

| Card | Mechanism | Expected sign | Horizon | Turnover | Key falsifiers |
|---|---|---|---|---|---|
| C2 | Cross-sectional short-term reversal | Negative cross-sectional prediction | 24h/168h | High | Cost drag, decay, 3-asset noise, volume confounders |
| C3 | Low-volatility/risk anomaly | Low-vol risk-adjusted outperformance | Weeks–months | Low | Beta/composition confounding, small spread, drawdown/fold risk |
| C4 | Liquidity/turnover anomaly | Sign pre-registered, not presupposed | Days–weeks | Medium–high | Volume-proxy quality, spread/impact, capacity, confounding |
| C5 | Lead-lag/relative strength vs BTC | Positive relative strength conditional on BTC lead | Hours–days | Medium | Instability/regime, BTC beta, cost/impact |
| C6 | Time-series volatility/risk premium | Sign pre-registered | Weeks–months | Low–medium | Clustering/regime, C3 overlap, risk-adjustment |

Common rules: training-only; baselines equal-weight, time-series momentum, market
exposure; cluster-robust inference by timestamp; incremental R², concentration,
fold stability; every variant counted; holdout is one-shot; no post-hoc
horizon/lookback/threshold changes; invalidation on integrity/leakage/execution/
primary-gate/holdout/reproducibility/cost-capacity failure.

## 5. Complete trial-family accounting

- **Family definition:** V-001 (1 realized pre-freeze diagnostic) + every candidate
  card evaluated (C2–C6, up to 5) + every data-scope/execution/lookback/robustness
  variant + red-team alternatives. No post-hoc exclusions; pre-specified validity
  defects only with owner approval and a recorded reason before the confirmatory run.
- **Current state:** no candidate selected; no analysis run; 0 evaluated candidate
  variants. V-001 is the only realized trial. The C2–C6 cards are proposals, not trials.
- **Correction:** future deflated Sharpe/p-values use the full counted family;
  data-dependent families use pre-registered sample splitting or Holm/Bonferroni over
  the counted family. The ledger is the system of record; no variants may be added
  after seeing the holdout.

## 6. Blockers, evidence, and recommended authorization boundary

- **Verified:** ledger repair/full suite (`eb105a0`); targeted 18/18.
- **Blockers:** PIT top-10 historical constituent data unavailable/INSUFFICIENT;
  provider inference unavailable (OpenRouter 502/404/403, Gemini 429, Groq 403), so
  swarm dispatch is `DIRECT`; short side infeasible on spot; 3-asset power/capacity
  unknown; no candidate selection/freeze is authorized by evidence.
- **Evidence:** `DATA_INTEGRITY_ASSESSMENT_20261229.md`, `CANDIDATE_CARDS_20261229.md`,
  `STATISTICAL_PLAN_20261229.md`, `EXECUTION_ASSESSMENT_20261229.md`,
  `SWARM_OPS_20261229.md`, `REMEDIATION_20261229.md`.
- **Recommended boundary:** continue non-holdout infrastructure/pre-registration
  design only. Do not select, freeze, run, or access fold 4 until: ledger verified
  (done); universe data availability is resolved or the scope is explicitly kept
  3-asset; the selected candidate's sign/horizon/lookback/costs/capacity are
  pre-registered; the trial family is counted and the ledger is usable; and the
  provider/direct-execution path is documented. Any freeze requires explicit owner
  authorization.