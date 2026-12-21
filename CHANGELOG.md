# Changelog

All notable changes to APEX are recorded here. Dates are commit dates;
historical verification results are preserved in `VERIFICATION_REPORT.md`
with dated labels.

## Unreleased — Wave 2 API containment + accounting integrity (local, unpublished)

APEX-007/008 on base `e1a6383`; Wave 1 (APEX-002/003) is not integrated in
this branch and GitHub Actions has not run on it.

- **A9/A11 (APEX-007)**: API GETs open the registry read-only (SQLite
  `mode=ro`/`immutable=1` selection; missing registry serves empty/404 and
  creates nothing; hot-WAL reads may create a `-shm` sidecar but never modify
  DB/WAL bytes). Non-loopback `--host` refused unless `--allow-remote`;
  strict-bool opt-ins; Host/Origin/Sec-Fetch-Site/Content-Type containment on
  POST; dashboard output escaped. Residual: no authentication — loopback and
  local processes are trusted; `--allow-remote` is for trusted networks and
  Host checks still apply.
- **A5/A7/A8 (APEX-008)**: exposure limits are caps-only water-filling
  (magnitude-safe; caps that cannot absorb the target leave a cash remainder;
  invalid inputs fail closed). Fills carry `UNIQUE(order_id)`; legacy
  duplicate-fill ledgers refuse to open before any schema/index migration
  writes and a refused open never modifies database/WAL bytes — in the
  common no-hot-sidecar case the pre-check is `immutable=1` and creates no
  sidecars, while in hot-WAL/journal state it reads the WAL (`mode=ro`)
  and SQLite may create a `-shm` sidecar beside the resolved file (and
  may fail where that directory is unwritable); operator repair required,
  duplicates never silently deleted. `action` order alias fixed;
  malformed orders fail closed without mutation; partial fills unsupported
  and rejected; `PaperLedger.reconcile()` detects cash/position/fill
  inconsistencies and non-finite state. Broker `allow_short` must be
  exactly a `bool` and broker cash/fee/slippage/price inputs follow the
  same numeric policy as order fields (bool/string rejected,
  Decimal/Fraction/NumPy numbers accepted); `check_exposure_limits`
  parses weights/caps under the same policy as `enforce_exposure_limits`;
  writes through a read-only registry raise `RegistryError`.

## Unreleased — Wave 0 hardening (local, pending publication)

Research-integrity hardening, each item independently adversarially
reviewed before acceptance. Suite: 273 passed, 2 skipped.

- **A10** (`f6383fd`, `2120a48`): strict fail-closed config validation at
  load and construction; non-boolean safety flags rejected; credential-like
  keys rejected. Threat model documented: not an in-process boundary.
- **A6** (`f0847c9`): evidence-linked promotion gate with separation of
  duties (approver, recorder, validator must be distinct attested
  identities; evidence re-verified at promotion).
- **T5** (`6eabc33`): within-fold parameter-sensitivity estimand at the
  unchanged 0.75 threshold; incomplete variants preserved as evidence.
- **T8** (`076b8a2`): atomic completion (evidence first, COMPLETED
  manifest as single commit point), verified resume, preserved failure
  history.
- **T4/T7/T9/T6** (`7d2ecce`, `fdf1819`): cycle-level PBO across the
  complete hypothesis family; tombstone candidates so every attempted
  hypothesis enters multiple-testing accounting; Bailey–López de Prado
  DSR from measured cross-trial variance; Student-t multiple testing;
  per-hypothesis and per-variant fold evidence tables. Inverted
  multiple-testing gate corrected.

A5/A7/A8/A9/A11 were still open at Wave 0 closure; see the Wave 2 entry
above and `KNOWN_ISSUES.md` for current status and residuals.

## 0.1.0

Initial paper-only research harness: public-data ingestion, purged
walk-forward research, experiment registry, local API/dashboard.
