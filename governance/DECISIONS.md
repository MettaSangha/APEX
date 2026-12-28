# DECISIONS — APEX (canonical)

**Status:** Canonical decision record, established 2026-12-23. Root `DECISIONS.md`
remains as the origin artifact and is not modified. Decisions are never edited in
place; a change is a new row or an explicit supersession.
**Authority:** Owner approves consequential decisions. This file records; it does not
decide.

## 1. Accepted decisions

| ID | Decision | Rationale | Status | Authority / source |
|---|---|---|---|---|
| D-001 | Paper trading only; no live orders or capital allocation | Hard safety boundary; no verified execution path exists | Active | Root `DECISIONS.md` |
| D-002 | Binance.US spot, public data only | Scope and licensing; no private/secret data | Active | Root `DECISIONS.md` |
| D-003 | Top-10 universe selected point-in-time | Avoid lookahead and survivorship; eligibility known at decision time | Active | Root `DECISIONS.md` |
| D-004 | Fail-closed data reads | A partial/gapped frame must not silently become a backtest input | Implemented (`f5c7f26`) | Root `DECISIONS.md` |
| D-005 | `load_range` validates the full regular grid | Old read path returned 9 bars for a 10-bar gapped request | Implemented | Root `DECISIONS.md` |
| D-006 | Exit cost uses the opposite side for sells | A close-to-flat sell is a sell, not a buy; old ledger charged the wrong side | Implemented (`abcec27`) | Root `DECISIONS.md` |
| D-007 | Paper order IDs are idempotent | A repeated submit must not double-fill; return the original fill | Implemented (`b6ac3a1`) | Root `DECISIONS.md` |
| D-008 | No weakening of tests or thresholds | Validation is the product; passing by lowering bars is invalid | Active | Root `DECISIONS.md` |
| D-009 | Isolated worktrees and read-only audit sandboxes | Prevent concurrent writes and unauthorized edits | Enforced for writes; audits need a stronger sandbox | Root `DECISIONS.md` |
| D-010 | Keep existing architecture unless a defect is demonstrated | Avoid premature abstraction and redundant rewrites | Active | Root `DECISIONS.md` |
| D-011 | Evidence over performance claims | A profitable backtest is not proof; negative results are assets | Active | Root `DECISIONS.md` |
| D-012 | The 1996 19.96 is a short-window baseline statistic, not a candidate edge | Committed evidence shows baseline fold 2, candidate rejection, fold-grid dependence | Recorded (`bc74a0f`) | Root `DECISIONS.md` |
| D-013 | Weekly grid uses Monday 00:00 UTC for `1w` | Binance 1w candles open Monday; the epoch grid is Thursday | Implemented (`b420636`) | Root `DECISIONS.md` |
| D-014 | Volume-based participation with atomic net orders and deferral | Impact must scale with market liquidity, not account equity; an unfillable order must not silently fill or partially fill | Implemented (`205489c`) | This phase |
| D-015 | Synthetic fixtures default to liquid bars (1e6 volume) | Keeps the execution cap from binding in ordinary unit tests; liquidity-constrained cases pass explicit small volume | Implemented (`205489c`) | This phase |
| D-016 | A negative pre-registered result is retained as evidence | Re-running with a different threshold to seek a positive would violate D-008 and pre-registration | Active (`d2b9c02`, NEGATIVE) | This phase |
| D-017 | The proof evaluator binds the manifest to the frozen fingerprint and fold grid, failing closed when either is unavailable | A manifest must not be able to certify itself against its own data section | Implemented (`dfe8544`, `839629c`) | This phase |
| D-018 | The cost-sensitivity diagnostic varies cost presets but never re-thresholds or modifies the base pre-registration | Answers "does the verdict change with costs?" without contaminating the frozen base result | Active (new) | This phase |
| D-019 | `governance/` records are canonical since 2026-12-23; root status/decision files are historical lineage | One authoritative record per concern (GOVERNANCE.md §2) | Active (`GOVERNANCE.md`) | Prior phase, applied this phase |
| D-020 | Local commits/branches are authorized; remote push, force-push, history rewriting, live trading, real capital, and secret disclosure are not | Keeps the owner's authority over publication and consequential actions | Active (`AUTHORIZATIONS.md`, task authorization) | This phase |

## 2. Rejected / deferred (carried forward)

- Broad tournament refactor before the audit: no demonstrated correctness defect;
  would increase risk without a verified target. (Still deferred; no new evidence
  reviewed in this phase.)
- Committing large diagnostic dumps as code: evidence is kept, but raw
  manifests/binaries are historical artifacts; split if size becomes a concern.
- Treating audit-reported defects as confirmed: data/tournament audits were
  interrupted; findings are leads until reproduced.

## 3. Open decisions (not made)

| ID | Question | Options | State |
|---|---|---|---|
| O-01 | A6 promotion gate: how is approval identity enforced? | A: external approval reference with approver ≠ producer. B: distinct validator + evidence hash. Owner may specify another. | **OPEN — no selection.** `docs/A6_PROMOTION_GATE_DECISION.md` recommends B; that is a recommendation, not a decision. No code change. |
| O-02 | Commit/push the uncommitted pagination work on `research/net-cost-evaluation`? | Commit only / commit + push / leave uncommitted | **RESOLVED (2026-12-28):** local commits authorized and made (`205489c`, `01fd85c`, proof harness commits). Push was not authorized and was not performed. | Superseded by D-014/D-017/D-020 |
| O-03 | Integrate the 2 `origin/main` commits into `main`? | Merge / rebase (not recommended) / leave | **OPEN (partial):** `f6c933b` (PR #18 docs) is not merged; the branch remains 20 ahead / 1 behind `origin/main`. Local merge is authorized; owner decision on whether to merge and set an upstream. | Not performed |
| O-04 | Disposition of legacy copies and snapshot repos | Archive / retain / delete after verification | **OPEN — owner decision.** No deletion or archiving performed. |

## 4. Lineage notes

- S182 decision records (`S182_APEX_Review_2026-12-05/S182_Decision_Record.md`,
  `DECISION_LOG.md`, `DECISION_POINTS.md`) and E1 equivalents (`APEX_E1_2026-12-05/`)
  are **not merged** here. Their content was not reviewed in Phases 0–4, so this
  file makes no claim about it (`UNKNOWN`). They are preserved.
- `APEX-muse-transfer` is a separate clean repository (branch `wave-0-hardening`,
  HEAD `e1a6383`). No file in it names Muse, and its lineage to this repository is
  not established by content (`UNKNOWN`). It is preserved; not treated as superseded.
- This file carries the root `DECISIONS.md` table with the same substance and IDs
  assigned for reference. No decision was added, changed, or approved in Phases 0–4.