# DECISIONS — APEX

Record why the repository behaves as it does. Prefer small, reversible,
evidence-backed decisions. A decision is not a waiver of the scientific or
safety constraints.

| Decision | Rationale | Status |
|---|---|---|
| Paper trading only; no live orders or capital allocation | Hard safety boundary; no verified execution path exists. | Active |
| Binance.US spot, public data only | Scope and licensing; no private/secret data. | Active |
| Top-10 universe selected point-in-time | Avoid lookahead and survivorship; eligibility must be known at decision time. | Active |
| Fail-closed data reads | A partial/gapped frame must not silently become a backtest input. | Implemented (`f5c7f26`) |
| `load_range` validates the full regular grid | The old read path returned 9 bars for a 10-bar gapped request. | Implemented |
| Exit cost uses the opposite side for sells | A close-to-flat sell is a sell, not a buy; the old ledger charged the wrong side. | Implemented (`abcec27`) |
| Paper order IDs are idempotent | A repeated submit must not double-fill a position; return the original fill. | Implemented (`b6ac3a1`) |
| No weakening of tests or thresholds | Validation is the product; passing by lowering bars is invalid. | Active |
| Isolated worktrees and read-only audit sandboxes | Prevent concurrent writes and unauthorized edits. | Enforced for writes; audits need a stronger sandbox |
| Keep existing architecture unless a defect is demonstrated | Avoid premature abstraction and redundant rewrites. | Active |
| Evidence over performance claims | A profitable backtest is not proof; negative results are assets. | Active |
| The 1996 19.96 is a short-window baseline statistic, not a candidate edge | The committed evidence shows the baseline fold 2, candidate rejection, and fold-grid dependence. | Recorded (`bc74a0f`) |
| Weekly grid uses Monday 00:00 UTC for 1w | Binance 1w candles open Monday; the epoch grid is Thursday. | Implemented (`b420636`) |

| Wave 0 hardening before expansion | Reproduced defects in config validation, promotion, sensitivity, completion/resume, and cycle statistics (A10, A6, T5, T8, T4/T7/T9/T6) threatened research integrity; each fix required regression tests and independent adversarial ACCEPT. | Implemented (`f6383fd`..`fdf1819`), suite 272/2 |
| Tombstones for attempted hypotheses | Coverage-rejected hypotheses must remain in candidates, registry, and the multiple-testing family; vanishing attempts understate multiplicity. | Implemented (`fdf1819`) |
| Unevaluable statistics are null | A float sentinel can read as a pass downstream; unevaluable DSR/PBO serialize as `null` and fail gates closed. | Implemented (`7d2ecce`, `fdf1819`) |
| Attestation is not authentication | Registry separation of duties enforces distinct attested strings; claiming authenticated identity would overstate the guarantee. | Active |

## Rejected / deferred

- A broad tournament refactor before the audit: no demonstrated correctness
  defect; would increase risk without a verified target. (Historical:
  reproduced Wave 0 defects later justified the targeted two-pass
  restructure, not a broad rewrite.)
- Committing large diagnostic dumps as code: evidence is kept, but raw
  manifests/binaries are historical artifacts and should be split if size
  becomes a concern.
- Treating audit-reported defects as confirmed: findings are leads until
  reproduced. (The Wave 0 findings were each reproduced before fixing.)

## Change control

- One logical change per commit where practical.
- Tests are added or strengthened with fixes; never removed to pass.
- Any behavior change to data, validation, risk, or execution requires a
  focused regression and a full-suite run before commit.