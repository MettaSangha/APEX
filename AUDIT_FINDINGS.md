# Audit findings — read-only audits

- Delegation: `deleg_aeffb5ee` (two leaf agents: architecture/risk/paper/API;
  tournament/strategy/statistics).
- Date: 2026-12-04. Both audits were read-only; they modified no files and did
  not run servers or long cycles.
- Result: 2 high confirmed, 4 medium confirmed, 6 low/process confirmed,
  1 unverified, plus verified-good behavior.

## Fixed this cycle

| ID | Finding | Severity | Commit |
|---|---|---|---|
| A1 | Sell-side fees were credited instead of debited in `Fill.cash_flow` | High | `809ca10` |
| A2 | Order-ID idempotency ignored the payload fingerprint; a retry could return a fill for a different symbol/quantity | Medium | `d92c92d` |
| T1 | `min_folds` was a no-op when `folds < min_folds`; the multiple-testing gate was silently inert | High | `29b247d` |
| T2 | `_cycle_id` omitted risk/stress/DSR knobs; `resume=True` could replay stale evidence | Medium | `29b247d` |
| T3 | `volatility_target`/`regime_trend` annualized hourly bars with `sqrt(365)` instead of 8760, overstating weights ~4.9x | Medium | `29b247d` |
| T4 | PBO was unevaluable below 4 folds without an explicit status/warning, and low-fold reasons were misattributed | High governance | `8f99145` |
| A4 | `PaperEngine` result lists duplicated fills/orders when a strategy resubmitted the same order ID | Medium | `721c3bd` |
| A3 | Rejected orders persisted as statusless accepted orders; rejections lived only in the in-memory broker list | Medium | `617612b` |

## A3 lifecycle contract (tombstone, not purge)

A3 is implemented as a tombstone contract, not a purge:

- **Order ID is the idempotency key.** The first submission for an ID establishes the order and its terminal outcome. The row is never deleted or overwritten.
- **Terminal states.** The synchronous broker produces exactly one fill per order. `filled` means the order has a fill row and no rejection; `rejected` means it has no fill and carries a rejection reason and timestamp; `accepted` is a non-terminal/legacy state. A ledger with multiple fills for one order is treated as an inconsistency and refused on duplicate resolution. The broker returns a fill or a rejection and never leaves an accepted order visible after a successful terminal commit.
- **Rejections are tombstones.** A rejected order keeps its full original payload, status `rejected`, reason, and rejection timestamp. It has no fill and no cash/position effect. Retaining the row is what lets restart and duplicate-ID resolution distinguish a rejected order from an accepted one, and prevents a later conflicting payload from overwriting the original.
- **Duplicate same ID + same trade payload** (`symbol`, `side`, `quantity`, `order_type`, `limit_price`, `reduce_only`): idempotent. A filled original returns the original fill; a rejected original returns the original rejection; a non-terminal original is refused rather than executed. No new order, fill, cash, or position effect.
- **Duplicate same ID + different trade payload:** conflict. The original wins. The conflicting submission is rejected with the existing "different payload" reason and is never inserted as a second order or executed.
- **Engine result reconciliation.** Duplicate rejection events for one order ID are collapsed in `PaperRunResult.rejections`; a durable rejection wins over a transient conflict, so the original terminal outcome is what the run reports.
- **Restart/recovery.** File-backed ledgers persist terminal status, reason, and rejection timestamp. Reopening must not reset cash, positions, or order outcomes. Legacy statusless orders are migrated to `filled` when they have a fill and to `rejected` with an explicit legacy reason when they do not (fail closed).
- **Atomicity.** A terminal fill commits the order row, fill row, position update, and cash update together; a rejection commits the order tombstone together. A failed terminal commit rolls back and leaves no accepted orphan.
- **Ledger-level guards.** `record_fill` refuses a second fill, an already-filled order, and a fill whose symbol, side, or quantity differs from the order. `record_filled_order` validates the fill before writing. `record_order` is idempotent for an identical accepted payload and raises on a conflicting duplicate. The legacy backfill runs only when the legacy schema lacks the `status` column, so post-migration accepted orders are not re-classified on reopen.
- **Reconciliation.** Every order has exactly one terminal outcome in the synchronous broker. Filled orders have fills; rejected orders have no fills and a reason. Cash equals initial cash plus the sum of fill cash flows; positions equal the sum of signed fill quantities. `get_orders` status agrees with `get_fills`.
- **No execution after rejection.** A rejected ID stays rejected regardless of later price, cash, or funding changes; duplicate resolution uses the original terminal outcome, not revalidation.

The broker exposes `persisted` on each `Rejection`: `True` when the rejection has a durable order tombstone, `False` for transient requests (malformed/hold, conflict, non-terminal duplicate, or terminal-commit failure). The ledger, not the in-memory list, is the source of truth.

## T4 PBO eligibility (explicit and fail closed)

- PBO requires at least four folds. A cycle also requires the configured `min_folds` to be met by the actual fold geometry. Either condition makes PBO not evaluable.
- `run_cycle` records `pbo_status` in the manifest and result with `folds`, `min_folds`, `pbo_min_folds`, `eligible`, `status` (`EVALUABLE`/`NOT_EVALUABLE`), `reason`, and `warnings`. A 2-fold/min_folds=3 cycle says both conditions; a 3-fold/min_folds=3 cycle names only the 4-fold requirement.
- When PBO is not evaluable, the candidate PBO is marked `evaluated=false` and `pbo_eligible=false`; `_statistical_audit` cannot pass; the rejection reason includes `PBO not evaluable: <reason>` instead of a generic statistical failure. The cycle still completes with candidates rejected; no candidate can be promoted.
- Boundaries: 2/3 not evaluable for both reasons, 3/3 not evaluable for PBO only, 3/4 not evaluable for both, 4/3 and 4/4 evaluable. A 400-bar/2-fold/min_folds=3 cycle produces all-rejected candidates with the explicit reason; 174/2 verified.

## Confirmed open (prioritized)

| ID | Finding | Severity | Status | Next |
|---|---|---|---|---|
| A3 | Rejected orders persist as statusless accepted orders; rejections live only in the in-memory broker list | Medium | Fixed (`617612b`) | Tombstone contract, migration guard, ledger guards, restart/conflict/rollback tests, 168/2 verified; no remaining A3 action. |
| T4 | PBO is unevaluable below 4 folds; 2/3-fold overrides can never pass without warning, and the reason is misattributed | High governance | Fixed (`8f99145`) | Explicit cycle `pbo_status`, manifest/result exposure, warnings, fail-closed statistical gate, PBO-not-evaluable rejection reason, 174/2 verified; no remaining T4 action. |
| T5 | Parameter-sensitivity gate vetoes a hypothesis if any variant is invalid in any fold, even when selected variants cover every fold | Medium latent | Fixed (committed `5dc46f1`/`7f2b63d`; merged `2d65bc2`); re-review pending | Sensitivity now uses selected per-fold records with incomplete variants reported as coverage diagnostics, not rejection reasons; T9 fallback edges pinned. |
| T6 | Manifest `fold_results` shows the global winner, not the per-hypothesis selected variants | Low-medium | Fixed (`c1e27ca`, merged) | Per-hypothesis selected fold evidence added to candidates, non-eligible records, and the manifest (`fold_evidence_scope` notes T7 exclusion); T6 test contract passes (14/14 in the PBO file). |
| T7 | Coverage-rejected hypotheses disappear from candidates/ranking/registry; the multiple-testing family shrinks | Low | Merged (`fd9ec85`) with T6/T8; suite green; re-review complete (`docs/T7_T8_REVIEW.md`, 2026-12-21); no open defects | Rejected lifecycle/registry records, full per-fold coverage evidence, non-eligible `rejected_candidates`, reconciled research-universe/MT counts, `sqlite3.Error` retention with `registry_warnings` and `COMPLETED_WITH_REGISTRY_WARNING`, mixed eligible+coverage-rejected test, and the multiple-testing inversion fix; F1 candidate-level MT reason branch and F5 docs/status corrections applied. |
| T8 | Manifest marked `COMPLETED` before evidence writes; registry creation outside the failure handler | Process | Merged (`2d65bc2`); re-review complete (`docs/T7_T8_REVIEW.md`, 2026-12-21); no open defects | Atomic evidence-then-manifest completion and registry warning status are on main; merged with T6/T7 and covered by the T8/T7 tests; T8 is closed for the current scope pending the final full-suite confirmation. |
| T9 | DSR `sr_variance` ignored; unit-variance expected maximum without the Euler-Mascheroni correction, while `apex/validation.py` used the full Lo/Bailey-LdP formula; the value feeds the 0.95 promotion gate | Low methodological | Fixed (`6e003c1`, merged `7266afe`) | Tournament DSR now uses the estimator variance and matches `apex/validation` to 1e-12; T9 test asserts parity, variance/trial sensitivity, and fallback labeling; independent review in `docs/T9_STATISTICAL_REVIEW.md`; residual is monitoring `sr_variance_assumed`, not a known formula defect. |
| A5 | `enforce_exposure_limits` renormalized past `max_weight` when the gross target exceeded cap capacity; short side could also exceed the cap | Low | Fixed (`7a51852`, merged `7aff832`) | Long-only water-fill leaves residual in cash when the cap cannot absorb the target; short side clipped both sides and trimmed. Three regression tests fail on the old implementation and pass on the new. |
| A6 | Registry promotion accepts a self-declared `VALIDATED` status without validation evidence or approver authentication | Low | Open | Add validation evidence/approval gate |
| A7 | Direct `ledger.record_fill` can double-count; fills table had no `UNIQUE(order_id)` | Low | Fixed (`b251d79`, merged `bad83ac`) | Unique index on `fills(order_id)` with a duplicate pre-check; opening a ledger containing duplicates fails closed. Regression test covers DB-level rejection and fail-closed reopen; focused ledger/paper/API/registry suite 47/47. |
| A8 | `order_from_any` had a dead `action` branch | Low | Fixed (`5bc90b1`, merged) | `action` is popped and mapped to `side`, with conflict validation; `tests/test_paper_order_any.py` covers it. |
| A9 | `GET /api/runs` created schema/WAL state on a missing registry | Process | Fixed (`5bc90b1`, merged) | API is read-only; a missing registry is reported via `registry_path`, not created. |
| A10 | Config booleans coerced without type checks; direct `Config` construction bypassed validation | Process | Fixed (`5bc90b1`, merged) | Strict `_bool`/`_int` raise `ConfigError` on non-bool/non-int; constructor validation enforced. |
| A11 | Local API had no bind restriction; `--host` was unrestricted | Low | Fixed (`b251d79`, merged `bad83ac`) | Non-loopback binds refused unless `allow_non_loopback`/`--allow-non-loopback`; loopback (incl. localhost/::1) default. `/api/backtest` is compute-only (synthetic bars, no order placement), so no origin/order-path change was needed. Regression tests cover refusal, opt-in, and loopback detection. |

### T7 implementation/schema note (committed `b846c06`)

- Manifest/result/evidence: `rejected_candidates` carries structured `coverage`
  (all/selected/missing fold IDs, selected count, observed/attempted variant
  IDs, per-fold validity/selected variant/error/first error), a rejected
  lifecycle/registry run, and registry failure/warning metadata; the
  non-eligible rejected section is also written to `evidence/rejected_candidates.json`.
  `research_universe` reconciles eligible/validation-rejected/coverage-rejected
  counts against `hypothesis_count`/`candidate_count`; `multiple_testing`
  carries those counts and excludes coverage-rejected IDs from
  `p_values`/`rejected_holm_bh`.
- Status: `COMPLETED_WITH_REGISTRY_WARNING` when registry warnings exist (with
  rejected candidates retained and `registry_run_id`/`registry_error` recorded);
  `FAILED` on unhandled failures; `COMPLETED` only when the research-universe
  reconciliation passes (the exception handler marks FAILED). The failure
  handler writes manifest status `FAILED`, `failure_reason`, and `completed_at`.
- Multiple-testing semantics: `rejected_holm_bh` lists significant candidates
  (p/q <= alpha); `multiple_testing_rejected` is true when a candidate was not
  evaluated or is not in that significant set. The pipeline treats significant
  candidates as eligible and non-significant/not-evaluated candidates as
  MT-rejected; rejection reasons distinguish "multiple testing: not significant
  after Holm/BH" from "multiple testing not evaluable" and statistical/PBO
  failures. `mt["n_tests"]` includes not-evaluated candidates with p=1.0; an
  explicit evaluable-test count remains a Low residual.

## Verified good

- No live-order, credential, or network path in the inspected files; safety
  allowlist/URL/credential checks are present.
- Limit/slippage/buy-side accounting is correct; over-selling is rejected;
  partial fills are not implemented (documented scope, not an invariant break).
- Ledger-level order-ID idempotency holds; run records are append-only; the API
  reads the registry and runs in-memory synthetic backtests.
- Fold geometry, return derivation, and data-audit fail-closed behavior are
  sound. PBO fails closed below 4 folds; the 1996 2-fold run rejects all
  candidates.
- 5000-bar 6-fold harness: run1/run2 `COMPLETED`, substantive comparison
  equal, raw differences only volatile metadata.

## Not verified

- HTTP API behavior, concurrent registry inserts, and direct `Config`
  construction; no servers were started per audit constraints.
- T5 end-to-end rejection; the real `_cycle_id` resume branch; T9 DSR
  sensitivity.