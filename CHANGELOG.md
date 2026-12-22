# Changelog

All notable changes to APEX are recorded here. Dates are commit dates;
historical verification results are preserved in `VERIFICATION_REPORT.md`
with dated labels.

## Unreleased — Gate 3 / Gate 4 integration verification and remediation (local, unpublished)

Wave 1 (APEX-002/003) and Wave 2 (APEX-007/008) are integrated locally on
`apex/integration-wave1-wave2` at `8ae38f3`. This branch is **unpublished,
not on origin, and GitHub Actions has not run**; every result below is a
local result, not a CI result.

- **Gate 3 complete suite (2026-12-21, at `8ae38f3`):** **3,002 passed,
  2 skipped** (3,004 items; skips are the opt-in network tests) on both
  Python 3.12.3 (47m08s, exit 0) and Python 3.11.18 (47m20s, exit 0),
  run sequentially locally. Counts are tallies of pytest progress markers;
  the evidence logs contain no pytest summary line. The Gate 1 and Gate 3
  logs carry full headers, exit codes, and durations supporting these
  claims. By contrast, the Gate 2 targeted-run logs
  (`targeted-py312-final.txt` / `targeted-py311-final2.txt`) are
  byte-identical dots-only files: they support only the 2,811-passed
  targeted count, not per-Python exit codes or durations, and no such
  per-Python claim should be cited to them.
- **Gate 4 independent adversarial review (2026-12-21, at `8ae38f3`):
  CONDITIONAL PASS.** No merge-introduced contract break or critical
  bypass was found. Conditions before any publication gate: a CI timeout
  decision, this post-Gate-3 documentation update, and fix-or-explicit-
  waive decisions on pre-existing Medium findings. (Gate 4 finding IDs
  such as "A1"/"A2" are that review's own labels and are distinct from the
  identically named findings in the original audit register in
  `AUDIT_FINDINGS.md`.)
- **CI timeout risk (Gate 4 D1; staged remediation implemented locally,
  remote unverified):** the workflow's previous 45-minute timeout was a
  whole-job budget (checkout, setup, install, and suite), while the
  Gate 3 suite alone took 47m08s / 47m20s locally, before any setup
  steps. `tests/test_lifecycle_binding.py` is 2,483 of 3,191 items
  (77.8%), so file-level sharding alone would not suffice. On the
  unpublished `apex/d1-ci-timeout` branch: 90-minute interim whole-job
  ceiling, fixed 4 pytest-xdist workers (`--dist worksteal`), and
  non-gating `--durations=50` reporting. CI hardware may differ, so the
  remote outcome is unverified until Gate 5 is separately authorized
  and executed; D1 is not closed. Re-tighten after at least 3
  consecutive green CI runs per Python leg with whole-job duration
  <= ~70% of the timeout. Tests are never weakened, skipped, or
  removed to fit a timeout.
- **Gate 4 Medium code fixes (in this remediation, pending verification):**
  the Series price source ignoring the requested symbol (a buy could fill
  at another symbol's price, including when the requested symbol's price
  was NaN) and `PaperEngine` safety flags being silently ignored when a
  broker is supplied are fixed in the Gate-4 remediation, pending
  verification by the final complete suites on both Pythons at the final
  HEAD. No post-remediation/final test count is claimed in this entry;
  counts will be recorded only once those final suites are verified.
- **Gate 4 C-F1 blank-source laundering fixed** on the unpublished
  `apex/cf1-blank-source` branch: a present source column with any
  blank/missing/whitespace-only/malformed entry declares `mixed`
  (promotion-ineligible) in `load_panel` and `build_panel`.
- **Gate 4 C-F3 resume-bundle verification fixed** on the unpublished
  `apex/cf3-resume-bundle` branch: resume cross-binds evidence files
  to the manifest, hypothesis/variant family identity and counts,
  bound aggregates, final-lifecycle schema (non-string lifecycle
  claims refuse resume), and the provenance cap; dummy evidence no
  longer resumes. Residual: a fully self-consistent fabricated
  bundle can still pass (consistency, not authenticity).
- **Gate 4 D5 interaction-seam coverage fixed** on the unpublished
  `apex/d5-seam-coverage` branch: `tests/test_d5_interaction_seams.py`
  covers action+price smuggling, engine×ledger restart/reconcile,
  provenance×read-only API, and caps×paper-engine seams in-suite. The
  tests exposed price fields buried in order `metadata` and
  `limit_price` on market orders being accepted and silently ignored;
  both now fail closed at order construction. D1 (CI timeout)
  remediation is implemented locally on `apex/d1-ci-timeout`; remote
  CI remains unverified. See `KNOWN_ISSUES.md`.
- **Documentation corrections:** stale post-Gate-3 statements (combined
  suite / CI runtime "pending", an outdated test count in
  `ARCHITECTURE.md`, and an `AUDIT_FINDINGS.md` note contradicting its own
  Closed-Wave-2 register for A7/A9/A11) are corrected in this remediation.
- Nothing in Gate 3 or Gate 4 is evidence of profitability or a tradable
  edge; APEX remains paper-only, not profitability-validated, and not
  live-trading-ready.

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
Wave 1 (APEX-002/003) on the integration branch at `8ae38f3`. Unpublished;
GitHub Actions has not run. The combined-tree full suite has since run
locally as Gate 3 (3,002 passed, 2 skipped on both Python 3.12.3 and
3.11.18; see the Gate 3 / Gate 4 entry above, including the measured
45-minute CI whole-job timeout risk).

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
