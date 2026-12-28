# PROJECT_STATE — APEX

Last updated: 2026-12-28 (Haiti Standard Time, UTC-05:00)
Repository: `C:/Users/metta/Desktop/APEX`
Branch: `research/net-cost-evaluation`
HEAD: `d2b9c02` — proof(economic): APEX-EP-0001 real-data result + bundle

The 2026-12-21 section below describes `main` at `7266afe` and is historical.
Current development is on `research/net-cost-evaluation`, which is **not merged
to `main`**; its commits and verification are recorded at the end of this file.

The repository is a local, paper-trading-only quantitative research harness:
data ingestion, panel quality gates, tournament/research cycles, backtesting,
statistical validation, paper execution, a registry, and a read-only API. It
is not an autonomous trading institution. No live-order, credential, or
real-capital path exists or was enabled. The §182 HARD HOLD for SoloEmpire
commercial/financial actions remains active; no such action was taken.

## This session's changes (all merged to main)

| Change | Commit | Summary |
|---|---|---|
| A5 exposure-cap fix | `7a51852` / merge `7aff832` | `enforce_exposure_limits` no longer renormalizes past `max_weight`; long-only residual stays in cash, short side is clipped and trimmed. Three regression tests fail on the old implementation. |
| T6 per-hypothesis evidence | merge `c1e27ca` | Brings unmerged `af6d396`/`0c721bf`: per-hypothesis selected fold evidence in candidates, non-eligible records, and the manifest. |
| T7 rejected lifecycle | merge `fd9ec85` | Brings unmerged docs commit `513266d`; code was already in `2d65bc2`. |
| T9 DSR variance-aware | `6e003c1` / merge `7266afe` | Tournament DSR now uses the estimator variance and matches `apex/validation` to 1e-12; replaces the ignored-`sr_variance` unit-variance approximation that fed the 0.95 gate. |
| T9 review | `docs/T9_STATISTICAL_REVIEW.md` | Independent review with numerical evidence, root cause, resolution, and residual/unknown items. |
| A7 fills uniqueness | `b251d79` / merge `bad83ac` | Unique index on `fills(order_id)` with duplicate pre-check; duplicate ledgers refuse to open (fail closed). Regression test covers DB rejection and reopen. |
| A11 API bind guard | `b251d79` / merge `bad83ac` | Non-loopback binds refused unless explicit opt-in; loopback default. Regression tests cover refusal, opt-in, and detection. |
| Ledger/docs | `docs/TASK_LEDGER.md`, `AUDIT_FINDINGS.md`, this file | Task ledger, dependency map, status updates, and reconciliation. |

## Git state

- `main` contains the T5–T8 integration (`2d65bc2`) plus T6, T7, and T9 merges.
- Unmerged-at-start work is now integrated: T6 `af6d396`/`0c721bf`, T7
  `513266d`, A5 `7a51852`, T9 `6e003c1`.
- Backup refs preserved: `backup/pre-t5-t8-merge`,
  `backup/t5-t8-integration-20261221`. Worktrees for `apex-doc-reconciliation`,
  `APEX-program`, `apex-roadmap`, `APEX-t6`, `APEX-t7`, `APEX-t8` preserved.
- Local branches `fix/a5-exposure-cap` and `fix/t9-variance-aware-dsr` and the
  feature branches remain; none deleted, no rebase, no force push.
- Untracked and intentionally not committed: `data/`, `.idea/`,
  `.mypy_cache/`, `.git.bak-before-doc-reconciliation-20261218T184205/`.
  They were not modified or deleted.

## Verification (evidence)

| Check | Result |
|---|---|
| `tests/test_risk_engine.py` | 14/14 with fix; 3 new tests fail on the old implementation (mutation check) |
| `tests/test_tournament_pbo.py` | 14/14, 6m28s wall on this host |
| Focused T9 set (pbo + validation + parameter sensitivity) | 31/31 |
| Full suite, pre-T9 code (`--durations=15`) | 100%, exit 0, no F/E; slowest: 132.11s T6 6-fold, 106.38s, 96.14s T8, 63.95s/61.39s T6 |
| Final code, `--timeout=180` | false timeout on the 132s T6 6-fold test (>180s under load); isolated re-run passes in 126s with `--timeout=300` |
| Final code, 90% prefix (`-x`, no failures) | all files before `test_tournament_pbo.py` pass |
| Final code, tournament file | 14/14 |
| Final code, full suite (six heaviest deselected, `--timeout=300`) | exit 0, 100%, no F/E; the six deselected are covered by `test_tournament_pbo.py` 14/14 and `test_t8_completion.py` 15/15 |
| Full suite, no deselection, `--timeout=300` (pre-A7/A11 tree) | 100%, exit 0, no F/E; 257 passed markers in the progress output. The log lacks pytest's summary line, so the exact pass/skip split isn't reliably extractable. |
| A7/A11 focused suite | 47/47 (1 pre-existing skip) |
| Data-window invariant + boundary tests | `4fad9fd` / merge `1804c87`; `tests/test_data.py` 26/26; data+end-to-end+backtest regressions 44/44; mutation-checked |
| Data-window integration coverage (stubbed) | `539eb6f` / merge `c6c8adc`; `tests/test_data.py` 29/29; partial-response guard mutation-checked |

The 180s global per-test timeout is too tight for this suite: the heaviest
test is a 6-fold T6 cycle at ~132s (126s in isolation). Use `--timeout=300`
or no global timeout, and/or mark heavy tests `slow`; do not treat an 180s
timeout as a code failure.

Runtime note: the suite is dominated by heavy backtests (the tournament PBO
file alone is 6m28s; one coverage/registry test is ~62s). This is a runtime
characteristic, not a hang. A single 100% wall-clock record was not obtained
in this environment; the segmented runs above are the verification record.

## Known open items

- A6: registry promotion requires approver/ref plus a passing validation
  metric, but approver identity is self-asserted in a local file registry
  (no cryptographic authentication). Residual accepted/documented, not fixed.
- T7/T8 independent re-review pending before those items are closed.
- Data-window validation is done: exact-grid completeness, inverted-range guard, 6 boundary tests, and 3 stubbed integration tests (partial fail-closed, Monday 1w alignment, store short-circuit); mutation-checked. Live-network tests remain opt-in/skipped by default.
- Documentation may still drift in files not updated here (e.g. README,
  ARCHITECTURE); reconciliation is ongoing.

## Next highest-priority actions

1. A6: decide with the owner whether to require a distinct validator identity
   or an external approval reference; implement only the chosen option with a
   back-compat path and tests, or document the residual.
2. Independent T7/T8 re-review.
3. Data-window validation and integration coverage (gap/partial-frame
   rejection, weekly-grid anchoring, embargo boundaries).
4. Obtain a single 100% full-suite record without deselections (parallelize
   or mark heavy tests `slow`) and update this file with final counts.

- T7/T8 independent re-review (2026-12-21): `docs/T7_T8_REVIEW.md`; T8 15/15 re-verified on the current tree; T7/T9 14/14 green post-T9 with no tournament code changed since; no open defects found.

- Verified baseline (2026-12-21): `docs/BASELINE_2026-12-21.md`; complete suite in three verified segments (T8 15/15, T7/T9 14/14, remaining 258 tests 100% exit 0), 272 collected, no F/E; single unbroken run still not captured due to the 600 s foreground cap.
- Audit closure (2026-12-21): A5/A7/A8/A9/A10/A11 fixed and merged (`5bc90b1`, `7aff832`, `bad83ac`); A6 remains OPEN as an owner decision — `docs/A6_PROMOTION_GATE_DECISION.md`.
- Read-only degradation monitoring (2026-12-21): `src/apex/monitoring/degradation.py`, 15 tests, mutation-checked; detection only (no promotion, registry mutation, or orders).
- Manifest-level degradation checks (2026-12-21): `monitoring/manifest.py`, 9 tests; rejects no-eligible-manifest and no-comparable-baseline.
- Monitoring CLI (2026-12-21): `python -m apex.monitoring MANIFEST BASELINE`, exit 0/1/3/2; read-only; 6 tests.
- Cycle-level monitoring (2026-12-21): optional `degradation_baseline` adds a read-only manifest section before the digest; status/lifecycle untouched; 1 end-to-end cycle test + 9 integration tests.
- Live data integration (2026-12-21): tests/integration/test_data_network.py now covers ensure_bars for 1h and Monday-opened 1w against Binance.US; 4/4 pass with APEX_ALLOW_NETWORK=1, skipped by default.
- CLI alerting (2026-12-21): `--alert-log` appends JSONL records on non-ok (or `--always-alert`); write failure exits 2 with stderr; 4 new tests.
- Alert-log rotation (2026-12-21): `--max-log-bytes N` rotates to PATH.1 before appending; 0 disables, negative exits 2; 3 new tests (13 CLI total).
- Multi-generation retention (2026-12-21): `--log-backups N` keeps .1-.N and shifts older backups out; < 1 exits 2; 2 new tests (15 CLI total).

## 2026-12-23 — CI/lint merge, PR #9, and main protection

- PR #7 merged `82b0e80` (CI workflow, ruff dev dep, 300s pytest cap); green run `51251429328` (ruff 48s, pytest 5m43s).
- PR #8 merged `a805859` (`Sequence` import, redundant local `hashlib` removal, retry-lambda bind, regression tests); green run `51254141806` (ruff 37s, pytest 8m42s). Independent review APPROVE with one wording correction: the SHA-256 test is a behavior test, not an F811 regression.
- PR #9 merged as `4cfab28` after independent review APPROVE and green CI (PR run `51257824564`: ruff 43s, pytest 7m52s; main run `51259172558`: ruff 33s, pytest 8m40s). The branch was synced with main and the doc now states the 20,000-permutation count. GitHub's required-review rule blocked the merge because the PR author cannot self-approve; the owner/admin merged explicitly with `--admin`, with the independent subagent APPROVE on record. Study: both hypotheses rejected (HGB -4.3058 bps/net bar, LR -1.7762; permutation p 0.242/0.356; MDE 19.53/26.63).
- PR #5 security/gateway branch: independent review **BLOCK** (do not merge). Findings: `order_from_any` hard-broken (self-contradictory `side`/`action` condition; TypeError for action mappings), a security allowlist bypass, a CI-gate downgrade, and merge conflicts with main. The gateway isolation work is strong but needs the blockers fixed and a re-review. Not merged.
- PR #6 hardening chain: merging with current main requires conflict resolution in 14 files (CI, docs, pyproject, api/config/ledger/models/risk_engine/tournament pipeline/stats; no test files). The branch has 67 commits not in main; main has 71 commits not in the branch (71/67 by `git rev-list --left-right --count main...origin/apex/d1-ci-timeout`). Hold/split for a bounded review after integration. The earlier clean-merge-tree read was incorrect; the actual merge shows 14 conflicts.
- Registry: experiment `apex-research-20261222`, run IDs `b67abd7e5c590d9bcfcc69baa5de1ba658da76a49c24ca37f37df8c22af7deb7` (HGB) and `e91d35f50e900227619191d8901e41fdc17669beab4adfead905fa77f86a31fb` (LR).
- Main protection enabled: PR required, status checks `ruff` + `pytest (full suite)` strict, 1 approval, dismiss stale, conversation resolution required, no force-push/delete; `enforce_admins=false` preserves owner emergency authority.
- Old PR triage: #5 security/process-isolated gateway (30 files, green 3.11/3.12) and #6 hardening chain (56 files, green 3.11/3.12) are substantive holds, not stale; #6's CI/timeout portion is superseded by #7/#8 but the branch has unique hardening. #4 is a small docs PR with no checks. No closes/merges without review/owner input.
- Local full suite remains green: 322 collected, 317 passed, 5 skipped, 0 failed/errors (five segments).

## 2026-12-28 — execution model, data adapter, and economic proof (current branch)

Current branch: `research/net-cost-evaluation` @ `d2b9c02`. **Not merged to
`main`** (main remains at the 2026-12-21 baseline `7266afe`). The work below
is on this branch and should reach `main` only through PR + CI + review.

### Commits on this branch (newest first)

| Commit | Change |
|---|---|
| `d2b9c02` | `proof(economic)`: APEX-EP-0001 real-data result and content-addressed bundle |
| `dfe8544` | `fix(proof)`: compare the data fingerprint to frozen metadata; fail closed when absent |
| `839629c` | `fix(proof)`: pass the frozen fold bounds; pin the runner to this checkout |
| `06d6fa6` | `chore(repo)`: ignore IDE metadata, SQLite sidecars, generated smoke artifacts |
| `086cc38` | `fix(tools)`: pin the proof runner to this checkout's source tree |
| `32e7515` | `fix(tournament)`: honor frozen cost/risk config instead of hardcoded defaults |
| `8b5c9c1` | `data(data)`: freeze the economic-proof panel and fetch manifest |
| `c35c225` | `feat(proof)`: freeze the pre-registration and return the full contract from the loader |
| `01fd85c` | `fix(data)`: honor `on_gap=report` instead of truncating the fetch as a stall |
| `205489c` | `fix(backtest)`: enforce volume-based participation and defer unfilled orders |
| `855e08f` | `test`: pin pytest to this checkout's source tree |

### What changed

- **One execution path.** `CostModel.execute(desired_quantity, price, bar_volume,
  side)` returns a `FillPlan`; the engine applies it atomically in
  `_ExecutionBook._apply` as a single net order per bar. A capped order changes
  no position and pays no cost; it is retried on the next bar. A flip is one
  order charged once with the new sign. `rebalance_symbols` returns the
  realized position, and `run_backtest` reports `liquidation_residual` instead
  of pretending the book is flat.
- **Volume-based liquidity.** Participation is order notional / bar notional.
  `equity` remains a call-site argument but no longer gates fills; the old
  impact model scaled with account size, so any order "fit".
- **Exit side.** Long exits sell, short exits buy (`tests/test_cost_exit_side.py`).
- **Synthetic data defaults.** `synthetic_bars` volume default is 1e6 (was 10),
  which previously filled everything, exploded equity, and triggered an
  `OverflowError` in the Sharpe/tail path. The cap now binds only when it should.
- **Data pagination.** An empty page before the range end is no longer treated
  as a stall when `on_gap="report"`/`"allow"`; the fetch stops and final
  validation marks the range incomplete with an explicit gap. `on_gap="raise"`
  still retries then raises.
- **Pre-registration contract.** `load_preregistration` returns
  `{**prereg, **resolved}` (previously metadata only, dropping `study_id` and
  the acceptance thresholds), and validates SHA-256, row counts, 4 fold bounds,
  and contiguity. Synthetic data is rejected as market evidence.
- **Tournament config.** `run_cycle` reads `cost_model`/`risk_config` from the
  config, validates them against known fields, applies them, records the
  effective values, and binds them into the research identity. Unknown/typo'd
  keys raise `BacktestError` instead of silently ignoring the difference.
- **Proof harness.** `scripts/run_economic_proof.py` pins this checkout,
  validates the frozen pre-registration, runs the tournament with that exact
  config, evaluates acceptance, writes a report and a `BUNDLE.json` with a
  SHA-256 per artifact, and exits 0 only for `POSITIVE`/`POSITIVE_MULTI`.
  The evaluator compares the manifest fingerprint to the frozen panel and
  fails closed when neither has one.

### Verification (this branch)

| Check | Result |
|---|---|
| `tests/test_pipeline_cost_config.py` | 4/4 (manifest records cost/risk, results change with cost, risk keys accepted, typo'd keys rejected) |
| `tests/test_execution_model.py` | 6/6 (zero-volume deferral, oversized deferral, deferred order leaves position/equity/cost unchanged, impact scales with volume, residual exposure on liquidation, atomic flip) |
| `tests/test_cost_exit_side.py` | 2/2 (long exit sells, short exit buys) |
| `tests/test_preregistration_harness.py` | 5/5 (contract, tamper, row count, fold boundary, non-contiguous) |
| `tests/test_proof_acceptance.py` | 7/7 (fingerprint binding, fail-closed, fallback) |
| `tests/test_import_integrity.py` | 3/3 |
| `tests/test_tournament_pbo.py` | 14/14 (6m28s wall) |
| Full suite (all tests, including PBO) | 100%, exit 0 (`full_final.log`: reaches the 100% line, `EXIT=0`; no summary line captured). Older logs showing `test_fetch_range_gap_reports_and_can_raise` failing predate `01fd85c`; that test passes now. |
| Golden Sharpe | `test_backtest_regressions.py` updated 8.48673449660157 -> 8.549196046322438 for the new execution model (documented model change) |

### Economic proof APEX-EP-0001 (real data)

- **Panel:** `proof/data/panel_20250219_20260831.csv`, 40,149 rows (3 symbols,
  1h, 2025-02-19T13:00:00Z -> 2026-08-31T04:00:00Z), file SHA-256
  `eb29d1a5638153f3c21772e992bb04e2c769045f6b84940991ba7e019b84629d`;
  manifest content fingerprint `sha256:2f184a5d3df77e082bc94dad2cf74a70e93ecb3228c02f0355adfd1bc6266aea`.
- **Protocol:** 4 expanding folds `[2000,5335],[5335,8670],[8670,12005],[12005,13383]`;
  6 candidates; cost model with `max_participation` 0.01; 500 bootstrap
  resamples; DSR gate 0.95; PBO max 0.5; at least 3 positive folds; minimum
  fold Sharpe -0.5.
- **Result:** **NEGATIVE**. Manifest `COMPLETED`; 6 candidates; 60 candidate
  checks: 13 passed, 52 failed, 0 not evaluable. All study checks pass
  (manifest status, data audit, data fingerprint, fold bounds, research
  universe 6/6 expected).
- **Candidate detail:** C-001 +30.1% net (sharpe 0.779) but fails confidence,
  DSR (0.162), PBO (1.0, not evaluated), multiple testing, risk (stress Sharpe
  0.59, max DD -0.381), adversarial (not survived), fold consistency (2/4
  positive, min fold -1.593) and lifecycle (REJECTED). C-002 -27.4%, C-003
  +11.5%, C-004 -34.0%, C-005 -18.3%, C-006 0.0%.
- **Interpretation:** several candidates show positive net OOS returns, but
  none survives multiple-testing, DSR, PBO, fold consistency and risk gates.
  This is a legitimate negative result, not a harness failure: the runner
  writes the report/bundle and exits 1 for NEGATIVE.
- **Evidence:** `reports/economic_proof/REPORT.md`, `acceptance.json`,
  `BUNDLE.json` (per-file SHA-256), and `EP-0001-20261228/{manifest.json,
  candidates.json, evidence/}`.
- **Reproducibility:** the proof was re-run end-to-end after the harness fixes;
  it reproduced the same NEGATIVE verdict and identical candidate metrics
  (only registry run IDs/timestamps differ). The committed bundle is the
  completed run.

### Cost-sensitivity diagnostic (2026-12-28)

- `scripts/run_cost_sensitivity.py` + `tests/test_cost_sensitivity.py` (5/5):
  runs the frozen EP-0001 protocol under `zero_cost` and `high_cost` presets
  (fee/spread/slippage/impact scaled, `max_participation` held at 0.05), each
  with its own variant, registry, output root, and bundle. The base
  pre-registration is never modified; completed scenarios are reused (resume).
  Exit 0 when the table is written, 2 if a scenario fails.
- Real sweep on EP-0001 (4 folds, 500 bootstrap) could not be completed in
  this runtime: background jobs are reaped and a 4-fold preset exceeds the
  600s foreground cap (the partial zero_cost manifest was `RUNNING` and was
  removed).  The harness itself is verified (5/5, including resume) and a
  reduced-scale smoke with the real runner completed `zero_cost` (best C-001
  +34.5%, still NEGATIVE on a loosened 2-fold prereg — not an EP-0001 result).
  Run the full sweep with:
  `python3 scripts/run_cost_sensitivity.py --base proof/prereg/APEX-EP-0001.json
  --presets zero_cost,high_cost --out reports/economic_sensitivity`
  in a runtime that keeps long jobs alive.

### Known issues added by this work

- Branch pushed; **PR #19** CI green (ruff + full suite on 3.14/3.11/3.12)
  after fixing a platform-dependent panel fingerprint (`to_csv` line ending:
  CRLF on Windows vs LF on Linux) and the panel checkout line endings.
  Ready for review/merge; not merged pending independent/owner approval.
- Independent delegated review was unavailable: three attempts failed on the
  nemotron provider (HTTP 404 / interrupt). A direct read-only review of
  `da0ff1c..HEAD` found no BLOCKER/MAJOR: the engine call site unpacks the new
  `(cost, current)` tuple, the runner exits 0 only for POSITIVE/POSITIVE_MULTI,
  and the bundle hashes every artifact except itself. PR #19 still needs an
  independent/owner approval before merge.
- Full EP-0001 cost sweep is blocked by the runtime: background jobs are
  reaped and the 600s foreground cap is shorter than a 6-fold preset. A fresh
  attempt (`reports/economic_sensitivity_20261228b`) left a RUNNING manifest
  after ~2 min; there are no completed zero/high manifests under the new
  engine. The pre-existing `reports/economic_sensitivity` outputs are stale
  (pre-engine) and were preserved, not deleted.

- The 1996 and larger evidence reports (`reports/apex_1996_evidence`,
  `reports/apex_larger_evidence`) were produced under the old execution model
  and are stale relative to the engine. Regenerate or label them before
  citation. The EP-0001 bundle is current.
- `reports/economic_proof/` artifacts carry CRLF (committed as such); the
  bundle hashes match the committed bytes. Normalizing line endings requires
  regenerating the bundle.
- `research/net-cost-evaluation` is not merged to `main`; the execution model
  changes the golden Sharpe, so the merge needs PR + CI + review.


## 2026-12-28 (later) — PBO evaluation, PBO gate direction, and provenance text

Three root causes found by inspecting actual manifests rather than trusting summaries.
All are fixed on `research/net-cost-evaluation` with regression tests that fail on
the old behaviour.

| Fix | Commit | Evidence |
|---|---|---|
| PBO scored against the full strategy set | `e78035d` | PBO was computed inside the per-hypothesis loop, so each candidate saw only the hypotheses processed before it. C-001/C-002 were marked "not evaluable: fewer than 3 strategies" in a six-strategy study. Recomputed after the loop; all 6 candidates now PBO-evaluated with 6 combinations. New test fails on old code with `C-001 ... fewer than 3 strategies (combinations=0)`, passes with the fix. Full `tests/test_tournament_pbo.py`: 17/17. |
| PBO gate compared against the wrong direction | `9a0290b` | The PBO criterion is `PBO <= max_pbo` but used a `>=` helper: 0.0 failed and 0.6667 (above the 0.5 limit) passed. Added `_cmp_le`; new test covers 0.0 / 0.5 boundary / 0.5001 / 0.6667 and fails on the old comparison for 0.0, 0.5001, 0.6667. `tests/test_proof_acceptance.py`: 11/11. |
| Data limitation hardcoded "Synthetic" | `6b6ae99` | The pre-registration records `data.synthetic=false`, but the candidate/manifest limitations said "Synthetic". The runner now passes the flag and the text is derived from it. New tests cover both flags; they fail on the old hard-coded text. |

**Why the sensitivity numbers changed for C-003–C-005:** the old PBO values
(0.5 / 0.667 / 0.5) were computed on partial strategy subsets of 3–5 strategies;
the full 6-strategy set gives 0.0 for every candidate. The old values were
partial-set artifacts, not different results. Fold sharpes are byte-identical
between old and new manifests.

**Evidence archive:** the three pre-fix/duplicate sensitivity runs were moved to
`reports/_archive/20261228/` with a README (not deleted). The canonical,
post-fix set is regenerated at `reports/economic_sensitivity/`.

### Canonical sensitivity evidence (final)

A full two-preset sweep completed post-`e78035d` (the earlier background
attempts had been reaped). Both presets NEGATIVE: zero_cost best C-001
+1.044107, high_cost best C-006 0.000000 (flat book; best active C-001
-0.403542). All six candidates per preset are PBO-evaluated (6 combinations;
0.1667 and 0.0000). `acceptance.json` was re-derived with the fixed gate
(`9a0290b`): zero_cost 20 passed / 45 failed / 0 not-evaluable, high_cost
17 / 48 / 0, and every PBO check PASSes. `summary.json`/`SENSITIVITY.md` were
re-rendered with the flat-book-aware summarizer (`c57d378`), including the
high_cost cost-floor disclosure. See
`reports/economic_sensitivity/EVIDENCE_NOTES.md` for per-preset provenance;
the zero_cost manifest still carries the pre-`6b6ae99` wording and a re-run is
staged in `reports/economic_sensitivity_zc/`.

Full suite (excluding `tests/test_tournament_pbo.py`): 100%, exit 0.
`tests/test_tournament_pbo.py`: 17/17.
