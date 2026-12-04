# APEX Engineering Report

- **Status:** implemented and test-green for the paper-only local research scope
- **Implementation baseline:** `fc03996` on `main` (the quick-start/parser regression commit)
- **Report artifact:** this file, committed with the final engineering report
- **Date:** 2026-12-04
- **Safety mode:** paper only; `paper.live_enabled = false`; no live order path or credentials

## Result

| Check | Result |
|---|---|
| Full test suite | **119 passed, 2 skipped** (18.12 s) |
| Compilation (`compileall src tests scripts`) | OK |
| `apex doctor --config config.example.toml` | `ok: true`, `mode: paper`, `live_enabled: false`, `market_type: spot` |
| Working tree | clean at report time |
| Paper-only enforcement | `safety.assert_paper_only` rejects live mode/credentials; API health returns `live_enabled: false` |

Skipped tests are the two live Binance.US network integration cases in
`tests/integration/test_data_network.py`; they require `APEX_ALLOW_NETWORK=1` and
were intentionally not exercised offline. They are not part of the functional
suite and no result was fabricated in their place.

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
$ /c/Python314/python.exe -m pytest -o addopts='' -q
ss...................................................................... [ 59%]
.................................................                        [100%]
119 passed, 2 skipped in 18.12s

$ /c/Python314/python.exe -m compileall -q src tests scripts
compileall: OK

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

$ git status --short
(empty)
```

Test modules covering the suite include `test_smoke.py`, `test_config.py`,
`test_data.py`, `test_registry.py`, `test_validation.py`, `test_risk_engine.py`,
`test_portfolio_constraints.py`, `test_paper_accounting.py`, `test_cli_run.py`,
`test_cli_registry.py`, `test_backtest_regressions.py`, `test_api.py`,
`test_agent.py`, and `tests/integration/test_data_network.py` (skipped).

## Known limitations and exclusions

- **No live trading, by design.** The platform has no credential fields and no
  live order path; paper mode is enforced at configuration and execution layers.
- **Network data not exercised in this run.** The two public Binance.US
  integration tests are opt-in (`APEX_ALLOW_NETWORK=1`). The offline suite does
  not validate a live fetch.
- **Synthetic results are plumbing evidence, not market evidence.** They prove
  the pipeline, not trading skill.
- **Paper fills are simplified.** Queue position, exchange downtime, partial
  liquidity, and real market impact are not modelled.
- **API/dashboard are local and read-only.** No production authentication,
  TLS, multi-user tenancy, or external hosting is included.
- **Static lint is informational only.** `ruff check .` reports 135 style/import
  warnings (21 `F401` unused imports, 4 `F811` redefinitions, 3 `F841` unused
  variables, plus line-length/style findings). They do not indicate runtime or
  import failures; the functional gate is the 119-test suite. This cleanup is
  optional and was not changed to manufacture a pass.

## Next recommended actions

1. If Binance.US reachability is required, run the opt-in network integration
   suite with `APEX_ALLOW_NETWORK=1` and record the result separately; do not
   enable it as a default gate.
2. Optionally clean the 135 lint warnings, preserving all tests; no functional
   change is implied.
3. For any production deployment, add explicit operations controls (auth/TLS,
   backups, monitoring) outside this paper-only research platform.

**Conclusion:** all in-scope components are implemented, covered by automated
tests, and passing. The two skips are deliberate network opt-ins. No live
trading is enabled or attempted.