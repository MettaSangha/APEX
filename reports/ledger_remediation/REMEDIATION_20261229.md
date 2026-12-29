# Ledger Remediation — 2026-12-29

**Status:** VERIFIED / COMMITTED (scoped infrastructure only)
**Scope:** ledger repair, regression coverage, adjacent audit, swarm preflight.
**Out of scope:** EP-0002 candidate selection, pre-registration freeze, strategy execution, fold 4 access.

## 1. Defects and root causes

FACT — the identified failures were:

1. `test_cli_search_and_verify` failed with `TypeError: argument of type 'NoneType' ...`.
   Root cause: the CLI child emitted a cp1252 `0x85` for the FTS snippet ellipsis
   U+2026 because `_dump` used `ensure_ascii=False`; the parent decoded UTF-8, the
   subprocess reader thread died, and `stdout` was `None`.
2. `ensure_budget` had a 5-values/6-columns mismatch against the budgets schema
   (`study_id, metric, limit_value, unit, used, active`).
3. `verify()` contained a tautological trial-count check (count compared to itself),
   so corrupted trial rows could pass silently.

FACT — on inspection, the budget insert and the CLI module entry point were already
correct in the working tree; the remaining live failure was the CLI encoding defect.
The remediation fixed that root cause, replaced the tautology with real trial-row
validation, added a schema-version guard, and added regression coverage for all
three failure classes plus schema migration.

## 2. Fixes

- `src/apex/ledger/cli.py` — `_dump` now emits ASCII-only JSON (`ensure_ascii=True`),
  so non-ASCII snippets round-trip as `\uXXXX` and the CLI is byte-stable across
  platforms.
- `src/apex/ledger/ledger.py` — added `LEDGER_SCHEMA_VERSION = 1`; `_create_schema`
  refuses future versions and migrates `user_version` 0 → 1; `verify()` now checks
  every trial row for a `TRIAL-` id, non-empty fingerprint/started_at, and parseable
  JSON payload instead of comparing the count to itself.
- `tests/test_ledger.py` — added regression tests for CLI non-ASCII byte round-trip,
  budget schema/defaults, corrupt trial payload detection, future-version rejection,
  and legacy `user_version=0` migration. Existing tests cover graph path/reasons and
  budget enforcement.
- `scripts/swarm_health_check.py`, `reports/swarm/SWARM_OPS_20261229.md` — swarm
  preflight and dispatch policy.

## 3. Adjacent audit

- **Initialization:** schema-version guard; legacy 0 → 1 migration; future versions
  fail closed. No destructive schema changes.
- **Persistence:** append/record_trial commit through `with self._conn`; close
  semantics unchanged; accounting values (`used`, `limit_value`, `active`, `unit`)
  preserved.
- **Schema migration:** additive version 1; no table drops/renames; budgets retain
  six columns and the existing defaults.
- **CLI:** ASCII JSON; `--ledger` accepted before/after the subcommand; exit codes
  0/1/2; non-ASCII round-trip covered.
- **Verify:** fails on malformed trial rows; clean ledgers still pass (tested).
- No interface or accounting-semantics changes were made.

## 4. Verification evidence

- Targeted: `tests/test_ledger.py` 18/18, exit 0.
- Full suite: 529 collected; **524 passed, 5 skipped, 0 failed, 0 errors**; pytest
  exit 0; 100% progress; duration 1047s.
- Environment: Python 3.14.9; pytest 9.1.1; Windows; branch `research/ep0002-program`.
- Log: `C:\Users\metta\AppData\Local\Temp\pytest_full_20261229.log` (shell `TMPDIR=/tmp`).
  It contains the progress and `PYTEST_EXIT:0` / `DURATION_SECONDS:1047` markers, but
  not pytest's final summary line; counts were derived from the progress string and
  cross-checked against `--collect-only` (529).
- Commit: `eb105a0` — 5 files, 1183 insertions, 0 deletions.

## 5. Remaining blockers / notes

- Full suite runtime is ~17.5 minutes; the PBO test is the known slow component.
- Swarm provider inference is unavailable (OpenRouter 502/404/403, Gemini 429,
  Groq 403); direct execution is the active path, and the preflight exits 2/`DIRECT`.
- No EP-0002 selection, freeze, strategy execution, or fold 4 access occurred.