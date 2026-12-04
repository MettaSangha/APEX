# KNOWN_ISSUES — APEX

Status labels: **Verified** = reproduced and fixed or confirmed good;
**Lead** = audit-reported, not independently reproduced; **Unconfirmed** =
suspected but not demonstrated; **Process** = governance/operational gap.

## Verified and fixed

- **Gapped local range read (fixed).** `load_range` returned 9 bars for a
  10-bar request with one missing bar. It now validates the full regular grid
  and raises `DataFetchError` with expected/actual counts. Regression:
  `tests/test_data.py::test_load_range_rejects_gapped_local_range`.
- **Paper duplicate order ID (fixed).** A repeated `submit_order` with ample
  cash could record a second fill. Order IDs are now idempotent: an existing
  fill is returned without changing cash/position. Commit `b6ac3a1`.
- **Exit cost side (fixed).** A sell-to-close was charged on the buy side.
  The engine now uses the correct exit side. Commit `abcec27`.
- **Data-quality gates and fold-window evidence (implemented).** Fail-closed
  quality checks and effective-window evidence are in place; see
  `tests/test_backtest_regressions.py` and commit `9a91c2e`.
- **Monday-opened 1w grid (fixed).** The weekly grid used an epoch
  Thursday-aligned anchor. `first_grid_bar` now uses Monday 00:00 UTC for
  1w, and `grid_bar_count`, `ensure_complete`, and `_count_for_range` use
  it. Commit `b420636`; regressions include positive, non-Monday negative,
  `load_range`, and `_count_for_range` cases.

## Leads and open risks

1. **`assess_quality` window-blindness (Lead, medium).** The audit reports that
   `assess_quality` has no requested-window parameter, so an 8-bar frame for a
   10-bar request can report `passed=True`. Not independently reproduced in
   this cycle. Next: add a focused test with an explicit expected row count and
   decide the API (expected_rows/window) before changing behavior.

2. **2-fold/600-bar tournament stall (Not reproduced, low/medium).** An
   earlier long-running 2-fold/600-bar cycle was killed without a stack. A
   bounded 600-bar/2-fold run (2 symbols, 1h, seed 20261204,
   `min_test_bars=100`, `embargo=24`, `bootstrap_n=100`) completed in
   27.31s with status `COMPLETED`, no coverage rejections, and all six
   candidates `REJECTED`. The earlier 90s kill is not reproduced; it may have
   been a different configuration or resource contention. The repro evidence is
   committed at `c0056d1` in `reports/apex_600_repro/`.

3. **Rejected paper orders persist without fills (Lead, low/medium).** A price
   resolution failure leaves an order row in the ledger with no fill. The ledger
   is append-only, so this may be intentional audit history. Next: decide the
   contract (tombstone/status/purge) and add a test before changing it.

4. **Architecture/risk/API audit in progress (Process, high).** Two read-only
   agents were dispatched under `deleg_aeffb5ee` (`sa-0-c6c7f9b1`,
   `sa-1-11e0024d`); results are pending. The prior interrupted audit found
   the paper-order-ID defect, now fixed by `b6ac3a1`. Acceptance: final
   file/line findings, severity, reproduction; no modifications.

5. **Tournament/strategy-evaluation audit in progress (Process, high).** One
   read-only agent was dispatched under the same delegation; results are
   pending. Acceptance: final findings and the 2-fold/600-bar repro result.

6. **Active 5000-bar 6-fold determinism harness (Process, medium).**
   `reports/run_larger_experiment.py` (committed at `7a38aab`) is running as
   PID 23064; run1 is COMPLETED at 21:19:49Z, run2 is RUNNING, and no
   comparison exists. It consumes CPU/memory and is slowing full-suite runs.
   Preserve the partial evidence while it runs; decide whether to let it
   finish or stop/restart it. It is not a correctness blocker.

7. **Large 1996 evidence commit (Process, low).** `bc74a0f` adds manifests,
   candidates, SQLite files, and a summary; the summary is the primary artifact.
   Raw evidence is intentionally retained. If repository size becomes a
   concern, move raw artifacts out of tracked history or use an evidence
   store.

8. **Untracked IDE/evidence artifacts (Process, low).** `.idea/workspace.xml`
   and the harness evidence directory are untracked. Preserve the locked
   evidence while the harness runs; do not mix diagnostics into source
   commits.

9. **CRLF warnings (Process, low).** Some test/source files show CRLF/LF
   conversion warnings; `b420636` touched `store.py` and `test_data.py`.
   Normalize in a dedicated line-ending commit if the project policy is LF.

## Known scope gaps

- Continuous research scheduling, monitoring, performance attribution, and
  dashboard exploration are not complete.
- Independent risk approval workflows and production recovery are not complete.
- No live trading, no capital allocation, and no verified performance claims
  are permitted.
- The §182 HARD HOLD remains active for SoloEmpire commercial/financial
  actions.