# APEX v2 — Baseline Audit and Workspace Verification

**Audit UTC:** 2026-12-04T03:24:35Z  
**Repository:** `C:\Users\metta\Desktop\APEX`  
**Branch:** `main`  
**Baseline commit:** the commit that adds this document (verify with `git log -1 --oneline`)

> **Historical baseline snapshot — not current.** This audit covers the
> original repository scaffold at 2026-12-04 and a different repository state;
> it is not the cleanroom PR #5. Current cleanroom evidence is in
> `docs/CURRENT_PR5.md`, `docs/DEVELOPMENT_LEDGER.md`, and the PR #5 body.

## 1. Scope and ordering

The user ordered: workspace verification and baseline audit **before implementation**. This baseline covers the repository scaffold, configuration validation, the public-only safety boundary, and smoke tests. It does **not** yet contain real research, backtest, or paper-trading execution paths. Those are next, behind the same safety contract.

Explicit constraints:

- Do not modify `C:\Users\metta\Desktop\PIOS` or the legacy `trading_engine`.
- Binance.US spot only.
- Public data only; no credentials.
- No live execution; paper trading only.
- The implementation must not treat the default CCXT URL map as trusted.

## 2. Baseline audit output

Command: `bash scripts/baseline_audit.sh`

```text
=== APEX BASELINE AUDIT ===
utc: 2026-12-04T03:24:35Z
repo_file_count: 32
inside_git_work_tree: true
python: Python 3.14.9
pytest: pytest 9.1.1
=== requirements.txt ===
ccxt==4.5.52
numpy==2.4.4
pandas==3.0.2
scikit-learn==1.8.0
=== git status (pre-first-commit) ===
?? .gitattributes
?? .gitignore
?? Makefile
?? config.example.toml
?? config.toml
?? pyproject.toml
?? requirements.txt
?? scripts/
?? src/
?? tests/
```

Installed dependency versions verified from the same environment:

```text
ccxt 4.5.52
numpy 2.4.4
pandas 3.0.2
scikit-learn 1.8.0
pytest 9.1.1
```

## 3. Initial test run and correction

The first test run after the scaffold was written:

```text
.........F.                                                              [100%]
=================================== FAILURES ===================================
__________________________ test_cli_help_exits_zero ___________________________
...
E   ModuleNotFoundError: No module named 'SystemExit'
...
FAILED tests/test_smoke.py::test_cli_help_exits_zero - ModuleNotFoundError: No module named 'SystemExit'
```

Root cause: a test typo used `__import__("SystemExit")` instead of the built-in `SystemExit`. This was a test-harness defect in the baseline scaffold, not an implementation failure. The test was corrected to `pytest.raises(SystemExit)`, and the suite was rerun:

```text
...........
11 passed
```

The baseline audit prerequisite was therefore satisfied before the first commit, with the initial failure and correction recorded here rather than hidden.

## 4. Safety checks included in the baseline

- `apex.safety.PublicExchangeView` exposes only an allowlist of public CCXT methods. `fetch_ohlcv`, `fetch_ticker`, `fetch_trades`, `fetch_markets`, `fetch_order_book`, `fetch_timeserviceparams`, and `load_markets` are allowed; order, balance, account, and private methods raise `SafetyViolation`.
- `enforce_public_only` refuses any exchange id other than `binanceus` and any `defaultType` other than `spot`.
- Config loading requires `binanceus`/spot, `public_only = true`, `environment = "paper"`, `paper.mode = "paper"`, and `paper.live_enabled = false`.
- Credential-like keys (`api_key`, `apikey`, `secret`, `password`, `private_key`, `token`) are rejected anywhere in the parsed config.
- The pytest conftest blocks socket connections for non-integration tests, so the baseline cannot silently require a network.
- The Binance.US data adapter is a scaffold: it constructs a `ccxt.binanceus` spot exchange and exposes only the allowed public methods, but it is not yet wired into research, backtest, or paper execution.

> Change after this baseline: the in-process `PublicExchangeView`/`enforce_public_only` helpers were removed because they retained the raw exchange and allowed recovery through attributes/introspection. The production data path now uses a process-isolated gateway child that owns the exchange and exposes a strict JSON-RPC allowlist. See `docs/DEVELOPMENT_LEDGER.md`.

## 5. Cross-workspace facts (read-only; no writes made)

- `C:\Users\metta\Desktop\PIOS`: git repo, branch `main`, 287 tracked files (252 `.py`), 2 commits; HEAD ≈ 2026-11-29. Three pre-existing local CRLF-only edits remain in `99_SYSTEM/integrity_reports/integrity_2026-12-02.md`; they were not touched and must not be committed here.
- Legacy `trading_engine`: `legacy/trading_engine/core/trading_engine.py` is a ~60-line stub whose `run()` says “not implemented”; the repo has 2 commits and no real trading logic. Untouched.
- Disk: `C:` 255 GB total, 236 GB used, 19 GB free (93% used). Raw data and ledgers must stay outside git and growth must be monitored.

Pre-implementation Binance.US probe (run outside the repo): `ccxt.binanceus` with `options.defaultType='spot'` and public base `https://api.binance.us/api/v3` returned 5 hourly BTC/USD rows. `BTC/USD` is the supported symbol format; `BTC-USD` returns `BadSymbol`. This is a FACT from the probe, not a claim about future data availability.

## 6. What is intentionally absent

No real strategy, no model training, no historical download, no backtest execution, no paper orders, no ledger writes, and no independent adversarial review have been completed yet. Those are the next increments. The first implementation increment is the data layer with an allowlist and a real network smoke test marked `integration`.

## 7. Verification status

- Workspace verification: complete for the APEX target path; repository initialized on `main`.
- Baseline audit: complete (Section 2).
- Baseline tests: 11 passed after correcting the baseline test typo.
- Safety baseline: complete at the configuration and object-wrapper level.
- Production readiness: not claimed. This is a scaffold with enforced boundaries, not a trading system.
