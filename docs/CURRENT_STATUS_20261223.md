# Current Status — APEX — 2026-12-23

**Main:** `fd8575d` — “Merge pull request #13”
**Repository:** `C:/Users/metta/Desktop/APEX`
**Scope:** Paper/research only. No live execution, credentials, capital deployment, or authorization bypasses.

## Merged

| PR | Branch | Result |
|---|---|---|
| #1 | `fix/config-boolean-validation` | Non-boolean safety flags rejected (`_boolean`), tests/ledger added. Merged. |
| #10 | `docs/status-20261223` | Status/docs update. Merged. |
| #11 | `docs/research-repro-caveats` | Corrected research caveats: single-split test-row containment, `~23s` runtime, path caveat. Merged. |
| #12 | `fix/config-boolean-validation-20261223` | Conflict-resolved `_boolean` fix; clean vs main (rename-only delta). Merged. |
| #13 | `security/process-isolated-exchange-fix-20261223` | BLOCK/HIGH remediation + `1w` grid fix. Merged. |

PR #5 (`security/process-isolated-exchange`) was closed as superseded by #13.
PR #13 merged main `37a1f04` into the PR #5 lineage, resolved nine conflicts,
and added the `1w` `bar_floor` floor-division fix with a regression test.

## PR #13 verification

- CI: ruff 44s; full suite 7m59s; Python 3.11 6m53s; Python 3.12 7m57s — all green.
- Focused: 113 passed, 1 skipped (`test_data`, `test_backtest_regressions`,
  `test_paper_order_any`, `test_gateway_url_allowlist`, `test_api`).
- `1w`: `bar_floor` now uses floor division; `mon+0/7d/8d/future/midweek`
  aligned, duplicate interior rejected.
- Allowlist: exact `urllib.parse` netloc equality; plain/star userinfo and
  backslash/control-character cases rejected.
- API: loopback bind guard, `open_readonly` for `GET /api/runs`, 404/409 paths.
- `order_from_any`: action/side mapping, non-empty strings, conflict rejection.

## Residual / not claimed complete

- MEDIUM items from the original review — DSR variance-aware formula/PBO
  validation and monitoring/T8/fills justification — were not claimed complete
  by this PR description; the branch includes broader PR #5 content, so review
  those items explicitly before treating them as closed.
- Process isolation is not an OS sandbox; the gateway child is trusted.
- Nonce/generation/anti-replay, distributed breaker/spawn registries, custom
  child size limits, live-network integration, and large-payload/load testing
  remain residual.
- The older root `PROJECT_STATE.md` and `VERIFICATION_REPORT.md` are historical
  (2026-12-21 / 2026-12-04); this file and `docs/CURRENT_PR5.md` (marked
  superseded) are the current records.

## Open PRs

- #6 `apex/d1-ci-timeout` — separate hardening chain; left open, not merged.
- #4 `docs/trading-roadmap` — documentation proposal; left open.
- #3 `docs/ledger-reconciliation` — documentation proposal; left open.

## Governance

The §182 HARD HOLD for SoloEmpire commercial/financial actions remains active;
no such action was taken. No force push, history rewrite, or overwrite of user
work occurred during this remediation.