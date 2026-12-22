# Audit findings — read-only audits

- Two independent read-only audit passes (architecture/risk/paper/API;
  tournament/strategy/statistics).
- Date: 2026-12-04. Both audits were read-only; they modified no files and did
  not run servers or long cycles.
- Result: 2 high confirmed, 4 medium confirmed, 6 low/process confirmed,
  1 unverified, plus verified-good behavior.

## Fixed this cycle

| ID | Finding | Severity | Commit |
|---|---|---|---|
| A1 | Sell-side fees were credited instead of debited in `Fill.cash_flow` | High | `809ca10` |
| A2 | Order-ID idempotency ignored the payload fingerprint; a retry could return a fill for a different symbol/quantity | Medium | `d92c92d` |
| T1 | `min_folds` was a no-op when `folds < min_folds`; the multiple-testing gate was silently inert | High | `29b247d` |
| T2 | `_cycle_id` omitted risk/stress/DSR knobs; `resume=True` could replay stale evidence | Medium | `29b247d` |
| T3 | `volatility_target`/`regime_trend` annualized hourly bars with `sqrt(365)` instead of 8760, overstating weights ~4.9x | Medium | `29b247d` |
| A4 | `PaperEngine` result lists duplicated fills/orders when a strategy resubmitted the same order ID | Medium | `721c3bd` |
| A3 | Rejected orders persisted as statusless accepted orders; rejections lived only in the in-memory broker list | Medium | `617612b` |

## A3 lifecycle contract (tombstone, not purge)

A3 is implemented as a tombstone contract, not a purge:

- **Order ID is the idempotency key.** The first submission for an ID establishes the order and its terminal outcome. The row is never deleted or overwritten.
- **Terminal states.** The synchronous broker produces exactly one fill per order. `filled` means the order has a fill row and no rejection; `rejected` means it has no fill and carries a rejection reason and timestamp; `accepted` is a non-terminal/legacy state. A ledger with multiple fills for one order is treated as an inconsistency and refused on duplicate resolution. The broker returns a fill or a rejection and never leaves an accepted order visible after a successful terminal commit.
- **Rejections are tombstones.** A rejected order keeps its full original payload, status `rejected`, reason, and rejection timestamp. It has no fill and no cash/position effect. Retaining the row is what lets restart and duplicate-ID resolution distinguish a rejected order from an accepted one, and prevents a later conflicting payload from overwriting the original.
- **Duplicate same ID + same trade payload** (`symbol`, `side`, `quantity`, `order_type`, `limit_price`, `reduce_only`): idempotent. A filled original returns the original fill; a rejected original returns the original rejection; a non-terminal original is refused rather than executed. No new order, fill, cash, or position effect.
- **Duplicate same ID + different trade payload:** conflict. The original wins. The conflicting submission is rejected with the existing "different payload" reason and is never inserted as a second order or executed.
- **Engine result reconciliation.** Duplicate rejection events for one order ID are collapsed in `PaperRunResult.rejections`; a durable rejection wins over a transient conflict, so the original terminal outcome is what the run reports.
- **Restart/recovery.** File-backed ledgers persist terminal status, reason, and rejection timestamp. Reopening must not reset cash, positions, or order outcomes. Legacy statusless orders are migrated to `filled` when they have a fill and to `rejected` with an explicit legacy reason when they do not (fail closed).
- **Atomicity.** A terminal fill commits the order row, fill row, position update, and cash update together; a rejection commits the order tombstone together. A failed terminal commit rolls back and leaves no accepted orphan.
- **Ledger-level guards.** `record_fill` refuses a second fill, an already-filled order, and a fill whose symbol, side, or quantity differs from the order. `record_filled_order` validates the fill before writing. `record_order` is idempotent for an identical accepted payload and raises on a conflicting duplicate. The legacy backfill runs only when the legacy schema lacks the `status` column, so post-migration accepted orders are not re-classified on reopen.
- **Reconciliation.** Every order has exactly one terminal outcome in the synchronous broker. Filled orders have fills; rejected orders have no fills and a reason. Cash equals initial cash plus the sum of fill cash flows; positions equal the sum of signed fill quantities. `get_orders` status agrees with `get_fills`.
- **No execution after rejection.** A rejected ID stays rejected regardless of later price, cash, or funding changes; duplicate resolution uses the original terminal outcome, not revalidation.

The broker exposes `persisted` on each `Rejection`: `True` when the rejection has a durable order tombstone, `False` for transient requests (malformed/hold, conflict, non-terminal duplicate, or terminal-commit failure). The ledger, not the in-memory list, is the source of truth.

## Findings register (status as of Wave 0 closure, 2026-12-18)

## Wave 0 hardening — closed (2026-12-18)

Wave 0 closed the findings below. Each item was implemented with regression
tests and accepted only after independent adversarial review (most were
rejected at least once before acceptance). Full suite at `fdf1819`:
**273 passed, 2 skipped**. Thresholds were not changed.

| ID | Finding | Status | Commit |
|---|---|---|---|
| A10 | Config booleans coerced without type checks; direct `Config` construction bypassed validation; credential-like keys and non-finite values loaded | Closed, review ACCEPT | `f6383fd`, `2120a48` |
| A6 | Registry promotion accepted self-declared `VALIDATED` without evidence or separation of duties | Closed, review ACCEPT | `f0847c9` |
| T5 | Parameter-sensitivity gate vetoed a hypothesis if any variant was invalid in any fold; pooled dispersion conflated fold and parameter variance | Closed, review ACCEPT | `6eabc33` |
| T8 | Manifest marked `COMPLETED` before evidence writes; resume never resumed and replayed unverified claims; registry failures swallowed | Closed, review ACCEPT (3 passes) | `076b8a2` |
| T4 | PBO computed per-hypothesis on hypotheses processed so far; unevaluable PBO exposed as a float; `min_folds` unvalidated | Closed, review ACCEPT | `7d2ecce`, `fdf1819` |
| T7 | Coverage-rejected hypotheses vanished from candidates/registry and the multiple-testing family; normal CDF claimed as t-test; one unevaluable candidate vetoed the cycle; MT gate inverted | Closed, review ACCEPT | `7d2ecce`, `fdf1819` |
| T9 | DSR ignored cross-trial variance, fabricated it from SR², deflated a single trial, clamped non-positive variance into a pass; second divergent DSR implementation | Closed, review ACCEPT | `7d2ecce`, `fdf1819` |
| T6 | Manifest `fold_results` showed one global winner per fold; invalid variant-folds discarded | Closed, review ACCEPT | `fdf1819` |

Residual risks from Wave 0, explicit: registry identities are attested
strings, not authenticated humans (attestation is not authentication);
resume verification establishes internal consistency of evidence, not
authenticity (a fully self-consistent forged bundle still resumes);
DSR/PBO are screening statistics (see statistical limitations in
`README.md`); survivorship exposure from incomplete variants is recorded,
not solved.

Still open after Wave 0 were A5/A7/A8/A9/A11; Wave 2 (local branch
`apex/wave2-007-008` on `e1a6383`, integrated locally with Wave 1,
unpublished, GitHub Actions pending; Gate 3 local suite / Gate 4
conditional pass below) closed them: caps-only magnitude-safe exposure limits,
`UNIQUE(order_id)` fills with fail-closed legacy-duplicate migration
(refused open never modifies database/WAL bytes; no sidecars when no
hot sidecar exists, but a hot-WAL/journal duplicate pre-check reads the
WAL and may create `-shm` beside the resolved file, and may fail where
that directory is unwritable), `action` order alias, read-only API
GETs, and loopback/`--allow-remote` bind containment with Host/Origin
checks. Residuals: no API authentication, hot-WAL `-shm` sidecar
creation on read, legacy duplicate ledgers require operator repair. APEX remains paper-only, not profitability-validated,
and not live-trading-ready.

## Wave 1 — APEX-002 lifecycle binding (2026-12-19, review ACCEPT, pending publication)

Finding (2026-12-19 §11 audit, Critical): synthetic tournament evidence
plus the `allow_paper_trading` config boolean produced `PAPER_TRADING`
lifecycle with no source-type check and no registry promotion (A6 gate
disconnected from tournament lifecycle); gate thresholds were unvalidated
caller-controlled config values; tournament config accepted unknown keys
and truthy non-boolean flags.

Fix: tournament lifecycle capped at `APPROVED_FOR_REVIEW` /
`CONDITIONALLY_ACCEPTED` with `source_type`, `paper_trading_eligible`,
`promotion_requirements`, and `lifecycle_cap_reason` recorded per
candidate; synthetic/unknown-source evidence ineligible for review
approval and paper trading under any configuration; immutable policy
floors at existing threshold defaults (tighten-only); strict tournament
config validation; registry rejects promotion-eligible status and
validation evidence on synthetic, conflicting, malformed, or unknown
provenance (explicit synthetic markers in any form within the
documented normalization contract, nested and homoglyph included;
keys/values folded for Unicode NFKC, accents, zero-width characters,
camelCase, case/separators, and a defined confusable-homoglyph subset
(non-ASCII structured keys/values outside path-like/free-text fields
fail closed; promotion-eligible provenance must match the recognized
key/value-shape allowlist schema); ambiguous/
conflicting/duplicate source declarations fail closed at every gate;
every provenance string value scanned
under any key except free-text `notes`/`description`; substring
matches fail closed) and refuses promotion/best-run selection of
legacy ineligible rows without modifying them; resume refuses
normalized/nested `PAPER_TRADING` and `paper_trading_eligible`
manifest claims. Containers must be mappings or lists of mappings
(bare scalar items fail closed, never unscanned), declaration values
must agree across nesting levels, and declaration fields are
substring-scanned for synthetic synonyms (simulated/fake/
artificial/mock/fabricated/dummy/generated/test-data/testnet/
sandbox), concatenated forms included; identity-bearing fields
agree exactly across levels; cyclic provenance fails closed.
Reproduction tests: `tests/test_lifecycle_binding.py`.
Residuals: attestation is not authentication; a local-file panel's
provenance is still caller-attested; evidence semantic relevance remains
human attestation (APEX-011 scope).

## Original register (statuses updated in place)

| ID | Finding | Severity | Status | Next |
|---|---|---|---|---|
| A3 | Rejected orders persist as statusless accepted orders; rejections live only in the in-memory broker list | Medium | Fixed (`617612b`) | Tombstone contract, migration guard, ledger guards, restart/conflict/rollback tests, 168/2 verified; no remaining A3 action. |
| T4 | PBO is unevaluable below 4 folds; 2/3-fold overrides can never pass without warning, and the reason is misattributed | High governance | Closed (`7d2ecce`, `fdf1819`) | Cycle-level PBO on complete-coverage family, null when unevaluable, `min_folds` validated, cycle-start warning; review ACCEPT. |
| T5 | Parameter-sensitivity gate vetoes a hypothesis if any variant is invalid in any fold, even when selected variants cover every fold | Medium latent | Closed (`6eabc33`) | Within-fold dispersion at unchanged 0.75 threshold; incomplete variants recorded, not vetoing; review ACCEPT. Residual: survivorship/MNAR and mean dilution recorded, not solved. |
| T6 | Manifest `fold_results` shows the global winner, not the per-hypothesis selected variants | Low-medium | Closed (`fdf1819`) | `candidate_fold_results` + `variant_fold_results` (incl. invalid rows with errors) in manifest and evidence JSONL; legacy `fold_results` unchanged; review ACCEPT. |
| T7 | Coverage-rejected hypotheses disappear from candidates/ranking/registry; the multiple-testing family shrinks | Low | Closed (`7d2ecce`, `fdf1819`) | Tombstone candidates in full MT family (p=1.0), REJECTED registry runs, Student-t raw p, per-candidate verdicts, inverted gate corrected; review ACCEPT. |
| T8 | Manifest marked `COMPLETED` before evidence writes; registry creation outside the failure handler | Process | Closed (`076b8a2`) | Evidence-first atomic completion, verified resume, failure history preserved; review ACCEPT (3 passes). Residual: internal consistency, not authenticity. |
| T9 | DSR `sr_variance` fallback; pooled per-fold variants; `n_trials=16` | Low methodological | Closed (`7d2ecce`, `fdf1819`) | BLP SR0 from measured cross-trial variance, `n_trials=19` declared convention, validation.py unified; review ACCEPT. |
| A5 | `enforce_exposure_limits` can exceed `max_weight` after renormalization | Low | Closed Wave 2 (local) | Caps-only water-filling; cash remainder; invalid inputs fail closed |
| A6 | Registry promotion accepts a self-declared `VALIDATED` status without validation evidence or approver authentication | Low | Closed (`f0847c9`) | Evidence-linked VALIDATED, named recorder, approver/recorder/validator distinct, re-verification at promotion; review ACCEPT. Residual: attested strings, not authenticated humans. |
| A7 | Direct `ledger.record_fill` can double-count; fills table has no `UNIQUE(order_id)` | Low | Closed Wave 2 (local) | Unique constraint + fail-closed migration; reconcile() |
| A8 | `order_from_any` has a dead `action` branch | Low | Closed Wave 2 (local) | Alias fixed; malformed orders fail closed |
| A9 | `GET /api/runs` creates schema/WAL state on a missing registry | Process | Closed Wave 2 (local) | Read-only registry open; hot-WAL `-shm` residual documented |
| A10 | Config booleans coerced without type checks; direct `Config` construction bypasses validation | Process | Closed (`f6383fd`, `2120a48`) | Strict fail-closed validation at load and construction; review ACCEPT. Residual: not an in-process security boundary. |
| A11 | Local API has no auth/origin check; `--host` is unrestricted | Low | Closed Wave 2 (local), residual | Loopback default + `--allow-remote` + Host/Origin checks; still no authentication |

## Integration Gates 3–4 (2026-12-21, local, unpublished)

Wave 1 and Wave 2 are integrated locally at `8ae38f3` (unpublished, not on
origin; GitHub Actions has not run — all results below are local, not CI).

- **Gate 3 complete suite:** **3,002 passed, 2 skipped** (3,004 items) on
  both Python 3.12.3 (47m08s, exit 0) and Python 3.11.18 (47m20s, exit 0)
  at `8ae38f3`. Counts are tallies of pytest progress markers; no evidence
  log contains a pytest summary line. Evidence integrity: the Gate 1 and
  Gate 3 logs carry full headers, exit codes, and durations supporting
  their claims, whereas the Gate 2 targeted-run logs
  (`targeted-py312-final.txt` / `targeted-py311-final2.txt`) are
  byte-identical dots-only files that support only the 2,811-passed
  targeted count — not per-Python exit codes or durations, which must not
  be cited to them.
- **Gate 4 independent adversarial review: CONDITIONAL PASS.** No
  merge-introduced contract break or critical bypass was found.
  Conditions before any publication gate: a CI timeout decision (below),
  the post-Gate-3 documentation update, and fix-or-explicit-waive
  decisions on pre-existing Medium findings. Gate 4's finding IDs are that
  review's own labels, distinct from identically named IDs in the original
  register above (e.g. Gate 4 "A1"/"A2" are not the original A1/A2).
- **CI timeout risk (High; staged remediation implemented locally,
  remote unverified):** the workflow's previous 45-minute timeout was a
  whole-job budget (checkout, setup, install, suite); the Gate 3 suite
  alone took 47m08s / 47m20s locally, and
  `tests/test_lifecycle_binding.py` is 2,483 of 3,191 items (77.8%), so
  file-level sharding alone would not suffice. On the unpublished
  `apex/d1-ci-timeout` branch: 90-minute interim ceiling, fixed 4
  pytest-xdist workers (`--dist worksteal`), non-gating
  `--durations=50`. CI hardware may differ, so the remote outcome is
  unverified until Gate 5 is separately authorized and executed; D1 is
  not closed. Re-tighten after at least 3 consecutive green CI runs
  per Python leg with whole-job duration <= ~70% of the timeout.
  Tests are never weakened to fit a timeout.
- **Gate 4 Medium code findings fixed in the Gate-4 remediation, pending
  verification** by the final complete suites on both Pythons at the final
  HEAD (see `CHANGELOG.md`; no post-remediation/final test count is
  claimed here until verified): a Series price source ignoring the
  requested symbol
  (wrong-asset fills, including when the requested price was NaN), and
  `PaperEngine` safety flags silently ignored when a broker is supplied.
- **Gate 4 D5 interaction-seam coverage fixed** on the unpublished
  `apex/d5-seam-coverage` branch (`tests/test_d5_interaction_seams.py`;
  detail in `KNOWN_ISSUES.md`), including a fail-closed fix for price
  fields buried in order metadata and `limit_price` on market orders.
  (Blank-source handling in `load_panel`, C-F1, is fixed on the
  unpublished `apex/cf1-blank-source` branch; substantive resume-bundle
  verification, C-F3, on the unpublished `apex/cf3-resume-bundle`
  branch, with the self-consistent-forgery residual documented. D1
  remediation is implemented locally on `apex/d1-ci-timeout`; remote
  CI remains unverified, as above.)
- Gate 3/Gate 4 results are research-integrity evidence only — not
  evidence of profitability or a tradable edge. APEX remains paper-only,
  not profitability-validated, and not live-trading-ready.

## Verified good

- No live-order, credential, or network path in the inspected files; safety
  allowlist/URL/credential checks are present.
- Limit/slippage/buy-side accounting is correct; over-selling is rejected;
  partial fills are not implemented (documented scope, not an invariant break).
- Ledger-level order-ID idempotency holds; run records are append-only; the API
  reads the registry and runs in-memory synthetic backtests.
- Fold geometry, return derivation, and data-audit fail-closed behavior are
  sound. PBO fails closed below 4 folds; the 1996 2-fold run rejects all
  candidates.
- 5000-bar 6-fold harness: run1/run2 `COMPLETED`, substantive comparison
  equal, raw differences only volatile metadata.

## Not verified

Historical note (2026-12-04 audit): HTTP API behavior, concurrent registry
inserts, and direct `Config` construction were not verified then; neither
were T5 end-to-end rejection, the real `_cycle_id` resume branch, or T9 DSR
sensitivity. Wave 0 subsequently verified direct `Config` construction
(A10), T5, resume (T8), and DSR (T9) with regression tests and independent
adversarial review. HTTP behavior (A9/A11) and concurrent registry inserts
(A7) were still open at that point; they are **not** still open now: Wave 2
closed A7, A9, and A11 locally (integrated with Wave 1 at `8ae38f3`,
unpublished, GitHub Actions pending), consistent with the Closed-Wave-2
register above — A7 via `UNIQUE(order_id)` fills with fail-closed
legacy-duplicate migration, A9 via read-only API GETs, A11 via loopback
default plus `--allow-remote` and Host/Origin/Content-Type containment.
Their documented residuals remain: no API authentication (loopback/local
processes trusted), a possible hot-WAL `-shm` sidecar on read, and legacy
duplicate-fill ledgers requiring operator repair.