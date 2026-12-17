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
| Remaining limitations | `PublicExchangeView` can still reach the raw exchange through `_exchange` (finding 2); `LocalDataStore.upsert` still silently overwrites/rekeys bars (finding 3). PR/merge not opened; no live trading or credential use. |
| Push verification | Fix commit `56a199b…` equals `origin/fix/config-boolean-validation`; this ledger commit is a separate documentation commit. |

### Audit findings ranked by impact × success probability × leverage

1. **Fail-closed configuration boolean coercion (implemented).** `bool()` accepted strings/integers: `public_only = "false"` became `True`, and `live_enabled = 0` became `False`. Added strict `_boolean` parsing for `exchange.public_only`, `exchange.enable_rate_limit`, and `paper.live_enabled`.
2. **PublicExchangeView boundary bypass (recommended, not implemented).** The view stores the raw exchange as `_exchange`, so a holder can bypass the method allowlist. The existing test uses `client._exchange._exchange.calls` to inspect the fake. A closure-based or otherwise non-attribute-retainable view would be needed; this is a medium-complexity safety redesign.
3. **Data-store overwrite/rekey semantics (recommended, not implemented).** `LocalDataStore.upsert` uses `ON CONFLICT ... DO UPDATE` and overwrites OHLCV/`fetched_at`; `_prepare_frame` also discards frame `symbol`/`timeframe` columns and re-keys under the arguments. The behavior is documented as idempotent, so the recommendation is an explicit provenance/conflict policy rather than assuming a defect.

### Next objective

Address finding 2 with a narrow test and a design review before implementation; then decide whether finding 3 warrants an append-only/provenance store change.