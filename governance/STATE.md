# STATE — APEX (canonical)

**Snapshot:** 2026-12-28 ~13:20 Haiti (UTC-05:00) / 2026-12-28T18:20Z
**Status:** LIVE as of snapshot. Re-pin before any reliance; documents go stale.
**Legend:** FACT = observed by command in this phase; INFERENCE = derived; UNKNOWN = not determined.

> Snapshot note: a commit cannot contain its own hash. This snapshot records the
> parent commit `2a21f36` (STATE re-pin); the commit that
> carries this file is its child. Re-pin on the next snapshot rather than treating
> the hash below as the current tip.

## 1. Snapshot (FACT)

| Field | Value |
|---|---|
| Repository | `C:/Users/metta/Desktop/APEX` |
| Remote | `https://github.com/MettaSangha/APEX.git` |
| Branch (checkout) | `research/net-cost-evaluation` |
| HEAD | `8d40ae323b9971e75e83d176082bf348e138774b` (`8d40ae3`) | re-pinned 2026-12-28 ~18:55 Haiti to the EP-0001 reconciliation commit; this governance-only edit lags one commit |
| `main` | `2b33d77d34ee61a0592a059e90b0c17dce7c15c1` (`2b33d77`) |
| `origin/main` | `f6c933b54b8d354d7fa7c50a92e3d363cfc972cc` (`f6c933b`, PR #18) |
| `main` vs `origin/main` | 0 ahead / 2 behind |
| Branch vs `origin/main` | 35 ahead / 0 behind (includes merge `16dd51f`) |
| Upstream | `origin/research/net-cost-evaluation` @ `ccd31d3`; branch 3 ahead, push not performed |
| Working tree | clean (no uncommitted changes; the incomplete high-cost scratch was removed as disposable) |
| Stashes | none |
| Worktrees | 17 (scratch/backup); none dirty, none checked out by this phase |
| `.git` size | ~12 MB |
| Backup | `.git.bak-before-doc-reconciliation-20261218T184205` moved to `AppData/Local/hermes/cache/scratch/apex-git-backup-20261228/` on 2026-12-28 (preserved, not deleted) |

The checkout is **not** on `main`. All status documents describing `main` describe a
different branch context.

## 2. What this repository is (FACT from records, re-read)

APEX is a local, paper-trading-only quantitative research harness: data ingestion,
panel quality gates, research cycles, backtesting, statistical validation, paper
execution, a registry, and a read-only API. It is not an autonomous trading
institution. No live-order, credential, or real-capital path exists or was enabled.

`§182 HARD HOLD` for SoloEmpire commercial/financial actions remains **active**.
This snapshot and all governance records do not lift, reinterpret, or bypass it.

## 3. Integrated unpublished work (FACT, committed on this branch)

| Change | Commit | Summary |
|---|---|---|
| Volume-based execution | `205489c` | `CostModel.execute` returns a `FillPlan` capped at `max_participation` of bar notional; zero-volume bars are non-executable; `_ExecutionBook._apply` applies one atomic net order and defers capped/unfillable orders; liquidation reports residual exposure. Synthetic default volume raised to 1e6 so the cap does not bind in ordinary fixtures. Three golden 1996 fold Sharpes updated to the new execution model. |
| Data gap reporting | `01fd85c` | Adapter/loader honors `on_gap=report` (stop and report an incomplete range) instead of truncating a short page as a stall; `on_gap=raise` still fails closed. |
| Proof harness | `c35c225`, `8b5c9c1` | Pre-registration loader/validator (hash, row counts, symbols, fold grid, fingerprint) and acceptance evaluator; frozen 40,149-row panel and fetch manifest committed. |
| Proof config binding | `32e7515`, `839629c`, `dfe8544` | `run_cycle` honors frozen cost/risk config, rejects unknown keys, records the effective config; runner pins this checkout, passes the frozen fold grid, and the evaluator binds the manifest fingerprint to the frozen panel and fails closed when absent. |
| Proof result | `d2b9c02` | APEX-EP-0001 on the real 40,149-bar panel, 4 folds, 6 candidates: **NEGATIVE**, 0 admissible candidates, 52/60 candidate checks failed, with committed manifest/candidates/evidence and a content-addressed bundle. |
| Status records | `5675995`, `a665155`, `6485d53`, `4b2f1c7` | `PROJECT_STATE.md`, `NEXT_ACTIONS.md`, `KNOWN_ISSUES.md` updated with the execution model, proof harness, segmented-suite verification, and the NEGATIVE result. |
| Cost sensitivity | this snapshot | `scripts/run_cost_sensitivity.py` + `tests/test_cost_sensitivity.py` (4/4 passing): runs the frozen study under alternative cost presets, each with its own output/registry/bundle; the base pre-registration is never modified. |
| Governance plane | this snapshot | `governance/` integrated: `GOVERNANCE.md`, `STATE.md` (this file), `DECISIONS.md`, `AUTHORIZATIONS.md`, `LEDGER.md`, `HANDOFF.md`, `check_governance.py`. |

## 4. Verification evidence (current tree, 2026-12-28)

| Check | Result |
|---|---|
| Full test suite | 45/45 test modules pass, exit 0, executed as six segmented runs (the single-run suite exceeds the 600 s foreground cap at ~12+ min): A1 14 modules, A2 15, B1 14, `test_larger_reproducibility`, `test_t8_completion`, `test_tournament_pbo`. No failures or errors; every module covered exactly once. |
| Proof harness tests | `tests/test_proof_acceptance.py` + `tests/test_preregistration_harness.py`: 12/12 pass, including missing/mismatched fingerprint fail-closed and frozen fold-bound binding. |
| Cost-sensitivity tests | 5/5 pass (including the incomplete-manifest regression); script compiles, `--help` works, and `--summary-only` exits 2 with the incomplete high_cost row. |
| Pre-registration validation | `PYTHONPATH=src python3 -c "... load_preregistration"`: OK, 40,149 rows, fingerprint `sha256:2f184a5d3df77e082bc94dad2cf74a70e93ecb3228c02f0355adfd1bc6266aea`, 4 folds — the CRLF checkout fix (`ccd31d3`) keeps the frozen hash. |
| APEX-EP-0001 re-verified | Existing base manifest evaluates NEGATIVE with 52/60 candidate checks failed against the frozen contract (no rerun). |
| Zero-cost sensitivity | `reports/economic_sensitivity/zero_cost` committed: COMPLETED, NEGATIVE, 6 candidates, 0 admissible, 51 failed checks; fingerprint matches EP-0001; summary row records C-001, net return 1.044107, Sharpe 1.858900. |
| High-cost sensitivity | Incomplete: manifest RUNNING, 0 candidates, no verdict. Not a result; excluded from claims. |
| `--summary-only` | Regenerates summary.json/SENSITIVITY.md from manifests; exit 2 while high_cost is incomplete; summary shows zero_cost completed NEGATIVE and high_cost incomplete. |
| CI lint gate | `python -m ruff check . --select E9` passes (the blocking CI gate). Full `ruff check .` reports 238 advisory findings (import sorting, modernization, complexity), none syntax; CI runs full lint advisory-only. |
| APEX-EP-0001 | NEGATIVE (see §3): 0 admissible of 6 candidates; study checks all PASS; manifest COMPLETED; bundle committed. |
| Governance checker (before this re-pin) | 21 checks, 2 FAIL (stale `5dae478` HEAD and a short `f6c933b` origin/main SHA), 5 WARN (legacy historical claims, non-standard status wording on four historical rows, one PENDING RUN row). Re-pinned below; the only expected delta is the one-commit self-reference lag. |
| Proof runner | `python3 scripts/run_economic_proof.py --help` exits 0; `--skip-run` evaluates a completed manifest against the frozen contract. |

## 5. Open items (no decisions manufactured)

1. **A6 promotion identity — OPEN (owner decision).** `docs/A6_PROMOTION_GATE_DECISION.md`
   documents options A (external approval reference) and B (distinct validator +
   evidence hash), recommends B, and states no selection was made. No code change.
2. **`origin/main` commit `f6c933b` (PR #18 docs) is merged into this branch** by `16dd51f` (topology-only merge; no content delta vs the first parent). The branch is 35 ahead / 0 behind `origin/main`. Upstream `origin/research/net-cost-evaluation` exists @ `ccd31d3`; the branch is 3 ahead (`2a21f36`). No push, force-push, or history rewriting was performed.
3. **Legacy status documents are historical, not canonical:** `PROJECT_STATE.md`
   (narrative, refreshed 2026-12-28 but not the canonical live record),
   `docs/CURRENT_STATUS_20261223.md`, `docs/DEVELOPMENT_LEDGER.md`, root
   `DECISIONS.md`. Retained for lineage; `governance/` is authoritative.
4. **Cost-sensitivity real-data run** (`reports/economic_sensitivity`): `zero_cost`
   is COMPLETED/NEGATIVE and committed (6 candidates, 0 admissible, 51 failed
   checks); `high_cost` is INCOMPLETE (RUNNING, 0 candidates) and is not a result.
5. Upstream `origin/research/net-cost-evaluation` exists @ `ccd31d3`; the branch
   is 3 ahead (`2a21f36`). No push was performed (push is not authorized).

## 6. Conflicting status claims — resolution (2026-12-28)

| Claim found | Live evidence | Classification | Resolution |
|---|---|---|---|
| `governance/STATE.md` @ `5dae478`, short `f6c933b` | HEAD `bdd8b42` (cost-sensitivity), parent `4b2f1c7`; origin/main full SHA `f6c933b54b…` | STALE / malformed SHA | Re-pinned by this snapshot; full 40-char SHAs recorded. |
| `PROJECT_STATE.md`: "main @ 7266afe", branch `main` | Branch is `research/net-cost-evaluation`; `main` is `2b33d77`; branch has 20 commits not on `main` | STALE / WRONG BRANCH (historical section labeled) | 2026-12-28 commits added a current section; this file is the canonical live record. |
| `docs/CURRENT_STATUS_20261223.md`: main @ `2b33d77` | `main` is `2b33d77`, 2 behind `origin/main` | HISTORICAL (self-labeled) | Retained; not authoritative. |
| `docs/DEVELOPMENT_LEDGER.md`: "main tip `74cbde8`" | `main` is `2b33d77` | HISTORICAL (self-labeled) | Retained; not authoritative. |
| Root `DECISIONS.md` vs `governance/DECISIONS.md` | Governance declares itself canonical since 2026-12-23 | DOCUMENT ROLE, not contradiction | Root retained as origin artifact; governance carries the canonical rows plus new decisions. |
| "Full suite 100%" vs segmented execution | Single run > 600 s; segmented runs all exit 0 | EVIDENCE SCOPE, not failure | Recorded as segmented with per-chunk exit 0 and full module coverage; the earlier claim now states the segmentation explicitly. |
| Proof earlier partial `RUNNING` manifest | Completed manifest NEGATIVE, bundle committed | SUPERSEDED | Partial manifest replaced by the completed run; `reports/economic_proof/REPORT.md` records NEGATIVE. |
| `high_cost` pre-fix summary | Pre-fix `_build_row` marked a RUNNING/0-candidate manifest "completed" with a null verdict (`summary.json`/`SENSITIVITY.md`) | TOOL DEFECT (reported and fixed) | Fixed in `e557614` (require COMPLETED status + non-null verdict); summary regenerated in `46bff33` with high_cost `incomplete`. |
| Merge `16dd51f` content | `git diff HEAD^1 HEAD` empty; the merge is topology-only | MERGE NATURE | Recorded; no conflict, no content loss. |
| Full-suite transient `F` | Single `F` at ~45% under concurrent commits; not reproduced in clean-tree segmented runs (all exit 0) | UNCONFIRMED (not a defect) | No code change; remains unconfirmed pending a clean full-suite run. |

## 7. Next actions (scope-tagged)

- **Authorized (current task):** local integration, documentation, tests, commits,
  branch/staging operations; no push, no force-push, no history rewriting, no live
  trading, no real capital, no secret disclosure, no override of §182.
- **Not authorized:** remote push, force-push, destructive history rewriting, live
  trading, real-money execution, secret disclosure, overriding explicit hard holds.
- **Next development milestone:** complete `high_cost` with an adequate runtime
  (or an explicit scoped variant) so the sensitivity table has a second verified
  verdict; then re-pin STATE and run the full suite once on a quiet tree.
- **Owner decisions required:** (a) A6 option A or B; (b) whether to merge
  `f6c933b` into `main`/this branch (done on this branch) and whether to set an
  upstream (exists @ `ccd31d3`); (c) disposition of legacy copies and snapshot
  repos (O-04); (d) whether to push the 1-ahead branch to
  `origin/research/net-cost-evaluation` (push not authorized).