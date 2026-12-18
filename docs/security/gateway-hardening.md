# Gateway Hardening — C1–C8 Remediation (2026-12-17)

**Scope:** `C:\Users\metta\Desktop\APEX-cleanroom`, branch
`security/process-isolated-exchange`. Clean-room only. No live network, orders,
credentials, private endpoints, or capital deployment. No PR opened/merged.

**Supported model:** the gateway child is trusted code launched by the parent
with a fixed command and an explicit environment allowlist. Process isolation is
not an OS sandbox. This is research infrastructure for public Binance.US spot
data, not production or live trading.

## Findings-to-fixes matrix

| ID | Finding | Fix | Regression evidence | Status |
|----|---------|-----|---------------------|--------|
|| C1 | Child inherited the full environment, including an untrusted PYTHONPATH and cwd/script-directory shadowing | Explicit allowlist (`SYSTEMROOT`/`SystemRoot`, `TEMP`/`TMP`, `PROFILE`/`APPDATA`/`LOCALAPPDATA`, `SSL_CERT_*`, rebuilt `PATH`); PYTHONPATH is rebuilt from trusted roots (the apex import root or an explicit `trusted_pythonpath`), inherited entries are never copied, and empty/relative/duplicate entries are dropped; optional external-command trust list; the default gateway command runs with `-P` so its cwd/script directory is off sys.path for `-m` commands | `test_child_environment_is_allowlisted`, `test_child_does_not_inherit_untrusted_pythonpath`, `test_child_environment_trusted_pythonpath`, `test_default_gateway_command_uses_dash_p`, `test_dash_p_prevents_hostile_cwd_shadowing` | Resolved for PYTHONPATH inheritance and the default `-m` command (minimization, not sandboxing); a custom `gateway_command` without `-P`, editable/zip installs, SSL_CERT_FILE trust-store, and parent-env trust remain residuals (see below) |
| C2 | Child/grandchild orphans after abrupt parent death/slow child | Windows Job Object + `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` + `AssignProcessToJobObject`/`TerminateJobObject`; POSIX `start_new_session` + `killpg` SIGTERM/SIGKILL; direct-child fallback | `test_gateway_connection_terminates_child_process_tree`, `test_abrupt_parent_death_terminates_gateway_child` | Resolved; not an OS sandbox |
| C3/C7 | No client lifecycle state machine/synchronization; concurrent calls/close/respawn could leak/duplicate | Client lifecycle `new→ready→broken→closed`, `_lifecycle_lock`, single-flight `_ensure_connection`, finalizer, close fails closed without respawn; connection serializes requests | `test_concurrent_calls_use_one_child_and_close_has_no_orphan`, `test_close_during_inflight_call_does_not_leak_or_respawn`, `test_respawn_after_child_exit_uses_new_child_and_closes_old` | Resolved |
| C4 | Pagination stopped on short pages; gaps/misalignment/booleans/strings/duplicates/malformed timestamps accepted; weak trade/order-book schemas | Strict numeric/timestamp/row validation, `_strict_*`, `on_gap` report/raise/allow, gap/continuity/duplicate/completeness detection, grid alignment (weekly Monday anchor), strengthened trades/order-book schemas, typed errors | `tests/test_data_integrity.py` (12 tests) plus `tests/test_data.py` | Resolved |
| C5 | Trusted-child model / nonce-generation protection not documented | Documented trusted-child model; assessed nonce/generation: per-connection JSON-RPC ids only, no anti-replay token; a malicious child could forge/replay a valid id. Outside the trusted-child model; no OS sandbox/authenticated channel/attestation implemented | This document + ledger | Documented/assessed; residual outside model |
| C6 | Repeated child crashes/resource exhaustion unbounded | Process-wide (module-level, keyed by command) circuit breaker with bounded exponential backoff/cooldown, `is_open`/recovery probes, crash counts retained across respawns, spawn-rate limiter | `test_repeated_child_crashes_open_circuit_and_stop_respawning`, `test_spawn_rate_limit_bounds_respawn_storm` | Resolved (process-local scope) |
| C8 | Request/response size limits not aligned/documented | Parent/child defaults aligned at 64 KiB request / 64 MiB response; pre-write rejection; oversized-request regression; custom parent limits documented with the child-limit caveat | `test_connection_rejects_oversized_request_before_write` | Resolved/aligned; custom-limit caveat documented |

## Trusted-child model and nonce/generation

The gateway child is trusted code. The parent launches a fixed command (or an
explicit trusted test/extension command) with an allowlisted environment. The
parent validates schemas, limits, ids, and response shapes, but it cannot
authenticate the child or distinguish a malicious child from a correct one.
Process isolation limits accidental exposure of the exchange object; it does not
protect against a malicious child.

JSON-RPC request ids are generated per connection and echoed by the child.
There is no cross-request nonce, generation counter, or anti-replay token. A
malicious child could replay or forge a response for an outstanding id; the
parent rejects unknown ids but cannot detect a forged response carrying a valid
outstanding id. This is a residual risk outside the trusted-child model. If the
child must be treated as untrusted, the deployment needs an OS-level sandbox,
an authenticated/attested channel, or external attestation — none of which is
implemented here.

## Size limits

Gateway child: request 64 KiB, response 64 MiB. Parent `GatewayConnection` and
`PublicMarketDataClient` defaults: request 64 KiB, response 64 MiB. The parent
rejects an oversized request before writing and enforces the response cap while
reading. Custom parent limits are enforced parent-side; the child's limits are
its defaults, so custom limits above/below the child defaults require a matching
child build/flags or the parent fails closed on the child's limit. This caveat
is documented; the aligned defaults and pre-write rejection are tested.

## Residual risks / not claimed

- Process isolation is **not** an OS sandbox, seccomp, container, or hardware
  boundary; a malicious child or compromised host is outside the model.
- Breaker/spawn registries are process-local (module-level, keyed by command),
  not distributed across processes/machines. A multi-process deployment needs a
  shared breaker/spawn store (not implemented).
- Custom size limits above/below the child defaults need a matching child build;
  the parent fails closed rather than silently exceeding a limit.
- The live Binance.US network integration test is skipped by default; the fake
  child exercises the protocol, not real ccxt/API behavior.
- Large-payload/load testing and formal thread-safety/concurrency proofs are not
  complete; concurrent calls are tested (8 threads, one child), and close during
  an in-flight call fails closed, but this is not a formal proof.
- PID-file liveness checks can be ambiguous after exit on Windows (PID reuse);
  the lifecycle tests use the authoritative `Popen` handle for the direct child
  and a corrected exit-code check for the grandchild.
- No credentials, private endpoints, order execution, or capital deployment were
  introduced or enabled.

## Verification evidence

- Full suite twice after the final edits: exit 0 both times, 238 collected
  (2 skipped live-network integration tests, 236 passed).
- `tests/test_lifecycle.py`: 9 passed (concurrent, close-during-inflight,
  respawn, abrupt parent death, process tree, env allowlist, oversized request,
  repeated-crash circuit, spawn-rate limit).
- `tests/test_data.py` + `tests/test_data_integrity.py`: 39 passed (12 new C4
  integrity tests).
- `python -m py_compile` on modified source/test files: exit 0.
- No orphaned test/helper processes after the suite; clean Git status after
  committing; code/test commits `e8c598e` and `9e6efb2` (ledger/docs commit
  follows).