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
| A7 fills uniqueness | `b251d79` / merge `bad83ac` | Unique index on `fills(order_id)` with duplicate pre-check; duplicate ledgers refuse to open (fail closed). Regression test covers DB rejection and reopen. |
| A11 API bind guard | `b251d79` / merge `bad83ac` | Non-loopback binds refused unless explicit opt-in; loopback default. Regression tests cover refusal, opt-in, and detection. |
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
| Full suite, pre-T9 code (`--durations=15`) | 100%, exit 0, no F/E; slowest: 132.11s T6 6-fold, 106.38s, 96.14s T8, 63.95s/61.39s T6 |
| Final code, `--timeout=180` | false timeout on the 132s T6 6-fold test (>180s under load); isolated re-run passes in 126s with `--timeout=300` |
| Final code, 90% prefix (`-x`, no failures) | all files before `test_tournament_pbo.py` pass |
| Final code, tournament file | 14/14 |
| Final code, full suite (six heaviest deselected, `--timeout=300`) | exit 0, 100%, no F/E; the six deselected are covered by `test_tournament_pbo.py` 14/14 and `test_t8_completion.py` 15/15 |
| Full suite, no deselection, `--timeout=300` (pre-A7/A11 tree) | 100%, exit 0, no F/E; 257 passed markers in the progress output. The log lacks pytest's summary line, so the exact pass/skip split isn't reliably extractable. |
| A7/A11 focused suite | 47/47 (1 pre-existing skip) |
| Data-window invariant + boundary tests | `4fad9fd` / merge `1804c87`; `tests/test_data.py` 26/26; data+end-to-end+backtest regressions 44/44; mutation-checked |
| Data-window integration coverage (stubbed) | `539eb6f` / merge `c6c8adc`; `tests/test_data.py` 29/29; partial-response guard mutation-checked |

The 180s global per-test timeout is too tight for this suite: the heaviest
test is a 6-fold T6 cycle at ~132s (126s in isolation). Use `--timeout=300`
or no global timeout, and/or mark heavy tests `slow`; do not treat an 180s
timeout as a code failure.

Runtime note: the suite is dominated by heavy backtests (the tournament PBO
file alone is 6m28s; one coverage/registry test is ~62s). This is a runtime
characteristic, not a hang. A single 100% wall-clock record was not obtained
in this environment; the segmented runs above are the verification record.

## Known open items

- A6: registry promotion requires approver/ref plus a passing validation
  metric, but approver identity is self-asserted in a local file registry
  (no cryptographic authentication). Residual accepted/documented, not fixed.
- T7/T8 independent re-review pending before those items are closed.
- Data-window validation is done: exact-grid completeness, inverted-range guard, 6 boundary tests, and 3 stubbed integration tests (partial fail-closed, Monday 1w alignment, store short-circuit); mutation-checked. Live-network tests remain opt-in/skipped by default.
- Documentation may still drift in files not updated here (e.g. README,
  ARCHITECTURE); reconciliation is ongoing.

## Next highest-priority actions

1. A6: decide with the owner whether to require a distinct validator identity
   or an external approval reference; implement only the chosen option with a
   back-compat path and tests, or document the residual.
2. Independent T7/T8 re-review.
3. Data-window validation and integration coverage (gap/partial-frame
   rejection, weekly-grid anchoring, embargo boundaries).
4. Obtain a single 100% full-suite record without deselections (parallelize
   or mark heavy tests `slow`) and update this file with final counts.

- T7/T8 independent re-review (2026-12-21): `docs/T7_T8_REVIEW.md`; T8 15/15 re-verified on the current tree; T7/T9 14/14 green post-T9 with no tournament code changed since; no open defects found.

- Verified baseline (2026-12-21): `docs/BASELINE_2026-12-21.md`; complete suite in three verified segments (T8 15/15, T7/T9 14/14, remaining 258 tests 100% exit 0), 272 collected, no F/E; single unbroken run still not captured due to the 600 s foreground cap.
- Audit closure (2026-12-21): A5/A7/A8/A9/A10/A11 fixed and merged (`5bc90b1`, `7aff832`, `bad83ac`); A6 remains OPEN as an owner decision — `docs/A6_PROMOTION_GATE_DECISION.md`.
- Read-only degradation monitoring (2026-12-21): `src/apex/monitoring/degradation.py`, 15 tests, mutation-checked; detection only (no promotion, registry mutation, or orders).
- Manifest-level degradation checks (2026-12-21): `monitoring/manifest.py`, 9 tests; rejects no-eligible-manifest and no-comparable-baseline.
- Monitoring CLI (2026-12-21): `python -m apex.monitoring MANIFEST BASELINE`, exit 0/1/3/2; read-only; 6 tests.
- Cycle-level monitoring (2026-12-21): optional `degradation_baseline` adds a read-only manifest section before the digest; status/lifecycle untouched; 1 end-to-end cycle test + 9 integration tests.
- Live data integration (2026-12-21): tests/integration/test_data_network.py now covers ensure_bars for 1h and Monday-opened 1w against Binance.US; 4/4 pass with APEX_ALLOW_NETWORK=1, skipped by default.
- CLI alerting (2026-12-21): `--alert-log` appends JSONL records on non-ok (or `--always-alert`); write failure exits 2 with stderr; 4 new tests.
- Alert-log rotation (2026-12-21): `--max-log-bytes N` rotates to PATH.1 before appending; 0 disables, negative exits 2; 3 new tests (13 CLI total).
- Multi-generation retention (2026-12-21): `--log-backups N` keeps .1-.N and shifts older backups out; < 1 exits 2; 2 new tests (15 CLI total).

## 2026-12-23 — CI/lint merge, PR #9, and main protection

- PR #7 merged `82b0e80` (CI workflow, ruff dev dep, 300s pytest cap); green run `51251429328` (ruff 48s, pytest 5m43s).
- PR #8 merged `a805859` (`Sequence` import, redundant local `hashlib` removal, retry-lambda bind, regression tests); green run `51254141806` (ruff 37s, pytest 8m42s). Independent review APPROVE with one wording correction: the SHA-256 test is a behavior test, not an F811 regression.
- PR #9 merged as `4cfab28` after independent review APPROVE and green CI (PR run `51257824564`: ruff 43s, pytest 7m52s; main run `51259172558`: ruff 33s, pytest 8m40s). The branch was synced with main and the doc now states the 20,000-permutation count. GitHub's required-review rule blocked the merge because the PR author cannot self-approve; the owner/admin merged explicitly with `--admin`, with the independent subagent APPROVE on record. Study: both hypotheses rejected (HGB -4.3058 bps/net bar, LR -1.7762; permutation p 0.242/0.356; MDE 19.53/26.63).
- PR #5 security/gateway branch: independent review **BLOCK** (do not merge). Findings: `order_from_any` hard-broken (self-contradictory `side`/`action` condition; TypeError for action mappings), a security allowlist bypass, a CI-gate downgrade, and merge conflicts with main. The gateway isolation work is strong but needs the blockers fixed and a re-review. Not merged.
- PR #6 hardening chain: merging with current main requires conflict resolution in 14 files (CI, docs, pyproject, api/config/ledger/models/risk_engine/tournament pipeline/stats; no test files). The branch has 67 commits not in main; main has 71 commits not in the branch (71/67 by `git rev-list --left-right --count main...origin/apex/d1-ci-timeout`). Hold/split for a bounded review after integration. The earlier clean-merge-tree read was incorrect; the actual merge shows 14 conflicts.
- Registry: experiment `apex-research-20261222`, run IDs `b67abd7e5c590d9bcfcc69baa5de1ba658da76a49c24ca37f37df8c22af7deb7` (HGB) and `e91d35f50e900227619191d8901e41fdc17669beab4adfead905fa77f86a31fb` (LR).
- Main protection enabled: PR required, status checks `ruff` + `pytest (full suite)` strict, 1 approval, dismiss stale, conversation resolution required, no force-push/delete; `enforce_admins=false` preserves owner emergency authority.
- Old PR triage: #5 security/process-isolated gateway (30 files, green 3.11/3.12) and #6 hardening chain (56 files, green 3.11/3.12) are substantive holds, not stale; #6's CI/timeout portion is superseded by #7/#8 but the branch has unique hardening. #4 is a small docs PR with no checks. No closes/merges without review/owner input.
- Local full suite remains green: 322 collected, 317 passed, 5 skipped, 0 failed/errors (five segments).
