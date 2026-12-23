# APEX Development Ledger

## Cycle 1 — 2026-12-17

| Field | Value |
|---|---|
| Commit | `56a199baeb0ef37ab63c4e113affb3671cde0b0c` |
| Branch | `fix/config-boolean-validation` |
| Remote | `origin/fix/config-boolean-validation` |
| Date (UTC) | 2026-12-17T19:58Z |
| Objective | Architecture/safety audit; implement the highest-priority low-risk fail-closed configuration fix. |
| Files changed | `src/apex/config.py`, `tests/test_config.py`, `docs/DEVELOPMENT_LEDGER.md` |
| Tests executed | Targeted `test_non_boolean_flags_are_rejected` (3 cases); full default suite; `py_compile` on edited files |
| Results | Targeted: 3/3 pass after the RED run showed 3/3 failing. Full default suite: **177 passed, 2 skipped** (exit 0). `py_compile`: OK. |
| Remaining limitations | `PublicExchangeView` can still reach the raw exchange through `_exchange` (finding 2); `LocalDataStore.upsert` still silently overwrites/rekeys bars (finding 3). PR #1 is open; production finding-2 implementation is not authorized/started. No live trading or credential use. |
| Push verification | Fix commit `56a199b…` equals `origin/fix/config-boolean-validation`; this ledger commit is a separate documentation commit. |

### Audit findings ranked by impact × success probability × leverage

1. **Fail-closed configuration boolean coercion (implemented).** `bool()` accepted strings/integers: `public_only = "false"` became `True`, and `live_enabled = 0` became `False`. Added strict `_boolean` parsing for `exchange.public_only`, `exchange.enable_rate_limit`, and `paper.live_enabled`.
2. **PublicExchangeView boundary bypass (design/prototype complete; production not implemented).** The view stores the raw exchange as `_exchange`, so `view._exchange`, `vars(view)`, `dir(view)`, `inspect.getmembers`, and bound-method `__self__` can recover it. A process-isolated gateway prototype passes 12/12 adversarial checks; production integration requires authorization.
3. **Data-store overwrite/rekey semantics (recommended, not implemented).** `LocalDataStore.upsert` uses `ON CONFLICT ... DO UPDATE` and overwrites OHLCV/`fetched_at`; `_prepare_frame` also discards frame `symbol`/`timeframe` columns and re-keys under the arguments. The behavior is documented as idempotent, so the recommendation is an explicit provenance/conflict policy rather than assuming a defect.

### Cycle 1 update — 2026-12-17 (after PR #1)

- GitHub authentication restored through Git Credential Manager (account `MettaSangha`); no credentials were printed. The repo-local scratch helper override was removed; the global GCM helper is configured.
- Ledger commit `daf89710d81f2d2389069ff7a9780e5807626d6a` was pushed; remote branch `fix/config-boolean-validation` matches local HEAD at that point.
- PR #1 opened: https://github.com/MettaSangha/APEX/pull/1 — state `open`, base `main`, head `fix/config-boolean-validation`, mergeable, 0 check runs (the repository has no CI workflow configured).
- Finding 2: current `PublicExchangeView` leaks the raw exchange through `_exchange`, `vars`, `dir`, `inspect.getmembers`, and bound-method `__self__`. A scratch process-isolated gateway prototype passes 12/12 adversarial checks, including GC/pickle/dir/inspect/closed-handle cases. Production gateway/client code is not implemented or authorized yet.

### Next objective

Address finding 2 with a narrow test and a design review before implementation; then decide whether finding 3 warrants an append-only/provenance store change.

---

## Status snapshot (2026-12-23)

PR #13 is merged to main (merge commit `fd8575d`; main tip `74cbde8`): process-isolated gateway BLOCK/HIGH
remediation plus the `1w` `bar_floor` floor-division fix. CI is green (ruff
44s, full suite 7m59s, 3.11 6m53s, 3.12 7m57s). PR #5 is closed/superseded
by PR #13. The PR #5 section below is historical. This snapshot points to
`docs/CURRENT_STATUS_20261223.md`, which records the MEDIUM verification
status. This ledger is a historical snapshot and does not supersede that
record.

## PR #5 — Process-Isolated Exchange Gateway


**Date:** 2026-12-17  
**Branch:** `security/process-isolated-exchange`  
**Baseline:** `8f991459ae9c540959f124b9efac80f3e64a8441`  
**Scope:** Clean-room repository only. The original `C:\Users\metta\Desktop\APEX` was not modified. No live trading, credentials, private endpoints, order submission, PR merge, or history rewrite.

> **Current status (2026-12-19):** PR #5 is open on `security/process-isolated-exchange`; local full suite **268 passed / 2 skipped** in two consecutive clean runs; the CI workflow has been added; the final HEAD SHA and 3.11/3.12 CI results are recorded in the PR #5 body after the push/run. The 2026-12-17/18 sections below are historical snapshots (212/2, 238/2, 240/238); current evidence is in `docs/CURRENT_PR5.md`.

## Status

Implemented and verified on a feature branch. The production data path now uses a child-process gateway that owns the CCXT exchange and exposes a strict JSON-RPC allowlist. The in-process `PublicExchangeView` / `enforce_public_only` helpers were removed because they retained the raw exchange and allowed recovery through attribute access or introspection.

Implementation commits:

- `3e247d0f3ae66ba4fa494f1e6be8c54174750b1b` — `feat(data): add process-isolated exchange gateway and client`
- `bdc4ee0cd3d9c77fd891332bef13fb54a946dd00` — `fix(safety): remove leaky in-process public exchange view`
- `7f81d235a583b28adb82d747435512d79eb11e40` — `fix(gateway): reject credential-like exchange options`
- `e8c598e...` — `fix(data/gateway): strict data validation and lifecycle/circuit integration` (C4 + adapter lifecycle/circuit integration)
- `9e6efb2...` — `fix(gateway): process-tree supervision, env allowlist, size limits, and C6 regressions` (C1/C2/C8 + circuit breaker module/C6 tests)

This ledger and `docs/security/gateway-hardening.md` are documentation records on the same branch. As of the 2026-12-17 record, the remediation commits were local and not pushed and no PR was opened. As of 2026-12-19, PR #5 is open and the branch has been pushed; merge is not authorized/performed. The final HEAD/CI results are in the PR #5 body; current evidence is in `docs/CURRENT_PR5.md`.

## Architecture

### Components

1. **Gateway child (`src/apex/data/gateway.py`)**
   - Owns the `ccxt.binanceus` spot exchange. It builds the exchange, validates `id == binanceus` and `defaultType == spot`, and requires an `api.binance.us` public URL.
   - Reads newline-delimited JSON-RPC requests from stdin and writes one JSON response per line to stdout.
   - Allows only: `hello`, `fetch_ohlcv`, `fetch_trades`, `fetch_order_book`, `fetch_markets`, `fetch_timeserviceparams`, `load_markets`, `fetch_ticker`.
   - Rejects unknown methods, unexpected fields, wrong types, boolean ids, duplicate keys, NaN/Infinity, and oversized messages.
   - Enforces parameter limits: OHLCV/trades `limit <= 1000`, order-book `limit <= 5000`, positive integer `since`, supported timeframes.
   - Maps exchange exceptions to typed remote errors (`network_error`, `exchange_error`, `internal_error`); does not return exchange internals or credentials.
   - Never exposes the exchange object or any private/order/balance method.

2. **Parent client (`src/apex/data/gateway_client.py`)**
   - Spawns the child as a subprocess and communicates over pipes with a reader thread and per-request futures.
   - Parses responses strictly, enforces response-line size caps and timeouts, rejects unknown ids/schema violations, and fails closed.
   - Supports bounded retries for transient transport/remote errors; terminates and respawns the child on connection/timeout/protocol failures.
   - `PublicMarketDataClient` holds a `GatewayConnection`, not the exchange. It adds schema validation, OHLCV normalization, range pagination/merging, and conflict detection.

3. **Safety removal**
   - `PublicExchangeView` and `enforce_public_only` were removed from `src/apex/safety.py`. A regression test asserts they are absent. The old view retained the raw exchange and was not a secure boundary.

### Request flow

`PublicMarketDataClient.fetch_ohlcv` validates symbol/timeframe/limit locally, sends a JSON-RPC `fetch_ohlcv` request, receives raw rows, validates the row shape, normalizes to the APEX DataFrame schema, and applies retry/backoff. `fetch_range` paginates with `since = last_ts + timeframe_ms`, merges by timestamp, rejects conflicting duplicates, and returns only `[start, end)`.

### Lifecycle and process handle

The client starts the child on construction, sends `hello`, and validates the returned `id == binanceus`, `market_type == spot`, and `public_only is True`. On close, it terminates the child. If the child exits, hangs, or violates the protocol, the connection is marked broken, terminated, and respawned on the next retry with the same trusted command/settings.

**Process-handle residual (explicit):** the parent intentionally retains a `GatewayConnection` and its `subprocess.Popen` handle so it can manage lifecycle, retries, and termination. The security objective is preventing recovery of the exchange object and private capabilities — not concealing that a gateway subprocess exists. `test_parent_holds_gateway_connection_not_exchange` asserts the parent holds a connection/process and that the fake exchange marker is absent from the parent's `__dict__` and `repr`. Pickling fails closed because the connection/process handle is not serializable. This residual is intentional and documented; it is not an exchange-object leak.

## Threat model

### Threats addressed

- Recovering the raw exchange through ordinary attribute access, `vars`, `dir`, `inspect`, bound-method `__self__`, or serialization.
- Calling private, order, balance, account, futures, or derivatives methods through the data client or gateway.
- Malformed, oversized, duplicate-key, NaN/Infinity, wrong-typed, or non-object RPC input.
- Malicious or corrupt responses with unknown ids, extra fields, boolean ids, or oversized payloads.
- Child hangs, exits, or protocol violations causing silent bad data.
- Non-public exchange identity (wrong id, non-spot market type, or non-public URL advertisement).

### Mitigations

- Separate child process: the parent never receives the exchange object.
- Strict method allowlist and per-method parameter schemas in the child.
- Strict response parsing and schema validation in the parent.
- Request/response byte caps and per-request timeouts; fail closed on violations.
- Transient-only retries with backoff; permanent errors are not retried.
- Child termination and respawn on transport/protocol failure; `close()` terminates the child.
- Regression tests for introspection, serialization, lifecycle, malformed messages, unauthorized methods, child termination, non-public hello, and process-handle residual.

### What is not claimed

- **Not** protection against OS-level compromise, arbitrary code execution, or a malicious child process. Process isolation limits accidental exposure of the exchange object; it is not a sandbox, seccomp profile, container, or hardware isolation boundary.
- **Not** protection if `gateway_command` is supplied with untrusted input. It is a trusted test/extension hook; production uses the default `python -m apex.data.gateway` command.
- **Not** protection against denial of service from a child that consumes resources; request timeouts and retries bound a single call, but a malicious local process can still consume resources.
- **Not** a claim that the client is a general-purpose thread-safe queue. Concurrent calls are supported and tested (8 threads, one child); the connection serializes requests and the client lifecycle state machine serializes connection management. Close during an in-flight call fails closed. Multi-client ordering/accounting still needs external synchronization.
- **Not** a replacement for OS credential management. The child has no API keys by construction, but if the host or child environment is compromised, that is outside this boundary.

## Test evidence

Final full default suite on the committed implementation (before this ledger commit):

```text
212 passed, 2 skipped in 102.37s
exit code: 0
```

The two skipped tests are live Binance.US network integration tests (`APEX_ALLOW_NETWORK=1` not set). The default suite includes the new gateway, parent-client, data, and safety tests.

**Current full default suite (2026-12-19, before the final docs commit):** **268 passed, 2 skipped, exit 0** in two consecutive clean runs (147.20s and 142.91s). The current verification record is `docs/CURRENT_PR5.md`.

Targeted coverage:

- `tests/test_data.py` — gateway-backed normalization, invalid OHLC, duplicate timestamps, transient retry, permanent-error no-retry, pagination/conflict detection, invalid ranges/bad symbols, empty schema, private-method blocking, process-handle residual, close/respawn, default child hello, store behavior.
- `tests/test_gateway_child.py` — child hello/fetch/ticker, unauthorized `create_order`/`fetch_balance`, invalid params, extra request fields, missing id/method, boolean id, malformed JSON/duplicate keys/NaN/Infinity, oversized request termination, credential-like `build_exchange` options rejection.
- `tests/test_gateway_client.py` — malformed/duplicate/NaN/unknown-id/oversized responses, boolean response id, unserializable params, hung-child timeout/termination, child exit failure, idempotent close, non-public hello rejection, pickle fail-closed, malformed/timeout client fail-closed.
- `tests/test_safety.py` — asserts the leaky `PublicExchangeView`/`enforce_public_only` API is absent; credential/config safety tests remain.

Adversarial matrix covered: introspection/attribute recovery, serialization/pickle, lifecycle/close/respawn, child termination, hung child/timeout, malformed JSON, duplicate keys, NaN/Infinity, oversized request/response, boolean/string ids, unknown response ids, extra fields, unauthorized methods, non-public exchange identity, and fail-closed errors.

Additional checks:

```text
python -m compileall ...        exit 0
git diff --check                clean
```

## Verification criteria and remaining work

Verified:

- Full default suite green on the committed implementation.
- Adversarial gateway/client tests pass.
- Complete diff reviewed; no whitespace errors.
- Implementation commits created and pushed; remote SHA verified below.

Not done / remaining:

- Live Binance.US integration test (`APEX_ALLOW_NETWORK=1`) was not run; it is skipped by default. The default child `hello` is tested without network, but real ccxt/public API behavior is not exercised end-to-end here.
- OS-level sandboxing/seccomp/container isolation is not implemented; process isolation only.
- Large-payload/load testing and formal concurrency/thread-safety hardening are not completed.
- Remote-error classification and gateway metrics/alerting are basic; production monitoring is a follow-up.
- C5 nonce/generation protection is not implemented and is outside the trusted-child model; the breaker/spawn registries are process-local, not distributed; custom size limits require a matching child build.
- No live trading, order execution, credentials, or private endpoints were added or enabled.

## Push verification (historical 2026-12-17)

- `git push -u origin security/process-isolated-exchange` succeeded.
- The earlier ledger commit `18e6b995d8a36e15c77ecb434a1b330e58acc912` was verified at remote head `18e6b995d8a36e15c77ecb434a1b330e58acc912`.
- Implementation hardening commit `7f81d235a583b28adb82d747435512d79eb11e40` is the latest implementation commit at that time.
- This ledger update is a docs-only commit after the hardening commit; the earlier push-verification note (`25810d8`) predates the hardening commit. The branch was pushed and `git ls-remote` was used to verify the remote head.
- No pull request was opened or merged at that time; no live trading, credentials, private endpoints, or order submission were enabled.

## Push/PR status (2026-12-19)

- PR #5 is OPEN on `security/process-isolated-exchange`; merge authorization is NOT GRANTED and no merge was performed.
- The remediation branch was pushed; the exact final HEAD SHA and 3.11/3.12 CI results are recorded in the PR #5 body after the run. This docs commit is the documentation record; the PR body carries the final SHA/CI.
- `main` and the dirty main worktree were not entered, modified, staged, or cleaned. No force push, history rewrite, live trading, credentials, private endpoints, or order submission.

## Remediation C1–C8 (2026-12-17)

Full matrix, trusted-child/nonce-generation assessment, size-limit alignment, and residual risks: `docs/security/gateway-hardening.md`.

- C1: explicit child env allowlist/rebuilt `PATH`; PYTHONPATH rebuilt from trusted roots (no verbatim inheritance; optional `trusted_pythonpath` for external/extension commands); tests `test_child_environment_is_allowlisted`, `test_child_does_not_inherit_untrusted_pythonpath`, `test_child_environment_trusted_pythonpath`; residual cwd/`-m` shadowing, editable/zip installs, SSL_CERT_FILE trust-store, and parent-env trust.
- C2: Windows Job Object kill-on-job-close/`AssignProcessToJobObject`, POSIX process-group fallback; tree/abrupt tests.
- C3/C7: client lifecycle state machine/single-flight/finalizer/close-fails-closed; concurrent/close/respawn tests.
- C4: strict numerics/timestamps/rows, pagination gap/continuity/completeness, `on_gap` modes, grid alignment, typed trade/order-book schemas; 12 `test_data_integrity.py` tests + `test_data.py`.
- C5: trusted-child model documented; nonce/generation assessed (per-connection ids only; no anti-replay token); residual outside the trusted-child model.
- C6: process-local breaker with bounded backoff/cooldown, `is_open`/recovery probes, crash-count retention, spawn-rate limiter; repeated-crash/spawn-storm tests.
- C8: 64 KiB/64 MiB defaults aligned, pre-write rejection, oversized-request regression; custom child-limit caveat documented.

Verification: full suite twice after the final edits, exit 0 both times, 238 collected (2 skipped live-network, 236 passed); `test_lifecycle.py` 9 passed; `test_data.py` + `test_data_integrity.py` 39 passed; `py_compile` exit 0; no orphaned test/helper processes; clean Git status after committing. Code/test commits: `e8c598e` (data/gateway validation/lifecycle/circuit integration) and `9e6efb2` (gateway process safety/env/size/C6 regressions), local only. This ledger/docs commit is the documentation record; its SHA is the final HEAD.

Residual: process isolation is not an OS sandbox; the child is trusted; nonce/generation protection is not implemented; breaker/spawn are process-local; custom size limits need a matching child; live network/large-payload/formal concurrency remain unverified. No live trading/orders/credentials/private endpoints.

## PYTHONPATH isolation fix (2026-12-18)

Clean full suite alone: exit 0 (238 collected, 2 skipped live-network, 236 passed). The two PYTHONPATH regression tests fail pre-fix (untrusted `sitecustomize` marker written; `_child_environment()` TypeError) and pass post-fix. The default gateway command now runs with `-P`; the focused `-P` command/order test and hostile-cwd shadowing probe pass, and the clean full suite remains exit 0. Independent review was interrupted after the PYTHONPATH regression check with no final verdict; the clean full suite is the parent's verification. Residual: a custom `gateway_command` without `-P`, editable/zip installs, SSL_CERT_FILE trust-store, and parent-env trust noted in the C1 row remain open; `-P`/cwd hardening is complete for the default command.

## API contract fixes (2026-12-19)

- `Panel.quality` now accepts `expected_rows` (total-row contract for the covered window; integral/NumPy integers; bool/negative/non-integral fail closed) and `expected_timeframe` (must match the panel timeframe). Window indices/symbols remain the identity; row counts alone are not window identity. `run_backtest` still reports the effective run window via start/end and symbols. Regressions in `tests/test_backtest_regressions.py`.
- `PublicMarketDataClient` rejects the removed in-process `exchange` and ccxt `options` constructor arguments with `SafetyViolation` and a migration note; use `gateway_command=...` for a trusted child. Keyword and positional `exchange` calls and the `options` keyword are covered by tests in `tests/test_data.py`. This is intentionally fail-closed: restoring either parameter would reintroduce the in-process object or forward options to the isolated child.
- The `docs/CURRENT_PR5.md` record, the PR #5 body, and the CI workflow are the current verification path; older ledger counts remain historical.

## Current verification summary

Local full suite: **268 passed, 2 skipped, exit 0**, two consecutive clean runs (147.20s, 142.91s). Focused suites: `test_backtest_regressions.py` 25/25, `test_data.py` 27/27, `test_gateway_child.py` 38/38, cwd test 1/1. `py_compile` exit 0; `git diff --check` clean. Python 3.11/3.12 CI results and the final branch HEAD SHA are in the PR #5 body after the push/run. No merge; no live trading/credentials/private endpoints/orders.