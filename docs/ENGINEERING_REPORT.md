# APEX Engineering Report

- **Status:** implemented and test-green for the paper-only local research scope
- **Implementation baseline:** `b33bbb8` on `main` (Binance.US nested-ccxt URL fix; this report is committed after it)
- **Report artifact:** this file, committed with the final engineering report
- **Date:** 2026-12-04
- **Safety mode:** paper only; `paper.live_enabled = false`; no live order path or credentials

## Result

| Check | Result |
|---|---|
| Offline full suite | **121 passed, 2 skipped** (18.93 s) |
| Opt-in network suite (`APEX_ALLOW_NETWORK=1`) | **123 passed** (22.76 s) |
| Compilation (`compileall src tests scripts`) | OK |
| `apex doctor --config config.example.toml` | `ok: true`, `mode: paper`, `live_enabled: false`, `market_type: spot` |
| Working tree | clean at delivery |
| Paper-only enforcement | `safety.assert_paper_only` rejects live mode/credentials; API health returns `live_enabled: false` |

The two offline skips are the opt-in Binance.US network integration cases in
`tests/integration/test_data_network.py`. They are enabled and passing with
`APEX_ALLOW_NETWORK=1`; they are not part of the default offline gate because
they require external network access.

## Completed components

| Area | Implementation | Regression coverage |
|---|---|---|
| Data ingestion and local store | Public Binance.US spot ingestion, verification, range checks, SQLite store | `tests/test_data.py`, `tests/test_config.py` |
| Backtesting | Event-driven next-open execution, costs/fees/slippage/impact, risk caps, benchmark, ledgers | `tests/test_backtest_regressions.py`, `tests/test_data.py` |
| Experiment registry | Append-only SQLite runs, canonical config hashes, dataset provenance, explicit approvals | `tests/test_registry.py`, `tests/test_cli_registry.py` |
| Statistical validation | Purged chronological splits, purged walk-forward, multiple-testing corrections, deflated Sharpe, PBO, bootstrap intervals | `tests/test_validation.py` |
| Risk and stress | Drawdown/recovery, historical VaR/ES, exposure limits, correlation and regime stress | `tests/test_risk_engine.py` |
| Portfolio engine | Equal weight, risk parity, target rebalancing, turnover limits, constraints, accounting | `tests/test_portfolio_constraints.py`, `tests/test_backtest_regressions.py` |
| Paper execution | Simulated order lifecycle, limit/market fills, fees/slippage, positions, reconciliation | `tests/test_paper_accounting.py`, `tests/test_end_to_end.py` |
| Agent orchestration | Paper-only synthetic research agent that records reproducible runs | `tests/test_agent.py`, `tests/test_end_to_end.py` |
| API and dashboard | Local read-only REST surface and embedded dashboard | `tests/test_api.py`, `tests/test_cli_run.py` |
| End-to-end integration | Synthetic panel -> backtest -> portfolio -> paper -> registry | `tests/test_end_to_end.py` |
| Broken imports / regressions | Clean imports and CLI/data/registry regressions | `tests/test_smoke.py`, `tests/test_data.py`, `tests/test_cli_run.py`, `compileall` |

## Key commits

| Commit | Change |
|---|---|
| `b33bbb8` | Fix Binance.US public URL detection for nested ccxt `urls.api.public`; add regression tests for valid nested config and a foreign `api.binance.com` URL |
| `e8d2e14` | Add final engineering report and verification evidence |
| `fc03996` | Fix stale README quick-start commands (`backtest synthetic` / `research synthetic` -> supported forms) and add parser regression |
| `26bc2c3` | Fix in-memory data-store schema reuse and research CLI |
| `03e3f3c` | Fix `apex api` CLI dispatch and add regression coverage |
| `2b0f28b` | Clean lint fallout and cover `backtest --out` |
| `f84bf30` | Add paper-only research agent command |
| `4b9ae79` | Fix risk-report exposure resizing and export `limit_check` |
| `c29314f` | Load ccxt lazily and centralise timeframe helpers |
| `6833964` | Fix registry listing and add synthetic CLI dataset |
| `daaabe8` | Add synthetic end-to-end backtest/portfolio/paper/registry test |
| `079d7a3` | Add paper-only CLI run path and API regression tests |
| `77b7eaf` | Portfolio: enforce caps without renormalising past them |
| `a492711` | Add risk and stress testing suite with equity/return fixes |

## Verification evidence

```text
$ cd C:/Users/metta/Desktop/APEX
$ /c/Python314/python.exe -m pytest -q -rs
121 passed, 2 skipped in 18.93s

$ APEX_ALLOW_NETWORK=1 /c/Python314/python.exe -m pytest -q
123 passed in 22.76s

$ /c/Python314/python.exe -m compileall -q src tests scripts
COMPILE_OK

$ /c/Python314/python.exe -m apex.cli doctor --config config.example.toml
{
  "config": "C:\\Users\\metta\\Desktop\\APEX\\config.example.toml",
  "exchange": "binanceus",
  "live_enabled": false,
  "market_type": "spot",
  "mode": "paper",
  "ok": true,
  "public_only": true,
  "version": "0.1.0"
}

$ /c/Python314/python.exe -m ruff check . --output-format=concise
... 139 errors (style/import/static findings; informational, not a functional gate)
```

Test modules covering the suite include `test_smoke.py`, `test_config.py`,
`test_data.py`, `test_registry.py`, `test_validation.py`, `test_risk_engine.py`,
`test_portfolio_constraints.py`, `test_paper_accounting.py`, `test_cli_run.py`,
`test_cli_registry.py`, `test_backtest_regressions.py`, `test_api.py`,
`test_agent.py`, `test_safety.py`, and `tests/integration/test_data_network.py`
(opt-in network).

## Known limitations and exclusions

- **No live trading, by design.** The platform has no credential fields and no
  live order path; paper mode is enforced at configuration and execution layers.
- **Network coverage is opt-in and narrow.** The two opt-in tests pass against
  public Binance.US, but they cover one symbol/timeframe smoke and one range
  query, not exhaustive market coverage. They are not part of the default
  offline gate.
- **Synthetic results are plumbing evidence, not market evidence.** They prove
  the pipeline, not trading skill.
- **Paper fills are simplified.** Queue position, exchange downtime, partial
  liquidity, and real market impact are not modelled.
- **API/dashboard are local and read-only.** No production authentication,
  TLS, multi-user tenancy, or external hosting is included.
- **Static lint is informational.** A fresh `ruff check .` reports 139 style,
  import, and static findings (78 auto-fixable). These do not indicate runtime
  or import failures; the functional gate is the full suite. They were not
  cleaned up in this pass to avoid a broad, non-reversible diff.

## Next recommended actions

1. Optionally clean the 139 lint findings with targeted fixes, preserving all
   tests; no functional change is implied.
2. If Binance.US reachability is required in a deployment, run the opt-in
   network suite as a scheduled smoke test and record its result separately.
3. For any production deployment, add explicit operations controls (auth/TLS,
   backups, monitoring) outside this paper-only research platform.

**Conclusion:** all in-scope components are implemented, covered by automated
tests, and passing, including the opt-in public Binance.US network smoke tests.
Live trading is disabled and not attempted.