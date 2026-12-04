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
| A4 | `PaperEngine` result lists duplicated fills/orders when a strategy resubmitted the same order ID | Medium | `721c3bd` |

## Confirmed open (prioritized)

| ID | Finding | Severity | Status | Next |
|---|---|---|---|---|
| A3 | Rejected orders persist as statusless accepted orders; rejections live only in the in-memory broker list | Medium | Open | Decide tombstone/status/purge; add reconciliation test |
| T4 | PBO is unevaluable below 4 folds; 2/3-fold overrides can never pass without warning, and the reason is misattributed | High governance | Open | Explicit config warning and PBO-not-evaluable rejection reason |
| T5 | Parameter-sensitivity gate vetoes a hypothesis if any variant is invalid in any fold, even when selected variants cover every fold | Medium latent | Open | Gate on selected variants/complete coverage |
| T6 | Manifest `fold_results` shows the global winner, not the per-hypothesis selected variants | Low-medium | Open | Add per-hypothesis fold table |
| T7 | Coverage-rejected hypotheses disappear from candidates/ranking/registry; the multiple-testing family shrinks | Low | Open | Emit rejected lifecycle records |
| T8 | Manifest marked `COMPLETED` before evidence writes; registry creation outside the failure handler | Process | Open | Atomic completion/cleanup |
| T9 | DSR `sr_variance` fallback; pooled per-fold variants; `n_trials=16` | Low methodological | Unverified | Document approximation or pass observed variance |
| A5 | `enforce_exposure_limits` can exceed `max_weight` after renormalization | Low | Open | Reorder clip/normalize or document |
| A6 | Registry promotion accepts a self-declared `VALIDATED` status without validation evidence or approver authentication | Low | Open | Add validation evidence/approval gate |
| A7 | Direct `ledger.record_fill` can double-count; fills table has no `UNIQUE(order_id)` | Low | Open | Add constraint/guard |
| A8 | `order_from_any` has a dead `action` branch | Low | Open | Fix condition |
| A9 | `GET /api/runs` creates schema/WAL state on a missing registry | Process | Open | Read-only API registry or document |
| A10 | Config booleans coerced without type checks; direct `Config` construction bypasses validation | Process | Open | Add type checks/`__post_init__` |
| A11 | Local API has no auth/origin check; `--host` is unrestricted | Low/UNVERIFIED | Open | Bind loopback/auth docs |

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