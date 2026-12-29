# Reconciliation and verdict record — APEX-EP-0001 (2026-12-28)

**Scope:** determine the authoritative cost-sensitivity evidence set and record the
M6 verdict for the APEX candidate set.

## 1. Authoritative set (FACT)

- `reports/economic_sensitivity_final/` is the verified set for this verdict:
  both presets COMPLETED, fingerprint
  `sha256:2f184a5d3df77e082bc94dad2cf74a70e93ecb3228c02f0355adfd1bc6266aea`,
  `synthetic=false`, 9-file bundles rooted at their own directories, 0 missing and
  0 hash mismatches after regeneration, and `summary.json` reproduced exactly by
  `--summary-only`.
- `reports/economic_sensitivity/` is a staging copy, not the authoritative set:
  its `zero_cost` manifest is uncommitted (completed `2026-12-28T23:09:08Z`) and its
  bundle root points to `reports/economic_sensitivity_zc/zero_cost` with a stale
  `acceptance.json` hash; its `high_cost` bundle has one stale `acceptance.json`
  hash. Its prose is clean, but its bundles are stale.
- The 23:09:08Z zero-cost re-run and the 22:48:06Z final run have identical
  candidate metrics (0 diffs across all six candidates); they differ in timestamps
  and registry run IDs only.

## 2. Verification performed (FACT)

| Check | Command / method | Result |
|---|---|---|
| Acceptance re-derivation | `python3 scripts/regenerate_acceptance.py --out <scratch copy of final>` | exit 0; both `acceptance.json` files byte-identical after JSON normalization |
| Tallies | parsed `acceptance.json` | `zero_cost` 20 passed / 45 failed / 0 not-evaluable; `high_cost` 17 / 48 / 0; 5 study checks each; 0 admissible |
| Summary determinism | `python3 scripts/run_cost_sensitivity.py --out <scratch> --summary-only` | exit 0; `summary.json` identical; `SENSITIVITY.md` regenerated |
| Prose defect | compare regenerated `SENSITIVITY.md` | committed final had a malformed high_cost sentence; regenerated text is clean |
| Bundle integrity | recompute SHA-256 of every bundled file | 9/9 files present, 0 mismatches, bundle root == preset directory, both presets |
| Cost presets | `scripts/run_cost_sensitivity.py` `PRESETS` | `zero_cost`: all zero, `max_participation` 0.05. `high_cost`: fee 10, spread 10, slippage 25, impact_coef 50 bps, `max_participation` 0.05 |
| C-001 economics | final manifests | zero cost: total return +1.044107, Sharpe 1.858900, maxDD -0.227519, 11,379 bars, REJECTED. High cost: total return -0.403542, Sharpe -1.293992, maxDD -0.515397, REJECTED |

## 3. Verdict (INFERENCE from the FACTs above)

**NO-GO for APEX-EP-0001 as a candidate set.**

No candidate is admissible under either preset. The only positive net result is
the zero-cost gross result for C-001 (+1.044107), and it fails DSR, multiple
testing, risk, adversarial, fold-consistency, and lifecycle checks. At the
high-cost stress the best active candidate is negative (-0.403542) and the best
candidate is a flat no-trade book (0.0). The evidence therefore rejects positive
net expectancy after realistic costs for this candidate set; it does not establish
a positive, reproducible, untouched OOS edge.

This is a decision about EP-0001's six candidates, not a claim that no future
hypothesis can have an edge.

## 4. Limitations and what was not established

- Delegated M5 reviews: the execution and code reviews and the original leakage
  review failed with provider HTTP 404 errors (~19–20s each). A leakage review was
  re-dispatched; the statistical review was not delivered in this batch. The
  independent checks above cover the gate re-derivation, summary determinism,
  bundle integrity, cost-model parameters, and C-001 economics, but they are not a
  substitute for the four separate adversarial reviews.
- No code changes were made in this reconciliation. The fix was limited to
  regenerating `SENSITIVITY.md` prose from the current summarizer.
- No commit was made: `governance/AUTHORIZATIONS.md` R-04 prohibits automatic
  commits, and the local-commit authorization in `DECISIONS.md` D-020 is not
  explicit owner approval for this specific commit. Files are ready to commit on
  explicit approval.

## 5. Next action (NO-GO routing)

NO-GO routes to a new bounded edge hypothesis. Do not re-threshold, re-cost, or
re-run the same six candidates to seek a positive (D-008, D-016). The next step is
owner selection of a genuinely different hypothesis, followed by a new
pre-registration that fixes data, costs, gates, and the holdout before any run.