# KNOWN_ISSUES — APEX

Status labels: **Verified** = reproduced and fixed or confirmed good;
**Lead** = audit-reported, not independently reproduced; **Unconfirmed** =
suspected but not demonstrated; **Process** = governance/operational gap.

## Verified and fixed

- **Gapped local range read (fixed).** `load_range` returned 9 bars for a
  10-bar request with one missing bar. It now validates the full regular grid
  and raises `DataFetchError` with expected/actual counts. Regression:
  `tests/test_data.py::test_load_range_rejects_gapped_local_range`.
- **Paper duplicate order ID (fixed).** A repeated `submit_order` with ample
  cash could record a second fill. Order IDs are now idempotent: an existing
  fill is returned without changing cash/position. Commit `b6ac3a1`.
- **Exit cost side (fixed).** A sell-to-close was charged on the buy side.
  The engine now uses the correct exit side. Commit `abcec27`.
- **Data-quality gates and fold-window evidence (implemented).** Fail-closed
  quality checks and effective-window evidence are in place; see
  `tests/test_backtest_regressions.py` and commit `9a91c2e`.
- **Monday-opened 1w grid (fixed).** The weekly grid used an epoch
  Thursday-aligned anchor. `first_grid_bar` now uses Monday 00:00 UTC for
  1w, and `grid_bar_count`, `ensure_complete`, and `_count_for_range` use
  it. Commit `b420636`; regressions include positive, non-Monday negative,
  `load_range`, and `_count_for_range` cases.
- **Paper sell-fee sign (fixed).** `Fill.cash_flow` added fees to sells, so
  each sell overstates cash by `2*fees`. It now subtracts fees for buys and
  sells; a 100bp buy/sell pair leaves cash 2.0 lower. Commit `809ca10`.
- **Order-ID payload fingerprint (fixed).** A resubmission with a different
  symbol/side/quantity/limit price returned the original fill or executed the
  modified order. It now returns a rejection. Commit `d92c92d`.
- **Paper engine result dedupe (fixed).** Resubmitting the same order ID
  inflated `result.fills`/`result.orders` while the ledger stayed correct.
  Result lists are now deduplicated by order ID. Commit `721c3bd`.
- **Tournament validation gates (fixed, historical semantics).** At
  `29b247d`, `multiple_testing` failed closed when a family was unevaluable
  (one unevaluable candidate rejected all); `_cycle_id` includes
  risk/stress/DSR knobs; hourly volatility uses 8760 periods. The
  multiple-testing semantics were later corrected in Wave 0 (per-candidate
  verdicts, full attempted family including tombstones); see below.
- **Paper order lifecycle (fixed, A3).** Rejected orders persist as terminal
  tombstones with a reason and timestamp; legacy statusless no-fill orders
  migrate to `rejected` without re-classifying post-migration accepted rows;
  `record_fill` refuses duplicate/mismatched fills; malformed engine
  candidates keep unique rejection IDs. Commit `617612b`. Full suite 168/2
  at that commit (historical; Wave 0: 273/2 at `fdf1819`).
- **Wave 0 hardening (fixed, 2026-12-18).** A10 strict config validation
  (`f6383fd`, `2120a48`), A6 evidence-linked promotion with separation of
  duties (`f0847c9`), T5 within-fold parameter sensitivity (`6eabc33`), T8
  atomic completion and verified resume (`076b8a2`), T4/T7/T9/T6 two-pass
  cycle statistics, tombstones, and fold evidence (`7d2ecce`, `fdf1819`).
  Each accepted only after independent adversarial review. Full suite
  **273 passed, 2 skipped** at `fdf1819`. Residuals: attestation is not
  authentication; evidence internal consistency is not authenticity;
  DSR/PBO are screening statistics; survivorship recorded, not solved.

- **Information-boundary defects (fixed, APEX-003; local, pending
  publication, not on origin).** `PanelView` carried a
  full-panel reference (future bars reachable by strategies); the paper
  engine filled same-bar at close, exposed the broker via `PaperContext`,
  and `submit_order(price=...)` let callers dictate fill prices. Now:
  copied history-only views, next-bar-open paper fills with final-bar
  expiry, immutable snapshot context, no public reference-price parameter,
  dict orders fail closed on unknown fields (including `price`).
  Reproduction/adversarial tests: `tests/test_info_boundary.py`.
  Historical paper results are not comparable across this change.
  Residual: in-process Python is not a sandbox against deliberately
  malicious code using private attributes/introspection; the boundary
  closes every supported/convenience interface.
- **Lifecycle binding (fixed, APEX-002; independent review ACCEPT;
  local, pending publication, not on origin).** Synthetic
  tournament evidence plus `allow_paper_trading` could previously produce
  `PAPER_TRADING` with no registry promotion, and gate thresholds could be
  weakened by caller config. The tournament now caps below paper status,
  synthetic/unknown-source evidence is ineligible for review approval and
  paper trading, thresholds have immutable policy floors at the existing
  defaults, tournament config fails closed, and the registry rejects
  promotion-eligible status/evidence on synthetic, conflicting,
  malformed, or unknown provenance in any declared form within the
  documented normalization contract (matching folds Unicode/
  camelCase/case/separator/confusable-homoglyph variants (defined
  subset; non-ASCII structured keys/values outside path-like and
  free-text fields fail closed regardless), ambiguous/
  conflicting/duplicate declarations fail closed, promotion-eligible
  provenance must match the recognized key/value-shape allowlist
  schema, and scans all
  provenance string values except free-text `notes`/`description`;
  substring matches outside free text fail closed, containers must be mappings or lists of mappings with no unscanned bare scalars, declaration values must agree across nesting levels, declaration fields are substring-scanned for synthetic synonyms (simulated/simulator/simulation/fake/artificial/mock/fabricated/dummy/generated/test-data/testnet/sandbox), concatenated forms included (fakedata/mockdata/sandboxed; mockingbird/regenerated also fail closed in declaration fields), identity-bearing fields (fingerprint/source_sha256/path/store_path/timeframe/symbol) must agree exactly across levels, cyclic provenance is ineligible and cyclic recording fails with RegistryError, so a filename
  containing "synthetic" is treated as synthetic). Historical
  rows are preserved and fail closed at promotion/best-run; resume
  refuses normalized/nested `PAPER_TRADING` manifest claims.
  Residuals: identities remain attested, not authenticated; evidence
  semantic relevance remains human attestation; encoded/split markers
  (percent/base64, literal `\uXXXX`, HTML entities, leet,
  `["syn", "thetic"]`) are not decoded — caller obfuscation
  equivalent to omission, under APEX-010/011 provenance binding.

## Integration status — Gates 3–4 (2026-12-21, local, unpublished)

Wave 1 (APEX-002/003) and Wave 2 (APEX-007/008) are integrated locally at
`8ae38f3` (**unpublished, not on origin; GitHub Actions has not run**).
Gate 3 ran the complete combined suite locally at that commit:
**3,002 passed, 2 skipped** (3,004 items) on both Python 3.12.3 (47m08s,
exit 0) and Python 3.11.18 (47m20s, exit 0). These are local results, not
CI results, and are not evidence of profitability or a tradable edge.
Gate 4, an independent adversarial review of the merged tree, returned
**CONDITIONAL PASS** (no merge-introduced contract break or critical
bypass), conditional on a CI timeout decision, the post-Gate-3
documentation update, and fix-or-waive decisions on the pre-existing
Medium findings below. Gate 4 finding IDs (D1–D5, C-F1, C-F3, and its
"A1"/"A2") are that review's own labels, distinct from identically named
IDs in the original audit register.

- **CI whole-job timeout risk (Gate 4 D1, High, remediation implemented
  locally, remote unverified).** The GitHub Actions workflow previously
  set `timeout-minutes: 45` for the whole job (checkout, Python setup,
  install, and suite). The Gate 3 suite alone took 47m08s / 47m20s
  locally — over budget before setup steps — and
  `tests/test_lifecycle_binding.py` accounts for 2,483 of 3,191 items
  (77.8%), so file-level sharding alone would not be sufficient. The
  staged remediation is implemented locally on the unpublished
  `apex/d1-ci-timeout` branch (90-minute interim whole-job ceiling,
  fixed 4 pytest-xdist workers with `--dist worksteal`, and non-gating
  `--durations=50` reporting); remote CI is unverified until Gate 5
  (push/PR/CI run) is separately authorized and executed, so D1 is
  not closed. Re-tighten the timeout to measured whole-job duration
  plus ~50% headroom after at least 3 consecutive green CI runs per
  Python leg with whole-job duration <= ~70% of the timeout.
  Tests must never be weakened, skipped, or removed to fit a timeout.
- **Evidence-integrity note (Gate 4 D4).** All cited pass counts are
  tallies of pytest progress markers; no evidence log contains a pytest
  summary line. The Gate 1 and Gate 3 logs carry full headers, exit
  codes, and durations and support the per-Python claims made from them.
  The Gate 2 targeted-run logs (`targeted-py312-final.txt` and
  `targeted-py311-final2.txt`) are byte-identical, dots-only files: they
  support only the 2,811-passed targeted count, **not** per-Python exit
  codes or durations, and must not be cited for those.
- **Gate 4 Medium code fixes (pending verification, not yet "Verified").**
  A Series price source ignoring the requested symbol (wrong-asset fills,
  including when the requested symbol's price was NaN) and `PaperEngine`
  safety flags silently ignored when a broker is supplied are fixed in the
  Gate-4 remediation, pending verification by the final complete suites on
  both Pythons at the final HEAD — see `CHANGELOG.md`. No
  post-remediation/final test count is claimed here until verified.

### Open Medium findings — not fixed, not waived (fix-or-waive before publication)

Each item below is **open**, severity **Medium**, and explicitly **not
fixed and not waived** by this documentation remediation. Disposition of
each is pending Joe's fix-or-waive decision before publication; documenting
an item here is not a waiver.

- **Interaction-seam test-coverage gaps (Gate 4 D5; Medium; fixed on
  `apex/d5-seam-coverage`, unpublished).** `tests/test_d5_interaction_seams.py`
  now covers the four cross-wave seams in-suite: combined action+price
  smuggling (top-level, casing variants, nested, and metadata-buried
  price fields fail closed with zero ledger mutation); APEX-003 engine
  next-bar fills combined with Wave 2 ledger persistence, restart,
  reconcile tamper detection, duplicate-fill refusal, and terminal-order
  non-resurrection; APEX-002 provenance (synthetic/unknown/blank/mixed)
  combined with the read-only API (verbatim representation, GET/POST
  containment, no on-disk mutation, API-vs-registry decision identity);
  and A5 water-filling caps combined with the paper engine (positions/
  gross within caps, explicit cash remainder, invalid weights failing
  before any order). The seam tests exposed one defect, fixed on the
  same branch: price fields buried in order `metadata` and a
  `limit_price` on a market order were accepted, persisted, and
  silently ignored; both now fail closed at order construction.
  Residuals: caps bind at decision time (no integrated weights-to-orders
  path rechecks exposure at the next-bar fill price), the API run-list
  summary does not carry dataset provenance (the run detail does), and
  reconcile detects ledger tampering but does not halt trading on it.
  D1 (CI timeout) remediation is implemented locally on
  `apex/d1-ci-timeout`; remote CI remains unverified (see above).
- **Blank-source laundering in `load_panel` (Gate 4 C-F1; Medium;
  fixed on `apex/cf1-blank-source`, unpublished).** A present source
  column with any blank, missing, whitespace-only, or malformed entry
  now declares `mixed` (promotion-ineligible) in both `load_panel` and
  `build_panel`; blanks are never dropped to launder the remainder.
  A wholly absent source column keeps the prior file-path default.
- **Resume-bundle verification (Gate 4 C-F3; Medium; fixed on
  `apex/cf3-resume-bundle`, unpublished).** Resume now cross-binds
  every evidence file to the manifest's embedded copy, checks
  hypothesis/variant family identity and counts, recomputes hypothesis-lifecycle
  counts and binds ranking, coverage, and the multiple-testing
  family to the candidates, enforces the final-lifecycle schema
  (non-string lifecycle values are claims and refuse resume), finite
  metrics, unique registry-run bindings, and the provenance cap on
  `APPROVED_FOR_REVIEW`. Dummy evidence no longer resumes. Residual:
  a fully self-consistent fabricated bundle can still pass —
  verification establishes internal consistency, not authenticity
  (attestation is not authentication); signing or a registry
  cross-check would be required to close that; resume-time approval
  fields are likewise not identity-bound to the recorded config.

## Leads and open risks

1. **`assess_quality` window-blindness (Lead, medium).** The audit reports that
   `assess_quality` has no requested-window parameter, so an 8-bar frame for a
   10-bar request can report `passed=True`. Not independently reproduced in
   this cycle. Next: add a focused test with an explicit expected row count and
   decide the API (expected_rows/window) before changing behavior.

2. **2-fold/600-bar tournament stall (Not reproduced, low/medium).** An
   earlier long-running 2-fold/600-bar cycle was killed without a stack. A
   bounded 600-bar/2-fold run (2 symbols, 1h, seed 20261204,
   `min_test_bars=100`, `embargo=24`, `bootstrap_n=100`) completed in
   27.31s with status `COMPLETED`, no coverage rejections, and all six
   candidates `REJECTED`. The earlier 90s kill is not reproduced; it may have
   been a different configuration or resource contention. The repro evidence is
   committed at `c0056d1` in `reports/apex_600_repro/`.

3. **Rejected paper orders (closed by A3, `617612b`).** The earlier
   price-resolution lead is handled by the tombstone contract: a
   price-resolution rejection is persisted with a reason and timestamp;
   legacy statusless no-fill orders migrate to `rejected`; and a rejected ID
   cannot later execute. Residual: low-level `record_order` does not
   resurrect terminal orders; partial fills are not implemented.

4. **Architecture/risk/API audit — COMPLETED.** Findings are in
   `AUDIT_FINDINGS.md`. A1/A2/A3/A4 fixed; Wave 0 closed A6 and A10.
   Wave 2 (integrated locally with Wave 1 at `8ae38f3`, unpublished,
   GitHub Actions pending; Gate 3 local suite and Gate 4 conditional pass
   recorded above) closed
   **A5** (caps-only magnitude-safe water-filling; unabsorbable target leaves
   cash; invalid inputs fail closed), **A7** (`UNIQUE(order_id)`; legacy
   duplicate ledgers refuse to open before any migration writes, never
   modifying database/WAL bytes — no sidecars in the common
   no-hot-sidecar case, but a hot-WAL/journal pre-check may create
   `-shm` beside the resolved file and may fail in an unwritable
   directory; operator repair required), **A8** (`action` alias fixed;
   malformed orders fail closed without mutation; partial fills
   rejected), **A9** (GETs read-only;
   missing registry creates nothing; hot-WAL reads may create `-shm` but
   never modify DB/WAL bytes), **A11** (loopback default, `--allow-remote`
   opt-in, Host/Origin/Content-Type containment). Residuals: no API
   authentication (loopback/local processes trusted); `--allow-remote`
   Host checks still apply, so bind a specific interface for remote use.

5. **Tournament/strategy-evaluation audit — COMPLETED.** T1/T2/T3 fixed;
   Wave 0 closed T4/T5/T6/T7/T8/T9 (`AUDIT_FINDINGS.md`). The 2-fold/600-bar
   repro was completed at 27.31s with all candidates rejected (historical,
   pre-Wave-0 statistics).

6. **5000-bar 6-fold determinism harness — DONE.** run1/run2 COMPLETED, the
   substantive comparison is equal, and raw differences are only volatile
   metadata. Evidence is committed at `793dd00`; the harness is no longer
   consuming CPU/memory.

7. **Large 1996 evidence commit (Process, low).** `bc74a0f` adds manifests,
   candidates, SQLite files, and a summary; the summary is the primary artifact.
   Raw evidence is intentionally retained. If repository size becomes a
   concern, move raw artifacts out of tracked history or use an evidence
   store.

8. **Untracked `.idea/` (Process, low; historical note, not re-verified
   2026-12-21).** At the time of the original note, only the IDE workspace
   remained untracked; harness and 600-bar evidence are committed
   (`793dd00`, `c0056d1`). Whether `.idea/` is still present/untracked in
   the current integration worktree was not re-verified in the Gate 4
   documentation remediation, so this item must not be read as a current
   worktree-state claim; check before publication. Preserve user files;
   do not mix diagnostics into source commits.

9. **CRLF warnings (Process, low; historical note, not re-verified
   2026-12-21).** Some test/source files previously showed CRLF/LF
   conversion warnings; `b420636` touched `store.py` and `test_data.py`.
   Whether those warnings still occur on the current integration tree was
   not re-verified in the Gate 4 documentation remediation. If they recur
   and the project policy is LF, normalize in a dedicated line-ending
   commit, separate from any functional change.

## Known scope gaps

- Continuous research scheduling, monitoring, performance attribution, and
  dashboard exploration are not complete.
- Independent risk approval workflows and production recovery are not complete.
- No live trading, no capital allocation, and no verified performance claims
  are permitted. APEX is not profitability-validated and not
  live-trading-ready.