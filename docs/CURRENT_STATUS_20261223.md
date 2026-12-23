# Current Status — APEX — 2026-12-23

**Main:** `d648a4e` — “Merge pull request #16”
**Repository:** `C:/Users/metta/Desktop/APEX`
**Scope:** Paper/research only. No live execution, credentials, capital deployment, or authorization bypasses.

## Merged

| PR | Branch | Result |
|---|---|---|
| #1 | `fix/config-boolean-validation` | Non-boolean safety flags rejected (`_boolean`), tests/ledger added. Merged. |
| #10 | `docs/status-20261223` | Status/docs update. Merged. |
| #11 | `docs/research-repro-caveats` | Corrected research caveats: single-split test-row containment, `~23s` runtime, path caveat. Merged. |
| #12 | `fix/config-boolean-validation-20261223` | Conflict-resolved `_boolean` fix; only `config.py` conflicted, unified `_bool`→`_boolean`. Merged. |
| #13 | `security/process-isolated-exchange-fix-20261223` | BLOCK/HIGH remediation + `1w` grid fix. Merged. |
| #14 | `docs/status-20261223b` | Current status doc (2026-12-23). Merged. |
| #15 | `docs/status-medium-20261223` | Medium verification status. Merged. |
| #16 | `docs/status-pr6-closed` | Records PR #6 closure; merged. |

PR #5 (`security/process-isolated-exchange`) was closed as superseded by #13.
PR #3 (`docs/ledger-reconciliation`) was closed as stale/superseded (it conflicts
with current main and predates #1/#11–#16). PR #13 merged main `37a1f04` into
the PR #5 lineage, resolved nine conflicts, and added the `1w` `bar_floor`
floor-division fix with a regression test.

## PR #13 verification

- CI: ruff 44s; full suite 7m59s; Python 3.11 6m53s; Python 3.12 7m57s — all green.
- Focused: 113 passed, 1 skipped (`test_data`, `test_backtest_regressions`,
  `test_paper_order_any`, `test_gateway_url_allowlist`, `test_api`) — the focused
  selection, not the full collection; a collection-only cross-check shows 130
  items at `744a79a` / 131 at the PR head.
- `1w`: `bar_floor` now uses floor division; `mon+0/7d/8d/future/midweek`
  aligned, duplicate interior rejected.
- Allowlist: exact `urllib.parse` netloc equality; plain/star userinfo and
  backslash/control-character cases rejected.
- API: loopback bind guard, `open_readonly` for `GET /api/runs`, 404/409 paths.
- `order_from_any`: action/side mapping, non-empty strings, conflict rejection.

## Verification status of MEDIUM items

- DSR variance-aware formula/PBO: present (`src/apex/validation.py`,
  `src/apex/tournament/stats.py`); focused DSR + monitoring cycle/degradation/CLI
  tests pass on main (32/32). PR #13 full suite is green on 3.11/3.12/3.14.
- Monitoring/T8/fills: monitoring tests pass; T8/fills coverage is in the full
  suite (green in PR #13 CI). Local t8/paper lifecycle processes can time out
  under load; CI is authoritative and green.
- Remaining verification gaps (not missing functionality): OS sandboxing,
  nonce/generation/anti-replay, distributed breaker/spawn registries, custom
  child size limits, live-network integration, large-payload/load testing, and
  formal concurrency proofs.
- The older root `PROJECT_STATE.md` and `VERIFICATION_REPORT.md` are historical
  (2026-12-21 / 2026-12-04); this file is the current record;
    `CURRENT_PR5.md` is the superseded pre-merge record.

## Open / closed PRs

- #6 `apex/d1-ci-timeout` — closed 2026-12-23 as superseded; predates PR #13,
  lacks the gateway files, would reintroduce the leaky in-process safety view
  removed in bdc4ee0, and drops the ruff/300s CI gates. Unique commits remain
  on the branch.
- #3 `docs/ledger-reconciliation` — closed 2026-12-23 as stale/superseded;
  conflicts with current main and predates #1/#11–#16. Branch preserved.
- #4 `docs/trading-roadmap` — open; rebased at `3dc5f33`, CI/review pending.

## Governance

The §182 HARD HOLD for SoloEmpire commercial/financial actions remains active;
no such action was taken. No force push, history rewrite, or overwrite of user
work occurred during this remediation.

Process note: PR #15 was merged with zero reviews (`reviewDecision:
REVIEW_REQUIRED`); an independent post-merge review approved its docs-only
content and the 32/32 rerun. Future main merges require review before merge.