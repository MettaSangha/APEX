# LEDGER — APEX (canonical, append-only)

**Status:** Canonical work ledger, established 2026-12-23. `docs/TASK_LEDGER.md` and
`docs/DEVELOPMENT_LEDGER.md` remain as origin artifacts and are not modified.
**Rules:** Append-only. New rows for corrections. Every row: ID, workstream, agent,
branch, SHA, status, evidence (command/exit/count/SHA), source, date. Status is one
of PROPOSED / AUTHORIZED / IMPLEMENTED / TESTED / VERIFIED / COMMITTED / PUBLISHED /
BLOCKED / OPEN. A row is never edited; supersede it with a new row.

## 1. Work packages (migrated, not authoritative)

Source: `docs/TASK_LEDGER.md` (2026-12-21) unless noted. Statuses are as recorded
there; where that record conflicts with another, the conflict is noted.

| WP | Scope | Owner | Status | Evidence | Source |
|---|---|---|---|---|---|
| WP1 | Inventory Git state, branches, worktrees, uncommitted work | Lead | VERIFIED (at 2026-12-21) | `git status`, `worktree list`, ancestry checks | TASK_LEDGER |
| WP2 | Repair broken test indentation (3 A5 tests nested/non-collected) | Lead | VERIFIED | `py_compile`; 14 tests; mutation check fails 3 on old code | TASK_LEDGER |
| WP3 | A5 exposure-cap fix | Lead | VERIFIED + MERGED | `7a51852`; merge `7aff832`; 3 regression tests | TASK_LEDGER |
| WP4 | Merge T6 (`af6d396`/`0c721bf`) | Lead | VERIFIED + MERGED | `c1e27ca`; 13/13 PBO; manual 3-way resolution | TASK_LEDGER |
| WP5 | Merge T7 docs commit `513266d` | Lead | VERIFIED + MERGED | `fd9ec85`; docs-only, clean | TASK_LEDGER |
| WP6 | T9 independent review + variance-aware DSR | Lead | VERIFIED + MERGED | `6e003c1`; merge `7266afe`; parity 1e-12; review doc | TASK_LEDGER |
| WP7 | Full test suite | Lead | VERIFIED segmented; single unbroken record not captured | Segmented 100% exit 0; baseline doc | TASK_LEDGER / `docs/BASELINE_2026-12-21.md` |
| WP8 | Documentation reconciliation | Lead | PARTIAL — reconciliation ongoing | Multiple docs; some still stale (see STATE §6) | TASK_LEDGER / `PROJECT_STATE.md` |
| WP9 | Task ledger / dependency map | Lead | SUPERSEDED by this file (origin retained) | This file | TASK_LEDGER |
| WP10 | A7/A11 resolution | Lead | VERIFIED + MERGED | `b251d79`; merge `bad83ac`; focused 47/47 | TASK_LEDGER |
| WP10b | A6 resolution | Lead | OPEN (owner decision) | `docs/A6_PROMOTION_GATE_DECISION.md` | TASK_LEDGER |
| WP11 | Data-window validation + integration coverage | Lead | VERIFIED (boundary + stubbed); live-network opt-in | `4fad9fd`/`1804c87`; `539eb6f`/`c6c8adc` | TASK_LEDGER |
| WP12 | Independent T8/T7 re-review | Lead | VERIFIED for `main` @ `91dafb5` only | `docs/T7_T8_REVIEW.md`; 15/15 and 14/14 on that scope | TASK_LEDGER / review doc |

**Conflict note:** TASK_LEDGER's Open risks says T7/T8 re-review is complete, while
its WP12 and `NEXT_ACTIONS.md` say "not started." Resolution (Phase 4): the review
artifact exists, but is scoped to `91dafb5`; later tournament change `dd7e8f3` is
import/lint only. Treat re-review as **verified for `91dafb5`, not for `f6c933b`**,
and record the difference rather than declaring the concern closed.

## 2. Event log (append-only; this phase)

| ID | WS | Agent | Branch | SHA | Status | Evidence | Source | Date |
|---|---|---|---|---|---|---|---|---|
| E-001 | INFRA | Lead | `research/net-cost-evaluation` | `5dae478e10c543934269aa4746d2ad15c3ae1d3` | VERIFIED (backup) | Bundle `all-refs.bundle` verified "complete history"; 469 files copied; `MANIFEST.txt` written | Phase 0 | 2026-12-23 |
| E-002 | GOV | Lead | same | same | IMPLEMENTED (records) | Added `governance/GOVERNANCE.md`, `STATE.md`, `DECISIONS.md`, `AUTHORIZATIONS.md`, `LEDGER.md`, `HANDOFF.md` (additive) | Phase 1–3 | 2026-12-23 |
| E-003 | GOV | Lead | same | same | IMPLEMENTED (checker) | Added `governance/check_governance.py` (read-only, stdlib) | Phase 4 | 2026-12-23 |
| E-004 | GOV | Lead | same | same | PENDING RUN | Checker execution result appended after run | Phase 4 | 2026-12-23 |
| E-005 | GOV | Lead | same | `5dae478e10c543934269aa4746d2ad15c3ae1d3` | VERIFIED | Checker 2026-12-23: 21 checks, 2 FAIL (stale HEAD, short origin/main SHA), 5 WARN | `governance/check_governance.py` | 2026-12-23 |
| E-006 | EXEC | Lead | same | `205489c32a08030558cd8b308dc928258a5cbd13` | TESTED | Volume-based participation, atomic net orders, deferral, residual exposure; 3 golden 1996 Sharpes updated; module passes in segmented suite | commit `205489c`; pytest A1 | 2026-12-28 |
| E-007 | DATA | Lead | same | `01fd85c` | TESTED | `on_gap=report` stops and reports an incomplete range instead of truncating; `on_gap=raise` fails closed; module passes | commit `01fd85c`; pytest A1 | 2026-12-28 |
| E-008 | PROOF | Lead | same | `c35c225` / `8b5c9c1` | IMPLEMENTED | Pre-registration loader/validator and acceptance evaluator; frozen 40,149-row panel and fetch manifest committed | commits; `proof/data/` | 2026-12-28 |
| E-009 | PROOF | Lead | same | `32e7515` / `839629c` / `dfe8544` | VERIFIED | Frozen cost/risk binding and unknown-key rejection; runner pins checkout and passes frozen fold bounds; evaluator binds frozen fingerprint and fails closed when absent; 12/12 harness tests pass | commits; pytest A2 | 2026-12-28 |
| E-010 | PROOF | Lead | same | `d2b9c02` | COMMITTED | APEX-EP-0001 NEGATIVE: 6 candidates, 0 admissible, 52/60 candidate checks failed; manifest COMPLETED; manifest/candidates/evidence/bundle committed | `reports/economic_proof/` | 2026-12-28 |
| E-011 | DOCS | Lead | same | `5675995` / `a665155` / `6485d53` / `4b2f1c7` | COMMITTED | `PROJECT_STATE.md`, `NEXT_ACTIONS.md`, `KNOWN_ISSUES.md` updated with the execution model, proof harness, segmented-suite evidence, and the NEGATIVE result | commits | 2026-12-28 |
| E-012 | TOOLS | Lead | same | this commit | COMMITTED | Cost-sensitivity diagnostic plus 4 passing tests; base pre-registration never modified | `scripts/run_cost_sensitivity.py`, `tests/test_cost_sensitivity.py` | 2026-12-28 |
| E-013 | GOV | Lead | same | this commit | COMMITTED | `governance/` integrated: STATE re-pin, D-014–D-020, O-02 resolved, E-005 result, this row | `governance/` | 2026-12-28 |

| E-014 | TOURNAMENT | Lead | same | `e78035d` | VERIFIED | PBO recomputed against the full strategy set after the per-hypothesis loop; regression test fails on old code (C-001 "fewer than 3 strategies", combinations=0) and passes with fix; full file 17/17 | `src/apex/tournament/pipeline.py`, `tests/test_tournament_pbo.py` | 2026-12-28 |
| E-015 | PROOF | Lead | same | `9a0290b` | VERIFIED | PBO gate used `>=` for a `<=` criterion (0.0 failed, 0.6667 passed). Added `_cmp_le`; 4-case regression test fails on old comparison for 0.0/0.5001/0.6667; acceptance file 11/11 | `src/apex/proof/acceptance.py`, `tests/test_proof_acceptance.py` | 2026-12-28 |
| E-016 | PROOF | Lead | same | `6b6ae99` | VERIFIED | Hard-coded "Synthetic" limitation contradicted pre-registration `synthetic=false`. Runner now passes the flag; text derived; both-flags regression tests fail on old text | `scripts/run_economic_proof.py`, `src/apex/tournament/pipeline.py`, `tests/test_tournament_pbo.py` | 2026-12-28 |
| E-017 | EVIDENCE | Lead | same | this commit | COMMITTED | Pre-fix and duplicate sensitivity runs archived to `reports/_archive/20261228/` with README; canonical run regenerated with all fixes | `reports/_archive/`, `reports/economic_sensitivity/` | 2026-12-28 |

| E-018 | PROOF | Lead | same | this commit | VERIFIED | Full EP-0001 sweep completed post-PBO-fix: both presets NEGATIVE (zero_cost C-001 +1.044107, high_cost C-006 0.0 flat / best active C-001 -0.403542); all candidates PBO-evaluated; acceptance re-derived with the fixed gate (20/45/0 and 17/48/0, 0 not-evaluable, all PBO PASS); summary re-rendered with flat-book disclosure. Zero_cost manifest still carries pre-6b6ae99 text; re-run staged. | `reports/economic_sensitivity/`, `scripts/regenerate_acceptance.py` | 2026-12-28 |
| E-019 | TESTS | Lead | same | this commit | VERIFIED | Full suite excluding `test_tournament_pbo.py`: 100%, exit 0. `test_tournament_pbo.py`: 17/17. Combined single full-suite record still outstanding. | `pytest tests/` | 2026-12-28 |
| E-020 | EVIDENCE | Lead | same | this commit | VERIFIED | zero_cost re-run with current code completed (post-6b6ae99) and promoted; both presets now carry provenance-derived text and synthetic=false. Superseded pre-fix manifest archived. Acceptance/summary re-derived: 20/45/0 and 17/48/0, 0 not-evaluable. | `reports/economic_sensitivity/` | 2026-12-28 |

| E-021 | PROOF | Lead | same | this working-tree edit | VERIFIED | Acceptance re-derivation from the final manifests reproduces both acceptance.json exactly (20/45/0 and 17/48/0, 0 not-evaluable); summary.json identical; SENSITIVITY.md prose regenerated; final bundles 9/9 files, 0 missing, 0 mismatches, root==parent. | `reports/economic_sensitivity_final/` | 2026-12-28 |

| E-022 | EVIDENCE | Lead | same | this working-tree edit | VERIFIED | Reconciliation: final set is authoritative for the EP-0001 verdict; canonical reports/economic_sensitivity/ is staging (uncommitted 23:09:08Z zero_cost manifest; stale bundles). Candidate metrics identical (0 diffs). No code changes; no commit (R-04). | `reports/economic_sensitivity_final/RECONCILIATION_20261228.md` | 2026-12-28 |

| E-023 | TESTS | Lead | same | this working-tree edit | VERIFIED | M7 verification: governance checker 21/21 pass (0 FAIL, 5 WARN legacy-only); focused proof/sensitivity tests 28/28 pass; final bundles 9/9, 0 mismatches; `SENSITIVITY.md` prose regenerated and clean. Commit withheld: R-04 (no automatic commits) conflicts with D-020/task M7; requires explicit owner decision. | `governance/check_governance.py`, `pytest tests/test_cost_sensitivity.py tests/test_regenerate_acceptance.py tests/test_proof_acceptance.py` | 2026-12-28 |

| E-024 | GOVERNANCE | Lead | same | commit 8d40ae3 (EP-0001 reconciliation) then this governance-only re-pin | VERIFIED | STATE.md re-pinned to 8d40ae3; post-pin governance checker and bundle-integrity re-run recorded in E-025. Unrelated working-tree changes left untouched. | `governance/STATE.md` | 2026-12-28 |

| E-025 | VERIFICATION | Lead | same | commit 15749a3 (re-pin) then this governance-only row | VERIFIED | Post-pin: governance checker 21/21 pass, 0 FAIL, 5 WARN legacy-only; HEAD lag 1 governance-only (8d40ae3 -> 15749a3); final set committed clean; bundles 9/9, 0 missing, 0 mismatch, root==parent both presets; summary NEGATIVE/NEGATIVE; full pytest suite reached 84% then 600s timeout — OUTSTANDING, not passed. | `governance/check_governance.py`, `pytest` | 2026-12-28 |

No commit, push, merge, deletion, or overwrite occurred during the 2026-12-23 phase
recorded above. On 2026-12-28 the branch advanced through the commits in E-006–E-013;
the working tree was clean at the snapshot except for the entries integrated by
E-012/E-013.

## 3. Legacy ledger material (preserved, not merged)

- `docs/DEVELOPMENT_LEDGER.md`: historical cycle records (2026-12-17/19) plus a
  2026-12-23 status snapshot that points to `docs/CURRENT_STATUS_20261223.md` and
  labels itself historical. Retained.
- `S182_APEX_Review_2026-12-05/PROGRESS_LEDGER.md` and
  `APEX_E1_2026-12-05/PROGRESS_LEDGER.md`: sibling ledgers (22 KB/31 KB) covering
  iterations and observations. Not reviewed in Phases 0–4 (`UNKNOWN`); preserved.
- `APEX-muse-transfer`: separate clean repository, not a ledger of this repo; lineage
  unproven (`UNKNOWN`); preserved.

## 4. Ledger rules

1. Rows are append-only; corrections reference the corrected ID.
2. No status without evidence. No evidence, no row.
3. SHA is the commit the row describes, not the branch head unless stated.
4. Migration rows carry `Source` and are not treated as new observations.
5. The checker validates ID uniqueness, required columns, status vocabulary, and that
   the snapshot in `STATE.md` matches live git.