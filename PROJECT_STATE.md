# PROJECT_STATE — APEX

Last updated: 2026-12-21 (Haiti Standard Time, UTC-05:00)
Repository: `C:/Users/metta/Desktop/APEX`
Branch: `main`
HEAD: `7266afe` — Merge T9 variance-aware DSR (merge of `6e003c1`)
Parent chain: `fd9ec85` (T7) ← `c1e27ca` (T6) ← `7aff832` (A5) ← `2d65bc2`
(T5–T8 integration).

The repository is a local, paper-trading-only quantitative research harness:
data ingestion, panel quality gates, tournament/research cycles, backtesting,
statistical validation, paper execution, a registry, and a read-only API. It
is not an autonomous trading institution. No live-order, credential, or
real-capital path exists or was enabled. The §182 HARD HOLD for SoloEmpire
commercial/financial actions remains active; no such action was taken.

## This session's changes (all merged to main)

| Change | Commit | Summary |
|---|---|---|
| A5 exposure-cap fix | `7a51852` / merge `7aff832` | `enforce_exposure_limits` no longer renormalizes past `max_weight`; long-only residual stays in cash, short side is clipped and trimmed. Three regression tests fail on the old implementation. |
| T6 per-hypothesis evidence | merge `c1e27ca` | Brings unmerged `af6d396`/`0c721bf`: per-hypothesis selected fold evidence in candidates, non-eligible records, and the manifest. |
| T7 rejected lifecycle | merge `fd9ec85` | Brings unmerged docs commit `513266d`; code was already in `2d65bc2`. |
| T9 DSR variance-aware | `6e003c1` / merge `7266afe` | Tournament DSR now uses the estimator variance and matches `apex/validation` to 1e-12; replaces the ignored-`sr_variance` unit-variance approximation that fed the 0.95 gate. |
| T9 review | `docs/T9_STATISTICAL_REVIEW.md` | Independent review with numerical evidence, root cause, resolution, and residual/unknown items. |
| Ledger/docs | `docs/TASK_LEDGER.md`, `AUDIT_FINDINGS.md`, this file | Task ledger, dependency map, status updates, and reconciliation. |

## Git state

- `main` contains the T5–T8 integration (`2d65bc2`) plus T6, T7, and T9 merges.
- Unmerged-at-start work is now integrated: T6 `af6d396`/`0c721bf`, T7
  `513266d`, A5 `7a51852`, T9 `6e003c1`.
- Backup refs preserved: `backup/pre-t5-t8-merge`,
  `backup/t5-t8-integration-20261221`. Worktrees for `apex-doc-reconciliation`,
  `APEX-program`, `apex-roadmap`, `APEX-t6`, `APEX-t7`, `APEX-t8` preserved.
- Local branches `fix/a5-exposure-cap` and `fix/t9-variance-aware-dsr` and the
  feature branches remain; none deleted, no rebase, no force push.
- Untracked and intentionally not committed: `data/`, `.idea/`,
  `.mypy_cache/`, `.git.bak-before-doc-reconciliation-20261218T184205/`.
  They were not modified or deleted.

## Verification (evidence)

| Check | Result |
|---|---|
| `tests/test_risk_engine.py` | 14/14 with fix; 3 new tests fail on the old implementation (mutation check) |
| `tests/test_tournament_pbo.py` | 14/14, 6m28s wall on this host |
| Focused T9 set (pbo + validation + parameter sensitivity) | 31/31 |
| Full suite, deselecting the known ~62s test | 255 passed, 3 skipped, exit 0, 100% (before the T9 edit) |
| Full suite with T9 edit, 90% prefix (`-x`, no failures) | all files before `test_tournament_pbo.py` pass |
| T9 edit on the tournament file | 14/14 |
| Single uninterrupted full-suite run | a single full run exceeds the 600s command cap (last attempts reached ~83% without a summary); segmented coverage is complete |

Runtime note: the suite is dominated by heavy backtests (the tournament PBO
file alone is 6m28s; one coverage/registry test is ~62s). This is a runtime
characteristic, not a hang. A single 100% wall-clock record was not obtained
in this environment; the segmented runs above are the verification record.

## Known open items

- A6: registry promotion requires approver/ref plus a passing validation
  metric, but approver identity is self-asserted in a local file registry
  (no cryptographic authentication). Residual accepted/documented, not fixed.
- A7: `fills` has no `UNIQUE(order_id)`; `record_fill` has Python guards but
  no DB constraint. Open.
- A11: API defaults to loopback, but `--host` is unguarded and there is no
  origin check. Open.
- T7/T8 independent re-review pending before those items are closed.
- Data-window validation and integration coverage remain a next-phase item.
- Documentation may still drift in files not updated here (e.g. README,
  ARCHITECTURE); reconciliation is ongoing.

## Next highest-priority actions

1. A7: add a DB-level unique constraint/guard on `fills(order_id)` with a
   duplicate pre-check and fail-closed migration, plus a regression test.
2. A11: refuse non-loopback binds unless an explicit opt-in is given, and add
   an origin check for any state-changing API route, plus a test.
3. A6: decide with the owner whether to require a distinct validator identity
   or an external approval reference; document the residual if not.
4. Independent T7/T8 re-review.
5. Data-window validation and integration coverage (gap/partial-frame
   rejection, weekly-grid anchoring, embargo boundaries).
6. Obtain a single 100% full-suite record (parallelize or mark slow tests)
   and update this file with the final counts.
