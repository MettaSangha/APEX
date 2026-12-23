# A6 — promotion gate: decision required

Status: OPEN (owner decision). No code change made.

## Fact

`Registry.promote` (`src/apex/registry.py` 629-675) requires non-empty `approved_by` and `approval_ref` and, when `require_validation`, a run status in `{"VALIDATED", "PROMOTABLE", "READY_FOR_PROMOTION"}`. The status is self-declared at run-record time (`record_run` defaults to `VALIDATED`, line 615), and promotion does not verify that the validator differs from the proposer or that validation evidence (DSR/PBO/risk artifacts) exists. Any non-empty approver strings therefore suffice to promote a self-declared `VALIDATED` run.

The tournament pipeline's `APPROVED_FOR_REVIEW` label (`pipeline.py` 1602) is also a label, not a promotion; the durable gate is `registry.promote`.

## Options

- **A — External approval reference:** promotions must resolve `approval_ref` to an approval record whose approver differs from the producer/requester, with a timestamp. Strongest audit; requires an approval store/UI and a workflow for owners to record approvals.
- **B — Distinct validator + evidence hash:** at validation completion, record `validator_id` and an `evidence_hash` (DSR/PBO/risk manifest); promotion requires a validator distinct from the proposer and a present/matching evidence hash. Lower integration cost; trusts the validator process rather than an independent authority.

## Recommendation

Implement **B now** (small, reversible, fits existing provenance fields), then **A** when an approval UI exists. Either way, promotion must not be possible from the proposing process alone.

## Decision needed

Choose A or B (or specify a different gate). I will implement, test, and document the chosen gate on a branch and merge it only after your selection.
