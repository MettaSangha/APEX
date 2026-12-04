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

## Leads and open risks

1. **`assess_quality` window-blindness (Lead, medium).** The audit reports that
   `assess_quality` has no requested-window parameter, so an 8-bar frame for a
   10-bar request can report `passed=True`. Not independently reproduced in
   this cycle. Next: add a focused test with an explicit expected row count and
   decide the API (expected_rows/window) before changing behavior.

2. **Valid Monday-opened 1w series rejected (Lead, medium).** The audit reports
   `ensure_bars`/`ensure_complete` rejects a correct Monday-opened 1w series
   while `fetch_range` accepts it. Not independently reproduced. Next:
   reproduce with a Monday-opened 1w frame, inspect the grid alignment, and add
   a regression or a precise rejection reason.

3. **2-fold/600-bar tournament stall (Unconfirmed, medium).** An earlier
   long-running 2-fold/600-bar cycle was killed without a stack. The 900-bar
   1996 reproduction completed with all candidates rejected. Next: run a
   bounded 600-bar/2-fold cycle with a hard timeout and faulthandler stack
   capture; record runtime and stack if it hangs.

4. **Rejected paper orders persist without fills (Lead, low/medium).** A price
   resolution failure leaves an order row in the ledger with no fill. The ledger
   is append-only, so this may be intentional audit history. Next: decide the
   contract (tombstone/status/purge) and add a test before changing it.

5. **Architecture/risk/API audit incomplete (Process, high).** The interrupted
   audit produced a confirmed paper-order-ID defect and evidence of a
   rejection-time order row, but no final report. Complete with a read-only
   sandbox and hard timeout.

6. **Tournament/strategy audit incomplete (Process, high).** The audit was
   interrupted during exploration. No final findings. Complete with a bounded
   static review and a small reproduction set.

7. **Large 1996 evidence commit (Process, low).** `bc74a0f` adds manifests,
   candidates, SQLite files, and a summary; the summary is the primary artifact.
   Raw evidence is intentionally retained. If repository size becomes a
   concern, move raw artifacts out of tracked history or use an evidence
   store.

8. **Untracked diagnostics (Process, low; quarantined).** `reports/apex_larger_evidence/` and `reports/run_larger_experiment.py` were diagnostic artifacts; they were moved to the scratch quarantine on 2026-12-04 after the diagnostic process stopped. Do not mix new diagnostics into source commits.

9. **CRLF warnings (Process, low).** Some test/source files show CRLF/LF
   conversion warnings. Normalize in a dedicated line-ending commit if the
   project policy is LF.

## Known scope gaps

- Continuous research scheduling, monitoring, performance attribution, and
  dashboard exploration are not complete.
- Independent risk approval workflows and production recovery are not complete.
- No live trading, no capital allocation, and no verified performance claims
  are permitted.
- The §182 HARD HOLD remains active for SoloEmpire commercial/financial
  actions.