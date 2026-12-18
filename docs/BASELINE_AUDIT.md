# APEX v2 — Baseline Audit and Workspace Verification

> **Historical document (2026-12-04).** This records the pre-implementation
> scaffold audit. It does not describe the current system: research,
> backtest, tournament, and paper-execution paths have since been
> implemented, and Wave 0 hardening closed at `fdf1819` (273 passed, 2
> skipped). See `README.md`, `ARCHITECTURE.md`, and `AUDIT_FINDINGS.md`
> for current state. Local paths and cross-workspace details from the
> original audit have been scrubbed for publication; the audit facts are
> otherwise preserved.

**Audit UTC:** 2026-12-04T03:24:35Z
**Branch:** `main`
**Baseline commit:** the commit that adds this document (verify with `git log -1 --oneline`)

## 1. Scope and ordering

Workspace verification and baseline audit were ordered **before implementation**. This baseline covers the repository scaffold, configuration validation, the public-only safety boundary, and smoke tests. At that time it did **not** yet contain real research, backtest, or paper-trading execution paths. Those were built subsequently, behind the same safety contract.

Explicit constraints:

- Do not modify unrelated local workspaces or legacy code outside this repository.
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

## 5. Environment facts (read-only; no writes made)

Cross-workspace and local-machine details from the original audit are
omitted from the public record. The relevant retained fact: a
pre-implementation Binance.US probe (run outside the repo) with
`ccxt.binanceus`, `options.defaultType='spot'`, and public base
`https://api.binance.us/api/v3` returned 5 hourly BTC/USD rows. `BTC/USD`
is the supported symbol format; `BTC-USD` returns `BadSymbol`. This is a
FACT from the probe, not a claim about future data availability.

## 6. What is intentionally absent

At baseline time: no real strategy, no model training, no historical download, no backtest execution, no paper orders, no ledger writes, and no independent adversarial review had been completed. Those were the next increments and have since been implemented and reviewed; see current docs.

## 7. Verification status

- Workspace verification: complete for the APEX target path; repository initialized on `main`.
- Baseline audit: complete (Section 2).
- Baseline tests: 11 passed after correcting the baseline test typo.
- Safety baseline: complete at the configuration and object-wrapper level.
- Production readiness: not claimed. This is a scaffold with enforced boundaries, not a trading system.
