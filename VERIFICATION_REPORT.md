# VERIFICATION_REPORT — APEX

Last updated: 2026-12-04 (Haiti Standard Time, UTC-05:00)
Repository: `C:/Users/metta/Desktop/APEX`
Branch: `main`
Last code commit: `b420636` — “Align weekly grid with Monday-opened Binance candles”
Prior code commits: `7a38aab` (harness), `3d89cbf` (docs), `bc74a0f` (1996 evidence), `f5c7f26` (load_range)
Last evidence commit: `bc74a0f` — “Add verified 1996 anomaly evidence and reproduction harness”
Last documentation commit: `3d89cbf`

## Full-suite results

Command:

```bash
PYTHONPATH=src pytest -q -o addopts=
```

Last full run at `b420636`: **136 passed, 2 skipped** (38.87s, rc 0);
focused `tests/test_data.py`: **20 passed** (4.78s).
Earlier runs: `f5c7f26` — 132/2 (25.08s); `bc74a0f` — 132/2 (28.71s,
evidence-only commit). The `b420636` run includes the 1w grid work.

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

## Worktree isolation evidence

A linked worktree proof was run at `054ce6e`: `apex_wt_verify` on
`verify/isolation-proof`, commit `fe22e33`, with the worktree top-level and
branch matching the expected values. Main HEAD stayed `054ce6e` and main status
contained only the pre-existing modifications. The worktree and branch were
removed after the proof. The proof commit exists only in the removed worktree,
not in main.

## Unverified / not claimed

- The architecture/risk/API and tournament/strategy audits are in progress
  (two read-only agents dispatched); results are pending. The paper-order-ID
  finding was confirmed and fixed.
- The 2-fold/600-bar stall is not reproduced in a bounded 27.31s run; the
  900-bar 1996 reproduction also completed with all candidates rejected. The
  earlier 90s kill may have been a different config or resource contention.
- The `assess_quality` window-blindness remains an open lead. The
  Monday-opened 1w rejection is fixed by `b420636`.
- The 5000-bar 6-fold determinism harness is still RUNNING: run1 COMPLETED at
  21:19:49Z, run2 RUNNING, no comparison. Its result is not available.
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

# Paper order-ID idempotency
PYTHONPATH=src pytest -q -o addopts= tests/test_paper_accounting.py::test_duplicate_order_id_is_idempotent

# 1996 evidence bundle (regenerates reports/apex_1996_evidence)
python3 run_repro_1996.py
```