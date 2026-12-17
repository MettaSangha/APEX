# APEX Development Ledger — Process-Isolated Exchange Gateway

**Date:** 2026-12-17  
**Branch:** `security/process-isolated-exchange`  
**Baseline:** `8f991459ae9c540959f124b9efac80f3e64a8441`  
**Scope:** Clean-room repository only. The original `C:\Users\metta\Desktop\APEX` was not modified. No live trading, credentials, private endpoints, order submission, PR merge, or history rewrite.

## Status

Implemented and verified on a feature branch. The production data path now uses a child-process gateway that owns the CCXT exchange and exposes a strict JSON-RPC allowlist. The in-process `PublicExchangeView` / `enforce_public_only` helpers were removed because they retained the raw exchange and allowed recovery through attribute access or introspection.

Implementation commits:

- `3e247d0f3ae66ba4fa494f1e6be8c54174750b1b` — `feat(data): add process-isolated exchange gateway and client`
- `bdc4ee0cd3d9c77fd891332bef13fb54a946dd00` — `fix(safety): remove leaky in-process public exchange view`
- `7f81d235a583b28adb82d747435512d79eb11e40` — `fix(gateway): reject credential-like exchange options`

This ledger is a separate documentation commit on the same branch.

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
- **Not** a claim of thread safety for concurrent requests/close on one client. The connection serializes requests with a lock; callers should not share one client across threads without external synchronization.
- **Not** a replacement for OS credential management. The child has no API keys by construction, but if the host or child environment is compromised, that is outside this boundary.

## Test evidence

Final full default suite on the committed implementation (before this ledger commit):

```text
212 passed, 2 skipped in 102.37s
exit code: 0
```

The two skipped tests are live Binance.US network integration tests (`APEX_ALLOW_NETWORK=1` not set). The default suite includes the new gateway, parent-client, data, and safety tests.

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
- No live trading, order execution, credentials, or private endpoints were added or enabled.

## Push verification

- `git push -u origin security/process-isolated-exchange` succeeded.
- The earlier ledger commit `18e6b995d8a36e15c77ecb434a1b330e58acc912` was verified at remote head `18e6b995d8a36e15c77ecb434a1b330e58acc912`.
- Implementation hardening commit `7f81d235a583b28adb82d747435512d79eb11e40` is the latest implementation commit.
- This ledger update is a docs-only commit after the hardening commit; the earlier push-verification note (`25810d8`) predates the hardening commit. The branch was pushed and `git ls-remote` was used to verify the remote head.
- No pull request was opened or merged; no live trading, credentials, private endpoints, or order submission were enabled.