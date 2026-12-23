# VERIFICATION_REPORT — APEX

Last updated: 2026-12-04 (Haiti Standard Time, UTC-05:00)
Repository: `C:/Users/metta/Desktop/APEX`
Branch: `fix/a3-order-lifecycle` (not merged to main)
Last code commit: `8f99145` — "Make PBO eligibility explicit and fail closed"
Prior code commits: `617612b` (A3 order lifecycle), `721c3bd` (engine result
  dedupe), `d92c92d` (order-ID fingerprint), `29b247d` (tournament validation
  gaps), `809ca10` (paper sell-fee sign), `793dd00` (larger 6-fold
  reproducibility), `b420636` (1w grid), `7a38aab` (harness), `bc74a0f`
  (1996 evidence), `f5c7f26` (load_range)
Last evidence commit: `c0056d1` — “Add bounded 600-bar/2-fold tournament
  repro evidence”
Last documentation commit: `9df6720`

## Full-suite results

Command:

```bash
PYTHONPATH=src pytest -q -o addopts=
```

Last full run at `8f99145`: **174 passed, 2 skipped** (51.99s, rc 0).
Earlier runs: `617612b` — 168/2 (45.75s, rc 0, A3); `721c3bd` — 146/2
(26.50s, rc 0, pre-A3); `f5c7f26` — 132/2 (25.08s); `bc74a0f` — 132/2
(28.71s, evidence-only commit); `b420636` — 136/2 (38.87s, 1w grid). The
`8f99145` run adds the T4 PBO-eligibility tests; focused
`tests/test_data.py`: 20 passed (4.78s).

## Verified fixes and regressions

### 1. Gapped local data range

- Before: `load_range` returned 9 bars for a requested 10-bar range with one
  missing bar, because it only checked that the first/last bars were inside
  the range.
- After: `load_range` validates the complete regular grid via
  `ensure_complete` and raises `DataFetchError` with expected/actual counts.
- Regression: `tests/test_data.py::test_load_range_rejects_gapped_local_range`
  (9-of-10 local range raises).
- Verification: focused test passes; full suite 132/2.
- Repro: build a 9-of-10 local 1h range, call `load_range` over the full
  10-bar range; expect `DataFetchError`.

### 2. Paper order-ID idempotency

- Before: a repeated `submit_order` with ample cash could record a second fill:
  cash 8,000 instead of 9,000, position 20 vs 10, 2 fills vs 1, 1 order.
- After: an existing fill is returned before execution; cash 9,000, position
  10, 1 fill, 1 order.
- Regression: `tests/test_paper_accounting.py::test_duplicate_order_id_is_idempotent`.
- Commit: `b6ac3a1`.

### 3. Exit cost side

- Before: a sell-to-close was charged on the buy side.
- After: the exit uses the opposite side from the opening position.
- Regression: `tests/test_cost_exit_side.py`; commit `abcec27`.
- Evidence: old engine calls `[1, 1]`/`[-1, -1]`; fixed calls
  `[1, -1]`/`[-1, 1]`; exit fee changes from `10.228715` to `10.210320` in
  the reproduced case.

### 4. 1996 anomaly evidence

Committed at `bc74a0f` as `reports/apex_1996_evidence/SUMMARY.md` and the raw
manifests/candidates/SQLite. Key reported facts:

- The historical `19.957602763264717` is the equal-weight baseline (V-BASELINE)
  fold 2 on the legacy 100-bar final fold, not a candidate.
- The corrected pipeline reproduces `19.957692436830026` (delta `8.967e-05`).
- All six candidates are `REJECTED` in both historical and current runs.
- The default balanced 2-fold final fold gives baseline Sharpe `8.4867`, not
  `19.96`; the anomaly is fold-grid dependent.
- The current return derivation emits 99 returns for a 100-bar window, matching
  the old arrays; the residual difference is panel/backtest drift, not an
  N-vs-N−1 artifact.

This is a committed evidence summary, not an independent re-run in this cycle.
The raw manifests are retained for replay. The commit is evidence-heavy
(54k insertions) and should be split or archived if repository size becomes a
concern.

### 5. Monday-opened 1w grid

- Before: `grid_bar_count`, `ensure_complete`, and `_count_for_range` used an
  epoch Thursday-aligned weekly grid; the audit reported that a valid
  Monday-opened 1w series was rejected.
- After: `first_grid_bar` adds a four-day Monday anchor for
  `timeframe_ms == 604_800_000`, and all three consumers use it.
- Regression: `test_monday_opened_1w_grid_is_complete`,
  `test_load_range_accepts_monday_opened_1w`,
  `test_1w_grid_rejects_non_monday_timestamp`, and
  `test_count_for_range_uses_monday_1w_grid`.
- Commit: `b420636`.
- Verification: focused data tests 20/20; full suite 136/2. Direct check:
  `first_grid_bar(START, 1w) == 1704067200000`, grid count 1,
  `ensure_complete` True, and `load_range` returns one bar.

### 6. Bounded 600-bar/2-fold tournament reproduction

- Config: 600 bars, 2 symbols (BTC/USD, ETH/USD), 1h, seed 20261204,
  folds 2, `min_test_bars=100`, `embargo=24`, `bootstrap_n=100`,
  `bootstrap_block=24`, cost stress 2.0, `min_validation_dsr=0.95`,
  `max_pbo=0.5`, `max_drawdown=-0.2`, `min_fold_sharpe=-0.5`,
  `allow_paper_trading=False`, `approve_for_review=False`.
- Result: rc 0, 27.31s (32.08s wall), status `COMPLETED`,
  `completed_at=2026-12-04T21:24:43.383014Z`; folds [200,400) and [400,600),
  train_end 176/376, embargo 24; no coverage rejections; all six candidates
  `REJECTED`. Fold 1 test Sharpe 1.5159 (baseline 0.4955), fold 2 0.9305
  (baseline 1.2696); selections V-001-03 and V-001-02.
- Manifest: `reports/apex_600_repro/manifest.json` (committed at `c0056d1`);
  full evidence and `SUMMARY.md` are in the same directory.
- Interpretation: the earlier 90s kill is not reproduced with this
  configuration; it may have been a different configuration or resource
  contention. The pipeline completes and rejects all candidates in 27.31s.
  The manifest records `min_folds=3` while the run used 2 folds; this is a
  reproducibility check, not a min-folds-3 promotion.

### 7. Paper sell-fee sign

- Before: `Fill.cash_flow` returned `sign*(notional+fees)`, so a sell added
  the fee. A 100bp buy/sell round trip left cash `100000.0` instead of
  `99998.0`.
- After: `sign*notional - fees`; the same round trip leaves `99998.0`.
- Regression: `tests/test_paper_accounting.py::test_buy_and_sell_fees_are_both_debited`.
- Commit: `809ca10`. Paper suite 16/16 at that point; full suite 146/2.

### 8. Order-ID payload fingerprint and engine result dedupe

- Before: a same-ID order for a different symbol/quantity returned the first
  fill (`BTC 1.0`) or executed the modified order. `PaperEngine` result lists
  duplicated fills/orders on resubmission while the ledger stayed correct.
- After: `_same_paper_order` compares symbol, side, quantity, order type,
  limit price, and reduce-only; a mismatch returns a rejection. `PaperEngine`
  deduplicates result fills/orders by order ID.
- Regressions: `test_order_id_reuse_with_different_symbol_is_rejected`,
  `test_paper_engine_deduplicates_idempotent_resubmissions`, and the existing
  idempotency test.
- Commits: `d92c92d`, `721c3bd`.

### 9. Tournament validation gates

- `multiple_testing` returns `evaluated=False` and `not_evaluated` when a
  candidate has fewer than `min_folds` or zero variance; the pipeline rejects
  all candidates instead of letting the gate pass.
- `_cycle_id` now includes `min_folds`, cost stress, DSR/PBO/risk limits, so
  `resume=True` cannot replay a manifest under different gates.
- `volatility_target`/`regime_trend` use `PERIODS_PER_YEAR=8760` for hourly
  bars, correcting the ~4.9x oversized weights from `sqrt(365)`.
- Regressions: `tests/test_audit_fixes.py` (4 tests); full suite 146/2.
- Commit: `29b247d`.

### 10. 5000-bar 6-fold determinism harness

- run1 `COMPLETED` at 2026-12-04T21:19:49Z; run2 `COMPLETED` at
  2026-12-04T21:30:43Z.
- Substantive comparison: equal; normalised differences: none.
- Raw differences: 18 volatile metadata paths (run IDs, registry IDs, cycle
  IDs, timestamps, output/registry paths).
- Evidence: `reports/apex_larger_evidence/`; commit `793dd00`.
- The harness is no longer running or consuming CPU.

### 11. A3 order lifecycle and ledger hardening

- Before: rejected orders persisted as statusless accepted orders or lived
  only in the in-memory broker list; a legacy migration re-classified
  post-migration accepted orders; `record_fill` could append a second fill;
  malformed engine candidates collapsed into one rejection.
- After: rejected orders are terminal tombstones with status, reason, and
  timestamp; duplicate same-ID/same-payload is idempotent, a different
  payload is a conflict, and restart preserves the terminal outcome. The
  migration backfill runs only when the legacy schema lacks the `status`
  column. `record_fill` refuses a second or mismatched fill,
  `record_filled_order` validates before writing, and malformed candidates
  receive unique synthetic rejection IDs.
- Regressions: `tests/test_paper_order_lifecycle.py` (tombstone persistence,
  restart, conflict, duplicate, rollback, ledger API) and
  `tests/test_paper_accounting.py::test_engine_preserves_multiple_malformed_candidates`.
- Verification: targeted 39 passed; full suite **168 passed, 2 skipped**
  (45.75s) at `617612b`.
- Invariants: one terminal outcome per order; rejected IDs never execute;
  cash/positions reconcile to fills; a failed terminal commit leaves no
  accepted or fill orphan.
- Residual/uncertainties: partial fills are not implemented; the
  intermediate-schema migration edge is not reachable from the documented
  legacy/new schemas; low-level `record_order` no-ops on a same-payload
  terminal row (documented, does not resurrect it).

### 12. T4 PBO eligibility and fail-closed cycles

- Before: `probability_of_backtest_overfitting` returned `evaluated=False`
  for fewer than four folds, but the candidate gate used only
  `pbo <= max_pbo`; a 2/3-fold cycle could be rejected with a generic
  statistical/risk reason, and a fold/min_folds mismatch had no explicit
  status. There was no cycle-level PBO eligibility field.
- After: `_pbo_status(folds, min_folds)` returns `eligible`, `status`
  (`EVALUABLE`/`NOT_EVALUABLE`), a `reason` naming every failed condition
  (`fewer than 4 folds`, `fewer than min_folds (N)`), and warnings.
  `run_cycle` records `pbo_status` and `validation` in the manifest and
  returns them. The candidate PBO is augmented with `folds`, `min_folds`,
  `pbo_min_folds`, and `pbo_eligible`; when not eligible, `evaluated=false`
  and the PBO reason override. `_statistical_audit` requires both
  `pbo.evaluated` and `pbo.pbo_eligible`, so even `max_pbo >= 1.0` cannot
  promote a low-fold candidate. The rejection reason includes
  `PBO not evaluable: ...` and the other failed checks.
- Tests: `_pbo_status` boundaries (2/3, 3/3, 3/4, 4/3, 4/4) and a
  400-bar/2-fold/min_folds=3 end-to-end cycle asserting the manifest/result
  status, all-candidate rejection, candidate PBO `evaluated=false` /
  `pbo_eligible=false`, and the explicit reason.
- Verification: 6 T4 tests; full suite **174 passed, 2 skipped** (51.99s) at
  `8f99145`.
- Invariants: no low-fold candidate can pass PBO; the reason is explicit;
  the cycle remains evidence-preserving and does not fabricate a PBO value.
- Residual/uncertainties: the 3-fold/min_folds=3 end-to-end path is covered
  by the `_pbo_status` boundary test and the same candidate code path, not a
  separate full-cycle run; a full 3-fold cycle would be slower and did not
  change the status logic. The 4-fold/min_folds>4 case is covered by the
  boundary test, not end-to-end.

## Worktree isolation evidence

A linked worktree proof was run at `054ce6e`: `apex_wt_verify` on
`verify/isolation-proof`, commit `fe22e33`, with the worktree top-level and
branch matching the expected values. Main HEAD stayed `054ce6e` and main status
contained only the pre-existing modifications. The worktree and branch were
removed after the proof. The proof commit exists only in the removed worktree,
not in main.

## Unverified / not claimed

- The audits are complete; findings are in `AUDIT_FINDINGS.md`. T5 end-to-end,
  the real `_cycle_id` resume branch, T9 DSR sensitivity, HTTP behavior,
  concurrent registry inserts, and direct `Config` construction remain
  unverified.
- The 2-fold/600-bar stall is not reproduced in a bounded 27.31s run; the
  900-bar 1996 reproduction also completed with all candidates rejected. The
  earlier 90s kill may have been a different config or resource contention.
- The `assess_quality` window-blindness remains an open lead. The
  Monday-opened 1w rejection is fixed by `b420636`.
- The 5000-bar 6-fold harness is DONE: run1/run2 COMPLETED, substantive
  comparison equal, raw differences only volatile metadata; see section 10.
  Its evidence is committed at `793dd00`.
- No full-cycle performance claim, no live-trading claim, and no SoloEmpire
  commercial/financial action is made.
- The §182 HARD HOLD remains active for SoloEmpire.

## Reproduction commands

```bash
# Full suite
PYTHONPATH=src pytest -q -o addopts=

# Data gap regression
PYTHONPATH=src pytest -q -o addopts= tests/test_data.py::test_load_range_rejects_gapped_local_range

# Monday-opened 1w grid regressions
PYTHONPATH=src pytest -q -o addopts= tests/test_data.py -k "1w or monday or count_for_range"

# Paper order-ID idempotency and payload fingerprint
PYTHONPATH=src pytest -q -o addopts= tests/test_paper_accounting.py

# A3 order lifecycle, tombstones, restart, rollback, and ledger guards
PYTHONPATH=src pytest -q -o addopts= tests/test_paper_order_lifecycle.py tests/test_paper_accounting.py

# T4 PBO eligibility boundaries and a fail-closed 2-fold cycle
PYTHONPATH=src pytest -q -o addopts= tests/test_tournament_pbo.py

# Tournament validation gates
PYTHONPATH=src pytest -q -o addopts= tests/test_audit_fixes.py

# 1996 evidence bundle (regenerates reports/apex_1996_evidence)
python3 run_repro_1996.py
```
## 2026-12-23 — CI gates and main protection

- PR #7 run `51251429328`: ruff pass 48s, pytest pass 5m43s.
- PR #8 run `51254141806`: ruff pass 37s, pytest pass 8m42s.
- PR #9 run `51254149852`: ruff pass 39s, pytest pass 7m5s.
- Branch protection on main: required checks `ruff` and `pytest (full suite)` (strict), 1 PR approval, dismiss stale reviews, conversation resolution required, no force-push/delete; `enforce_admins=false` (owner bypass).
- Local segmented full suite: 322 total, 317 passed, 5 skipped, 0 failed/errors.
- PR #7/#8 contain no weakened assertions; PR #9 is docs/reports only.

## 2026-12-23 — PR #9 merge and PR #5/#6 decisions

- PR #9 merged `4cfab28`; main CI `51259172558` green (ruff 33s, pytest 8m40s); PR CI `51257824564` green (ruff 43s, pytest 7m52s). Independent review APPROVE; admin merge used only because GitHub blocks self-review of the PR author.
- PR #5 review BLOCK (order_from_any broken, allowlist bypass, CI-gate downgrade, merge conflicts); not merged.
- PR #6 merge requires 14-file conflict resolution (no test files; 71 main-only / 67 branch-only commits); not merged.
