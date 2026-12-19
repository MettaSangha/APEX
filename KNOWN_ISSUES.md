# KNOWN_ISSUES — APEX

Status labels: **Verified** = reproduced and fixed or confirmed good;
**Lead** = audit-reported, not independently reproduced; **Unconfirmed** =
suspected but not demonstrated; **Process** = governance/operational gap.

> **Historical snapshot — not current.** This file records the original
> `C:/Users/metta/Desktop/APEX` worktree at commit `617612b` (branch
> `fix/a3-order-lifecycle`). The cleanroom PR #5 is the current work; its
> verification is in `docs/CURRENT_PR5.md`, `docs/DEVELOPMENT_LEDGER.md`, and
> the PR #5 body. Historical counts such as 168/2 and 240/238 are not the
> current cleanroom result. Cleanroom PR #5 supersedes the assess_quality /
> `Panel.quality` entries below: `Panel.quality` now supports
> `expected_rows`/`expected_timeframe` (see `docs/CURRENT_PR5.md`).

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
- **Paper sell-fee sign (fixed).** `Fill.cash_flow` added fees to sells, so
  each sell overstates cash by `2*fees`. It now subtracts fees for buys and
  sells; a 100bp buy/sell pair leaves cash 2.0 lower. Commit `809ca10`.
- **Order-ID payload fingerprint (fixed).** A resubmission with a different
  symbol/side/quantity/limit price returned the original fill or executed the
  modified order. It now returns a rejection. Commit `d92c92d`.
- **Paper engine result dedupe (fixed).** Resubmitting the same order ID
  inflated `result.fills`/`result.orders` while the ledger stayed correct.
  Result lists are now deduplicated by order ID. Commit `721c3bd`.
- **Tournament validation gates (fixed).** `multiple_testing` fails closed
  when a family is unevaluable; `_cycle_id` includes risk/stress/DSR knobs;
  hourly volatility uses 8760 periods. Commit `29b247d`.
- **Paper order lifecycle (fixed, A3).** Rejected orders persist as terminal
  tombstones with a reason and timestamp; legacy statusless no-fill orders
  migrate to `rejected` without re-classifying post-migration accepted rows;
  `record_fill` refuses duplicate/mismatched fills; malformed engine
  candidates keep unique rejection IDs. Commit `617612b`. Full suite 168/2.
- **assess_quality window blindness (fixed).** Optional `expected_rows`
  total-row contract; partial/trailing/extra frames fail closed; NumPy
  integers accepted; bool/non-integral/negative rejected. Regressions:
  `tests/test_backtest_regressions.py::test_assess_quality_fails_closed_on_partial_window`
  and `::test_assess_quality_expected_rows_contract_edges`. Commits `114fac7`
  (fix) and `5f83b59` (hardening). Independent review: approve with notes
  (no blocking change). Residual: count, not window identity; engine/backtest
  `Panel.quality()` window-blind by design. Full suite 240 collected / 2
  skipped / 238 passed; module 17/17.

## Leads and open risks

1. **`assess_quality` window blindness (closed; residual).** Fixed by
  `114fac7`/`5f83b59`: `assess_quality` accepts an optional `expected_rows`
  total-row contract (including NumPy integers) and fails closed on
  partial/trailing/extra frames; bool/non-integral/negative values fail closed.
  Regressions: `test_assess_quality_fails_closed_on_partial_window` and
  `test_assess_quality_expected_rows_contract_edges`. Independent review:
  approve with notes; no blocking change. Residual: the check is a row count,
  not a window identity (a same-length wrong window can pass); the
  engine/backtest `Panel.quality()` remains window-blind by design (pre-existing;
  `build_panel` refuses silent drops). See Verified.

2. **2-fold/600-bar tournament stall (Not reproduced, low/medium).** An
   earlier long-running 2-fold/600-bar cycle was killed without a stack. A
   bounded 600-bar/2-fold run (2 symbols, 1h, seed 20261204,
   `min_test_bars=100`, `embargo=24`, `bootstrap_n=100`) completed in
   27.31s with status `COMPLETED`, no coverage rejections, and all six
   candidates `REJECTED`. The earlier 90s kill is not reproduced; it may have
   been a different configuration or resource contention. The repro evidence is
   committed at `c0056d1` in `reports/apex_600_repro/`.

3. **Rejected paper orders (closed by A3, `617612b`).** The earlier
   price-resolution lead is handled by the tombstone contract: a
   price-resolution rejection is persisted with a reason and timestamp;
   legacy statusless no-fill orders migrate to `rejected`; and a rejected ID
   cannot later execute. Residual: low-level `record_order` does not
   resurrect terminal orders; partial fills are not implemented.

4. **Architecture/risk/API audit — COMPLETED.** Findings are in
   `AUDIT_FINDINGS.md`. A1/A2/A3/A4 are fixed; A5-A11 remain open. The audit
   was read-only and did not modify files.

5. **Tournament/strategy-evaluation audit — COMPLETED.** T1/T2/T3 are fixed;
   T4-T9 remain open (`AUDIT_FINDINGS.md`). The 2-fold/600-bar repro was
   completed at 27.31s with all candidates rejected.

6. **5000-bar 6-fold determinism harness — DONE.** run1/run2 COMPLETED, the
   substantive comparison is equal, and raw differences are only volatile
   metadata. Evidence is committed at `793dd00`; the harness is no longer
   consuming CPU/memory.

7. **Large 1996 evidence commit (Process, low).** `bc74a0f` adds manifests,
   candidates, SQLite files, and a summary; the summary is the primary artifact.
   Raw evidence is intentionally retained. If repository size becomes a
   concern, move raw artifacts out of tracked history or use an evidence
   store.

8. **Untracked `.idea/` (Process, low).** Only the IDE workspace remains
   untracked; harness and 600-bar evidence are committed (`793dd00`,
   `c0056d1`). Preserve user files; do not mix diagnostics into source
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