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