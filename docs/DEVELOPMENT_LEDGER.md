# APEX Development Ledger — Reconciliation

**Authorization:** AUTH-APEX-DOC-001 (documentation reconciliation across APEX Git branches)
**Prepared:** 2026-12-18 (Haiti Standard Time, UTC-05:00)
**Base:** `main` at `5339a73` (local) / `8f99145` (`origin/main`, the merge base of all three source branches)
**Scope:** Documentation-only reconciliation of the historical Cycle 1, process-isolated exchange, and Wave 0 records. This branch changes only `docs/DEVELOPMENT_LEDGER.md`; it does not merge, close, or modify PR #1, PR #2, or any source branch.

## Reconciliation basis and ancestry

- `origin/fix/config-boolean-validation` tip `6aad45f`; merge base with `main` `8f99145`; PR #1 open, not merged.
- `origin/security/process-isolated-exchange` tip `8176531`; merge base with `main` `8f99145`; no PR opened or merged per its own ledger.
- `origin/wave-0-hardening` tip `e1a6383`; merge base with `main` `8f99145`; PR #2 open, not merged.
- Local `main` `5339a73` is one commit ahead of `origin/main` (`8f99145`) — the T4 PBO eligibility documentation commit. It is the appropriate base for this documentation-only branch.
- None of the three source branches is an ancestor of `main`; this ledger does not imply they were merged or that later work existed during Cycle 1.

## Cycle 1 — 2026-12-17 (configuration boolean validation)

**Source:** `origin/fix/config-boolean-validation` (`daf8971` ledger, `6aad45f` final docs commit), PR #1.

| Field | Value |
|---|---|
| Date (UTC) | 2026-12-17T19:58Z |
| Objective | Architecture/safety audit; implement the highest-priority low-risk fail-closed configuration fix. |
| Commit | `56a199baeb0ef37ab63c4e113affb3671cde0b0c` (`fix: reject non-boolean safety flags in config`) |
| Branch | `fix/config-boolean-validation` (`origin/fix/config-boolean-validation`) |
| Files changed | `src/apex/config.py`, `tests/test_config.py`, `docs/DEVELOPMENT_LEDGER.md` |
| Tests executed | Targeted `test_non_boolean_flags_are_rejected` (3 cases); full default suite; `py_compile` on edited files |
| Results | Targeted: 3/3 pass after the RED run showed 3/3 failing. Full default suite: **177 passed, 2 skipped** (exit 0). `py_compile`: OK. |
| Remaining limitations | `PublicExchangeView` can still reach the raw exchange through `_exchange` (finding 2); `LocalDataStore.upsert` still silently overwrites/rekeys bars (finding 3). PR #1 is open; production finding-2 implementation is not authorized/started. No live trading or credential use. |
| Push verification | Fix commit `56a199b…` equals `origin/fix/config-boolean-validation`; `daf89710d81f2d2389069ff7a9780e5807626d6a` (ledger) was pushed; final docs commit `6aad45f` is the current branch head. PR #1: https://github.com/MettaSangha/APEX/pull/1 — state `open`, base `main`, head `fix/config-boolean-validation`, mergeable, 0 check runs (no CI workflow configured). |

### Audit findings ranked by impact × success probability × leverage

1. **Fail-closed configuration boolean coercion (implemented).** `bool()` accepted strings/integers: `public_only = "false"` became `True`, and `live_enabled = 0` became `False`. Added strict `_boolean` parsing for `exchange.public_only`, `exchange.enable_rate_limit`, and `paper.live_enabled`.
2. **PublicExchangeView boundary bypass (design/prototype complete; production not implemented).** The view stores the raw exchange as `_exchange`, so `view._exchange`, `vars(view)`, `dir(view)`, `inspect.getmembers`, and bound-method `__self__` can recover it. A process-isolated gateway prototype passes 12/12 adversarial checks; production integration requires authorization.
3. **Data-store overwrite/rekey semantics (recommended, not implemented).** `LocalDataStore.upsert` uses `ON CONFLICT ... DO UPDATE` and overwrites OHLCV/`fetched_at`; `_prepare_frame` also discards frame `symbol`/`timeframe` columns and re-keys under the arguments. The behavior is documented as idempotent, so the recommendation is an explicit provenance/conflict policy rather than assuming a defect.

### Cycle 1 update — 2026-12-17 (after PR #1)

- GitHub authentication restored through Git Credential Manager (account `MettaSangha`); no credentials were printed. The repo-local scratch helper override was removed; the global GCM helper is configured.
- Ledger commit `daf89710d81f2d2389069ff7a9780e5807626d6a` was pushed; remote branch `fix/config-boolean-validation` matched local HEAD at that point.
- PR #1 opened: https://github.com/MettaSangha/APEX/pull/1 — state `open`, base `main`, head `fix/config-boolean-validation`, mergeable, 0 check runs (the repository has no CI workflow configured).
- Finding 2: current `PublicExchangeView` leaks the raw exchange through `_exchange`, `vars`, `dir`, `inspect.getmembers`, and bound-method `__self__`. A scratch process-isolated gateway prototype passes 12/12 adversarial checks, including GC/pickle/dir/inspect/closed-handle cases. Production gateway/client code is not implemented or authorized yet.
- Next objective: address finding 2 with a narrow test and a design review before implementation; then decide whether finding 3 warrants an append-only/provenance store change.

## Process-Isolated Exchange Gateway — 2026-12-17

**Source:** `origin/security/process-isolated-exchange` (`18e6b99` initial ledger, `25810d8` push verification, `dc1ee85` credential guard/final verification, `8176531` chronology correction). No PR was opened or merged per its own ledger.

**Baseline:** `8f991459ae9c540959f124b9efac80f3e64a8441`
**Scope:** Clean-room repository only. The original `C:\Users\metta\Desktop\APEX` was not modified. No live trading, credentials, private endpoints, order submission, PR merge, or history rewrite.

### Status and implementation commits

Implemented and verified on a feature branch. The production data path uses a child-process gateway that owns the CCXT exchange and exposes a strict JSON-RPC allowlist. The in-process `PublicExchangeView` / `enforce_public_only` helpers were removed because they retained the raw exchange and allowed recovery through attribute access or introspection.

- `3e247d0f3ae66ba4fa494f1e6be8c54174750b1b` — `feat(data): add process-isolated exchange gateway and client`
- `bdc4ee0cd3d9c77fd891332bef13fb54a946dd00` — `fix(safety): remove leaky in-process public exchange view`
- `7f81d235a583b28adb82d747435512d79eb11e40` — `fix(gateway): reject credential-like exchange options`

The ledger is a separate documentation commit on the same branch.

### Architecture

1. **Gateway child (`src/apex/data/gateway.py`)** — owns the `ccxt.binanceus` spot exchange; builds the exchange, validates `id == binanceus` and `defaultType == spot`, requires an `api.binance.us` public URL; reads newline-delimited JSON-RPC from stdin and writes one JSON response per line to stdout; allows only `hello`, `fetch_ohlcv`, `fetch_trades`, `fetch_order_book`, `fetch_markets`, `fetch_timeserviceparams`, `load_markets`, `fetch_ticker`; rejects unknown methods, unexpected fields, wrong types, boolean ids, duplicate keys, NaN/Infinity, and oversized messages; enforces OHLCV/trades `limit <= 1000`, order-book `limit <= 5000`, positive integer `since`, supported timeframes; maps exchange exceptions to typed remote errors; never exposes the exchange object or private/order/balance methods.
2. **Parent client (`src/apex/data/gateway_client.py`)** — spawns the child and communicates over pipes with a reader thread and per-request futures; parses responses strictly; enforces response-line size caps and timeouts; rejects unknown ids/schema violations; fails closed; supports bounded retries for transient transport/remote errors; terminates and respawns the child on connection/timeout/protocol failures; `PublicMarketDataClient` holds a `GatewayConnection`, not the exchange, and adds schema validation, OHLCV normalization, range pagination/merging, and conflict detection.
3. **Safety removal** — `PublicExchangeView` and `enforce_public_only` were removed from `src/apex/safety.py`; a regression test asserts they are absent.

### Request flow and lifecycle

`PublicMarketDataClient.fetch_ohlcv` validates symbol/timeframe/limit locally, sends a JSON-RPC `fetch_ohlcv` request, receives raw rows, validates the row shape, normalizes to the APEX DataFrame schema, and applies retry/backoff. `fetch_range` paginates with `since = last_ts + timeframe_ms`, merges by timestamp, rejects conflicting duplicates, and returns only `[start, end)`.

The client starts the child on construction, sends `hello`, and validates the returned `id == binanceus`, `market_type == spot`, and `public_only is True`. On close, it terminates the child. If the child exits, hangs, or violates the protocol, the connection is marked broken, terminated, and respawned on the next retry with the same trusted command/settings.

**Process-handle residual (explicit):** the parent intentionally retains a `GatewayConnection` and its `subprocess.Popen` handle so it can manage lifecycle, retries, and termination. The security objective is preventing recovery of the exchange object and private capabilities — not concealing that a gateway subprocess exists. `test_parent_holds_gateway_connection_not_exchange` asserts the parent holds a connection/process and that the fake exchange marker is absent from the parent's `__dict__` and `repr`. Pickling fails closed because the connection/process handle is not serializable. This residual is intentional and documented; it is not an exchange-object leak.

### Threat model and mitigations

Threats addressed: recovering the raw exchange through ordinary attribute access, `vars`, `dir`, `inspect`, bound-method `__self__`, or serialization; calling private, order, balance, account, futures, or derivatives methods; malformed/oversized/duplicate-key/NaN/Infinity/wrong-typed/non-object RPC input; malicious or corrupt responses with unknown ids, extra fields, boolean ids, or oversized payloads; child hangs/exits/protocol violations causing silent bad data; non-public exchange identity.

Mitigations: separate child process; strict method allowlist and per-method parameter schemas in the child; strict response parsing/schema validation in the parent; request/response byte caps and per-request timeouts with fail-closed behavior; transient-only retries with backoff; child termination/respawn on transport/protocol failure; `close()` terminates the child; regression tests for introspection, serialization, lifecycle, malformed messages, unauthorized methods, child termination, non-public hello, and process-handle residual.

### What is not claimed

- Not protection against OS-level compromise, arbitrary code execution, or a malicious child process. Process isolation limits accidental exposure of the exchange object; it is not a sandbox, seccomp profile, container, or hardware isolation boundary.
- Not protection if `gateway_command` is supplied with untrusted input. It is a trusted test/extension hook; production uses the default `python -m apex.data.gateway` command.
- Not protection against denial of service from a child that consumes resources; request timeouts and retries bound a single call, but a malicious local process can still consume resources.
- Not a claim of thread safety for concurrent requests/close on one client. The connection serializes requests with a lock; callers should not share one client across threads without external synchronization.
- Not a replacement for OS credential management. The child has no API keys by construction, but if the host or child environment is compromised, that is outside this boundary.

### Test evidence and verification

Final full default suite on the committed implementation (before the ledger commit): **212 passed, 2 skipped in 102.37s**, exit code 0. The two skipped tests are live Binance.US network integration tests (`APEX_ALLOW_NETWORK=1` not set). The default suite includes the new gateway, parent-client, data, and safety tests.

Targeted coverage: `tests/test_data.py` (gateway-backed normalization, invalid OHLC, duplicate timestamps, transient retry, permanent-error no-retry, pagination/conflict detection, invalid ranges/bad symbols, empty schema, private-method blocking, process-handle residual, close/respawn, default child hello, store behavior); `tests/test_gateway_child.py` (child hello/fetch/ticker, unauthorized `create_order`/`fetch_balance`, invalid params, extra request fields, missing id/method, boolean id, malformed JSON/duplicate keys/NaN/Infinity, oversized request termination, credential-like `build_exchange` options rejection); `tests/test_gateway_client.py` (malformed/duplicate/NaN/unknown-id/oversized responses, boolean response id, unserializable params, hung-child timeout/termination, child exit failure, idempotent close, non-public hello rejection, pickle fail-closed, malformed/timeout client fail-closed); `tests/test_safety.py` (asserts the leaky `PublicExchangeView`/`enforce_public_only` API is absent; credential/config safety tests remain).

Adversarial matrix covered: introspection/attribute recovery, serialization/pickle, lifecycle/close/respawn, child termination, hung child/timeout, malformed JSON, duplicate keys, NaN/Infinity, oversized request/response, boolean/string ids, unknown response ids, extra fields, unauthorized methods, non-public exchange identity, and fail-closed errors.

Additional checks: `python -m compileall ...` exit 0; `git diff --check` clean.

Verified: full default suite green on the committed implementation; adversarial gateway/client tests pass; complete diff reviewed; no whitespace errors; implementation commits created and pushed; remote SHA verified below.

Not done / remaining: live Binance.US integration test (`APEX_ALLOW_NETWORK=1`) was not run (skipped by default); real ccxt/public API behavior is not exercised end-to-end here. OS-level sandboxing/seccomp/container isolation is not implemented; process isolation only. Large-payload/load testing and formal concurrency/thread-safety hardening are not completed. Remote-error classification and gateway metrics/alerting are basic; production monitoring is a follow-up. No live trading, order execution, credentials, or private endpoints were added or enabled.

### Push verification

- `git push -u origin security/process-isolated-exchange` succeeded.
- The earlier ledger commit `18e6b995d8a36e15c77ecb434a1b330e58acc912` was verified at remote head `18e6b995d8a36e15c77ecb434a1b330e58acc912`.
- Implementation hardening commit `7f81d235a583b28adb82d747435512d79eb11e40` is the latest implementation commit.
- This ledger update (`8176531`) is a docs-only commit after the hardening commit; the earlier push-verification note (`25810d8`) predates the hardening commit. The branch was pushed and `git ls-remote` was used to verify the remote head.
- No pull request was opened or merged; no live trading, credentials, private endpoints, or order submission were enabled.

## Wave 0 hardening — 2026-12-04 (historical baseline and closure)

**Source:** `origin/wave-0-hardening` (`fdf1819` closure, `ed89ddb` documentation reconciliation, `7224447`/`ffe862d`/`e1a6383` suite-count/Makefile corrections). The branch does not contain `docs/DEVELOPMENT_LEDGER.md`; its record lives in `docs/BASELINE_AUDIT.md` and `docs/ENGINEERING_REPORT.md`, both historical documents dated 2026-12-04. PR #2: https://github.com/MettaSangha/APEX/pull/2 — state `open`, base `main`, head `wave-0-hardening`, head `e1a6383d3948f8b51343135866784213582a56b1`, not merged, not draft.

### Baseline audit (`docs/BASELINE_AUDIT.md`, 2026-12-04)

- **Audit UTC:** 2026-12-04T03:24:35Z; **Branch:** `main`; baseline commit: the commit that adds the document.
- `repo_file_count: 32`; inside git work tree; `Python 3.14.9`; `pytest 9.1.1`; dependencies `ccxt==4.5.52`, `numpy==2.4.4`, `pandas==3.0.2`, `scikit-learn==1.8.0`.
- First test run: `.........F.` — `tests/test_smoke.py::test_cli_help_exits_zero` failed with `ModuleNotFoundError: No module named 'SystemExit'` (test typo `__import__("SystemExit")` instead of the built-in `SystemExit`). After correcting to `pytest.raises(SystemExit)`, the suite was `11 passed`. The baseline prerequisite was satisfied before the first commit, with the initial failure and correction recorded rather than hidden.
- Safety baseline: `PublicExchangeView` allowlist (`fetch_ohlcv`, `fetch_ticker`, `fetch_trades`, `fetch_markets`, `fetch_order_book`, `fetch_timeserviceparams`, `load_markets`; order/balance/account/private raise `SafetyViolation`); `enforce_public_only` refuses non-`binanceus`/non-`spot`; config loading requires `binanceus`/spot, `public_only = true`, `environment = "paper"`, `paper.mode = "paper"`, `paper.live_enabled = false`; credential-like keys are rejected; conftest blocks sockets for non-integration tests; the Binance.US adapter was a scaffold not wired into research/backtest/paper execution.
- Environment facts: a pre-implementation Binance.US probe outside the repo with `ccxt.binanceus`, `options.defaultType='spot'`, public base `https://api.binance.us/api/v3` returned 5 hourly BTC/USD rows; `BTC/USD` is the supported symbol format; `BTC-USD` returns `BadSymbol`.
- Intentionally absent at baseline: no real strategy, model training, historical download, backtest execution, paper orders, ledger writes, or independent adversarial review; those were next increments and have since been implemented and reviewed.
- Verification status: workspace verification complete for the APEX target path; repository initialized on `main`; baseline audit complete; baseline tests 11 passed after the typo correction; safety baseline complete; production readiness not claimed (scaffold with enforced boundaries, not a trading system).

### Engineering report (`docs/ENGINEERING_REPORT.md`, historical 2026-12-04, baseline `b33bbb8`, 121 passed / 2 skipped)

- **Verification:** `python -m pytest -q -rs` → 121 passed, 2 skipped in 18.93s; `APEX_ALLOW_NETWORK=1 python -m pytest -q` → 123 passed in 22.76s; `compileall` OK; `apex doctor --config config.example.toml` → `ok: true`, `mode: paper`, `live_enabled: false`, `market_type: spot`; working tree clean at delivery; paper-only enforcement rejects live mode/credentials.
- **Completed components:** data ingestion/local store; backtesting; experiment registry; statistical validation; risk/stress; portfolio engine; paper execution; agent orchestration; API/dashboard (historical description; A9/A11 later showed it is not yet read-only in effect — loopback only); end-to-end integration; broken imports/regressions.
- **Known limitations/exclusions:** no live trading by design; network coverage opt-in and narrow; synthetic results are plumbing evidence, not market evidence; paper fills simplified; API/dashboard local with no production auth/TLS/multi-user tenancy/external hosting (later A9/A11: read endpoints can create registry state and `--host` is unrestricted with no auth/origin checks — do not expose beyond loopback); static lint informational (139 findings, 78 auto-fixable, not a functional gate).
- **Next recommended actions:** optionally clean the 139 lint findings with targeted fixes; run the opt-in network suite as a scheduled smoke test and record separately; add production operations controls (auth/TLS, backups, monitoring) outside this paper-only research platform.
- **Historical conclusion (2026-12-04):** all in-scope components were implemented, covered by automated tests, and passing at that baseline, including the opt-in public Binance.US network smoke tests. Live trading is disabled and not attempted. APEX is not profitability-validated and not live-trading-ready.
- The report banner states the historical report does not describe the current system; wave-0 hardening subsequently closed A10, A6, T5, T8, T4/T7/T9/T6 with independent adversarial review; current suite is 273 passed / 2 skipped at `fdf1819`; statistical descriptions predate the corrected PBO/DSR/multiple-testing implementation; A5/A7/A8/A9/A11 remain open; local paths were scrubbed for publication.

### Wave 0 closure and later corrections

- `fdf1819` — `fix(tournament): two-pass cycle statistics, tombstones, fold evidence (T4/T7/T6)`; wave-0 hardening closed at `fdf1819` with **273 passed, 2 skipped**.
- `7d2ecce` — `fix(stats): BLP DSR, Student-t multiple testing, honest PBO (T9/T7/T4 primitives)`.
- `076b8a2` — `fix(tournament): atomic completion, verified resume, preserved history (T8)`.
- `6eabc33` — `fix(tournament): within-fold parameter sensitivity, preserved evidence (T5)`.
- `f0847c9` — `fix(registry): evidence-backed promotion gate with separation of duties (A6)`.
- `2120a48` — `fix(config): strict fail-closed validation at load and construction (A10)`.
- `ed89ddb` — `Reconcile documentation with Wave 0 implementation`.
- `5b3d41b` — `Add MIT License`; `9631aa0` — `Add repository infrastructure and historical archive banner`; `ff98b94` — `Fix build declarations and exclude local config`.
- `7224447` — correct suite count to verified 273 passed / 2 skipped; `ffe862d` — fix remaining stale suite-count references; `e1a6383` — fix Makefile research target: synthetic minimum is 1000 bars.
- PR #2 files include `.github/workflows/ci.yml` added, `.gitignore` modified, `ARCHITECTURE.md`/`AUDIT_FINDINGS.md`/`CHANGELOG.md`/`CONTRIBUTING.md`/`DECISIONS.md`/`IMPLEMENTATION_PLAN.md`/`KNOWN_ISSUES.md`/`NEXT_ACTIONS.md`/`PROJECT_STATE.md`/`README.md`/`SECURITY.md`/`VERIFICATION_REPORT.md` modified/added, `config.example.toml` modified, `config.toml` removed, `docs/BASELINE_AUDIT.md`/`docs/ENGINEERING_REPORT.md` modified, `pyproject.toml` modified, `reports/README.md` added, `src/apex/cli.py`/`config.py`/`registry.py`/`safety.py`/`tournament/pipeline.py`/`tournament/stats.py`/`validation.py` modified, and `tests/test_config.py` modified. (The reconciliation does not modify any of these; it only preserves their history.)

### Wave 0 limitations and remaining risks

- The baseline audit/engineering report are historical (2026-12-04) and do not describe the current system; they are preserved for accuracy, not as current-state claims.
- A5/A7/A8/A9/A11 remain open per the report banner; the API/dashboard read endpoints can create registry state and `--host` is unrestricted with no auth/origin checks (do not expose beyond loopback).
- The historical statistical descriptions predate the corrected PBO/DSR/multiple-testing implementation.
- Live Binance.US integration was not run in the default gate; it is opt-in (`APEX_ALLOW_NETWORK=1`) and narrow.
- No live trading, credentials, private endpoints, or order submission were enabled; the platform is paper-only and not profitability-validated or live-trading-ready.

## Reconciliation notes and historical accuracy

- This ledger is a documentation-only reconciliation. It preserves the original Cycle 1 date/objective, commit `56a199baeb0ef37ab63c4e113affb3671cde0b0c`, the original 177 passed / 2 skipped result, the original audit findings/limitations, the PR #1 history and push-verification chronology, and all process-isolated implementation details, verification results, and security limitations.
- It also preserves the Wave 0 baseline/engineering-report history and the closure/correction record. The Wave 0 branch has no `docs/DEVELOPMENT_LEDGER.md`; the wave-0 facts are taken from its `docs/BASELINE_AUDIT.md` and `docs/ENGINEERING_REPORT.md` and its commit/PR #2 record.
- Historical claims are not rewritten to imply later work existed during Cycle 1. Cycle 1's PR #1 is open and unmerged; the process-isolated branch has no PR; Wave 0's PR #2 is open and unmerged. The local `main` commit `5339a73` (T4 PBO eligibility) is included only as the base of this documentation branch.
- The reconciliation does not modify source code, tests, configuration, workflow files, or any other repository. The only intended change is this ledger.
- Before/after diff: the source branches contain the separate ledgers (`fix/config-boolean-validation`: 32-line Cycle 1 ledger; `security/process-isolated-exchange`: 130-line process-isolation ledger; `wave-0-hardening`: no `docs/DEVELOPMENT_LEDGER.md`). This branch replaces `docs/DEVELOPMENT_LEDGER.md` with the reconciled record above, preserving each source's facts and chronology.