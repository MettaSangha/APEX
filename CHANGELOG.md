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
  Suite: 281 passed, 2 skipped (local Python 3.12; 3.11 CI pending).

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

Still open: A5 (exposure limits), A7 (ledger schema uniqueness), A8
(order contract), A9/A11 (API read-only behavior and exposure). See
`KNOWN_ISSUES.md`.

## 0.1.0

Initial paper-only research harness: public-data ingestion, purged
walk-forward research, experiment registry, local API/dashboard.
