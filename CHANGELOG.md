# Changelog

All notable changes to APEX are recorded here. Dates are commit dates;
historical verification results are preserved in `VERIFICATION_REPORT.md`
with dated labels.

## Unreleased — APEX-003 information isolation (local, pending publication)

- **APEX-003**: `PanelView` carries copied history-only bars with no
  full-panel reference; paper decisions on bar *t* fill at bar *t+1*'s
  open (final-bar orders expire unfilled); `PaperContext` is an immutable
  snapshot with no broker access; the broker's public API has no
  reference-price parameter; dict orders fail closed on unknown fields.
  Historical paper results (same-bar fills) are not comparable.
  Suite: 281 passed, 2 skipped (local Python 3.11 and 3.12;
  GitHub Actions pending). Independent adversarial review: ACCEPT.

## Unreleased — Wave 1 APEX-002 lifecycle binding (local, pending publication)

- **APEX-002**: tournament lifecycle is capped below `PAPER_TRADING`.
  Synthetic or unknown-source evidence is categorically ineligible for
  paper trading and review approval under any configuration;
  `allow_paper_trading` no longer grants lifecycle status. Paper status
  requires independent validation recorded as a VALIDATED registry run
  with linked non-synthetic evidence, then registry promotion with
  separation of duties. Promotion thresholds have immutable policy
  floors (the existing defaults): callers may tighten, never weaken.
  Tournament config validation fails closed on unknown keys, non-boolean
  flags, and malformed values. Registry rejects promotion-eligible
  status and validation evidence on synthetic, conflicting, malformed,
  or unknown provenance (explicit synthetic markers in any form
  within the documented normalization contract, including nested
  and homoglyph declarations, fail closed; ambiguous/conflicting/
  duplicate source declarations fail closed identically at every
  gate); historical rows are
  preserved and fail closed at promotion and best-run selection.
  Marker matching folds keys and values (Unicode NFKC, accents,
  zero-width characters, camelCase, case/separators, confusable
  homoglyph subset; non-ASCII structured keys/values outside
  path-like/free-text fields and keys outside the recognized
  provenance schema allowlist fail closed), scans every
  provenance string value under any key except free-text
  `notes`/`description`, and treats a synthetic-bearing key with any
  non-false value (empty containers included) as synthetic; substring
  matches outside free text fail closed. Resume refuses manifests
  claiming `PAPER_TRADING` in any normalized or nested form,
  including `paper_trading_eligible` claims. All gates consume one
  canonical provenance decision under a documented normalization
  contract; the free-text allowlist is only `notes`/`description`.
  Provenance/dataset containers must be mappings or lists of
  mappings (bare scalar items fail closed, never unscanned),
  declaration values must agree across nesting levels, and
  declaration fields are substring-scanned for synthetic synonyms
  (simulated/simulator/simulation/fake/artificial/mock/fabricated/
  dummy/generated/test-data/testnet/sandbox), concatenated forms included;
  identity-bearing fields must agree exactly across levels; cyclic
  provenance is ineligible and cyclic recording raises
  RegistryError. All provenance/config/dataset/metrics/manifest
  walks are iterative or depth-bounded (nesting bound 100, expansion
  budget 100,000 nodes and 8,000,000 expanded UTF-8 string bytes
  counted per occurrence, so aliased/shared strings expand rather
  than hide) with DAG memoization and byte-bounded memoized string folding (only ASCII strings <=512 chars cached, 128 entries per cache, under ~2MB retained worst case; non-ASCII/larger strings folded uncached, declaration strings >4,096 chars, long non-ASCII structured manifest strings, and aggregate structured non-ASCII beyond 32,768 chars across the whole structure (per expanded occurrence) fail closed before folding, free text exempt and uncounted):
  excessive depth or expansion fails closed (ineligible /
  RegistryError / resume refusal), never RecursionError,
  exponential, or aliasing-amplified scan/storage. Stored registry
  JSON reads are bounded at 64,000,000 bytes; deep/oversized legacy
  rows surface RegistryError.
  Suite: 2,756 passed, 2 skipped (local Python 3.11 and 3.12;
  GitHub Actions pending). Independent adversarial review: ACCEPT
  after 11 preserved REJECT cycles. Combined APEX-002+APEX-003
  tree check (historical, pre-integration): 2,764 passed, 2 skipped
  (local Python 3.12).

## Unreleased — Wave 2 API containment + accounting integrity (local, unpublished)

APEX-007/008 developed on base `e1a6383` (branch HEAD `ae6fd75`, full suite
511 passed/2 skipped on local Python 3.12 and, in the Gate 1 run at that
commit, Python 3.11.18), integrated locally with
Wave 1 (APEX-002/003) on the integration branch. Unpublished; GitHub
Actions has not run; combined-tree full suite is a pending gate.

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
