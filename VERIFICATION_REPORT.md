# VERIFICATION_REPORT — APEX

Last updated: 2026-12-04 (Haiti Standard Time, UTC-05:00)
Repository: `C:/Users/metta/Desktop/APEX`
Branch: `main`
Last code commit: `f5c7f26` — “Fail closed on incomplete local data ranges”
Last evidence commit: `bc74a0f` — “Add verified 1996 anomaly evidence and reproduction harness”

## Full-suite results

Command:

```bash
PYTHONPATH=src pytest -q -o addopts=
```

Last full run at `f5c7f26`: **132 passed, 2 skipped** (25.08s, rc 0).
The `bc74a0f` commit adds evidence files only and does not modify source;
no new test is expected, but the evidence-only commit has not been re-run in
this cycle.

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

## Worktree isolation evidence

A linked worktree proof was run at `054ce6e`: `apex_wt_verify` on
`verify/isolation-proof`, commit `fe22e33`, with the worktree top-level and
branch matching the expected values. Main HEAD stayed `054ce6e` and main status
contained only the pre-existing modifications. The worktree and branch were
removed after the proof. The proof commit exists only in the removed worktree,
not in main.

## Unverified / not claimed

- The architecture/risk/API and tournament/strategy audits were interrupted;
  no final reports exist. The paper-order-ID finding was confirmed from the
  audit transcript and independently reproduced.
- The 2-fold/600-bar tournament stall is unconfirmed; the 900-bar 1996
  reproduction completed with all candidates rejected.
- The `assess_quality` window-blindness and Monday-opened 1w rejection are
  audit-reported leads, not independently reproduced.
- No full-cycle performance claim, no live-trading claim, and no SoloEmpire
  commercial/financial action is made.
- The §182 HARD HOLD remains active for SoloEmpire.

## Reproduction commands

```bash
# Full suite
PYTHONPATH=src pytest -q -o addopts=

# Data gap regression
PYTHONPATH=src pytest -q -o addopts= tests/test_data.py::test_load_range_rejects_gapped_local_range

# Paper order-ID idempotency
PYTHONPATH=src pytest -q -o addopts= tests/test_paper_accounting.py::test_duplicate_order_id_is_idempotent

# 1996 evidence bundle (regenerates reports/apex_1996_evidence)
python3 run_repro_1996.py
```