# Current Cleanroom PR #5 Verification — 2026-12-19

**Status:** SUPERSEDED by PR #13 (merged 2026-12-23, main `fd8575d`). PR #5 was closed as superseded; see `docs/CURRENT_STATUS_20261223.md`. This file remains the pre-merge verification record.
`8f991459ae9c540959f124b9efac80f3e64a8441`. Merge authorization: NOT GRANTED.
No merge performed. `main` and the dirty main worktree are untouched. No force
push, history rewrite, live trading, credentials, private endpoints, or order
execution.

**HEAD/CI:** This file is the pre-push verification record. The final branch
HEAD SHA and the Python 3.11/3.12 CI results are recorded in the PR #5 body
after the push/run; this file's local results are below. CI requires a push to
trigger, so the PR body is the final evidence.

## Local verification (Python 3.14.9)

- Full suite: **268 passed, 2 skipped, exit 0**; two consecutive clean runs:
  147.20s and 142.91s. The two skipped tests are live Binance.US network
  integration tests (`APEX_ALLOW_NETWORK=1` unset).
- Focused: `tests/test_backtest_regressions.py` **25/25**;
  `tests/test_data.py` **27/27**; `tests/test_gateway_child.py` **38/38**; the
  hermetic cwd test `test_dash_p_prevents_hostile_cwd_shadowing` **1/1** with
  its negative control.
- `python -m py_compile` on edited files: exit 0.
- `git diff --check`: clean (exit 0); no trailing whitespace in the new
  workflow.
- One earlier full-suite run (before the final two clean runs) had a single
  `GatewayTimeoutError` in
  `test_fetch_ohlcv_rejects_duplicate_timestamps` during gateway-child
  startup. The same test passes 3/3 in isolation, the full file passes 3/3,
  and two consecutive full suites pass 268/2. That earlier run is recorded as
  an environmental/leftover timeout, not a reproducible defect; no retry or
  order masking was added.
- CI run `50448918283` (Python 3.11/3.12) initially failed at
  `test_child_environment_is_allowlisted` because it asserted Windows-only
  `SYSTEMROOT`/`SystemRoot` on Linux. Fixed by making that assertion
  conditional (`os.name == "nt"`); the security assertions (no inherited
  secrets, rebuilt `PATH`/`PYTHONPATH`) are unchanged. A cold-start flake at
  5s/15s was handled by a 30s child-startup bound (security assertions and
  `max_attempts` unchanged). Final CI results are in the PR #5 body after the
  rerun.

## Remediation items and evidence

1. **Hermetic lifecycle cwd test.** `tests/test_lifecycle.py` now uses a unique
   hostile module, clears `PYTHONPATH`, and runs a negative control without
   `-P` (module imported) and a `-P` case (module not imported, non-zero exit).
   The security assertion that `-P` prevents hostile cwd shadowing is preserved.
2. **Docs/verification reconciliation.** `docs/CURRENT_PR5.md` is the current
   record; historical root docs and the ledger's older counts are labeled.
   `git diff --check` passes; trailing whitespace fixed; the PR body is
   updated with final results/CI after push.
3. **CI coverage.** `.github/workflows/ci.yml` runs the full suite on Python
   3.11 and 3.12 on push/PR; merge requires green checks (not authorized here).
4. **Gateway exchange identity.** `build_exchange` validates only
   `api.public`/`api.private` (and top-level public/private) and rejects any
   foreign/mixed URL; it also rejects a non-binanceus id, non-spot
   `defaultType`, and credential-like options. Regression tests cover
   foreign/mixed URLs, identity, market type, real ccxt binanceus URLs, and
   eight credential keys. Trusted-input assumption: the trusted gateway
   child/process supplies the exchange object; a malicious child is outside
   the trusted-child model (no OS sandbox/attestation).
5. **API/documentation inconsistencies.** `Panel.quality` now accepts
   `expected_rows` (total-row contract for the covered window; integral/NumPy;
   bool/negative/non-integral fail closed) and `expected_timeframe` (must
   match the panel timeframe); window indices/symbols remain the identity,
   and row counts alone are not identity. `PublicMarketDataClient` rejects the
   removed in-process `exchange` and ccxt `options` constructor arguments with
   `SafetyViolation` and a migration note; use `gateway_command=...` for a
   trusted child. Tests cover keyword/positional removal.

## Changed files for this remediation

- `src/apex/backtest/panel.py`
- `src/apex/data/adapter.py`
- `src/apex/data/gateway.py`
- `tests/test_backtest_regressions.py`
- `tests/test_data.py`
- `tests/test_gateway_child.py`
- `tests/test_lifecycle.py`
- `.github/workflows/ci.yml` (new)
- `docs/CURRENT_PR5.md` (new)
- `docs/DEVELOPMENT_LEDGER.md`
- `docs/security/gateway-hardening.md`
- `KNOWN_ISSUES.md`, `NEXT_ACTIONS.md`, `PROJECT_STATE.md`,
  `VERIFICATION_REPORT.md`, `docs/BASELINE_AUDIT.md` (historical snapshots
  labeled; current evidence above)

The full PR vs `main` changed-file list and final HEAD SHA are in the PR #5
body after push. The prior 18-commit branch is preserved; no history rewrite.

## Historical snapshots (not current)

- `VERIFICATION_REPORT.md`, `PROJECT_STATE.md`, `KNOWN_ISSUES.md`,
  `NEXT_ACTIONS.md` contain the original APEX worktree at `617612b`
  (`fix/a3-order-lifecycle`), with historical counts such as 168/2 and
  240/238. Those are not the cleanroom PR #5 result.
- `docs/DEVELOPMENT_LEDGER.md` contains 2026-12-17/18 records (212/2, 238/2,
  240/238) that predate the current 268/2 clean runs.
- `docs/BASELINE_AUDIT.md` is a 2026-12-04 baseline audit of a different
  repository state; it is historical.

## Residual risks / not claimed

- Process isolation is not an OS sandbox; the gateway child is trusted code.
- A custom `gateway_command` without `-P`, editable/zip installs,
  SSL_CERT_FILE trust-store, and parent-environment trust remain residuals for
  the default-child hardening.
- Nonce/generation/anti-replay is not implemented; breaker/spawn registries
  are process-local; custom size limits need a matching child build.
- Live Binance.US network integration is skipped by default; the real ccxt
  test checks URL/identity construction, not live API behavior.
- Large-payload/load testing and formal concurrency/thread-safety proofs are
  not complete; concurrent 8-thread tests pass.
- No live trading, order execution, credentials, or private endpoints were
  enabled; no merge.

## Verification gates

- [x] Focused regression results (above).
- [x] Complete suite results (268/2, two clean runs).
- [ ] Python 3.11/3.12 CI results — workflow added; final results in PR #5
  body after the push/run. CI cannot run before the push that triggers it.
- [x] `git diff --check` passing.
- [x] Security regression results for gateway identity.
- [ ] Updated PR description — final CI results/SHA recorded in PR #5 body
  after the run.
- [ ] Exact changed-file list/final commit SHA — recorded in PR #5 body after
  push (this file is the pre-push record).
- [x] Main worktree untouched.