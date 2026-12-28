# GOVERNANCE — APEX

**Status:** Canonical control plane, established 2026-12-23 (Phases 0–4).
**Authority:** The repository owner (MettaSangha) retains all authority over scope,
merges, deletions, and any action touching the §182 HARD HOLD. This file records
rules; it does not grant permission.
**Migration state:** Canonical records now exist under `governance/`. Original
status/decision/ledger files remain in place and are **not** authoritative until
migration is independently verified and the owner approves archiving.

## 1. Purpose

One authoritative record per concern; agents consult before acting and update only
their assigned records after a verified milestone. This is a control plane, not a
narrative: it must answer "what is true, who may do what, what evidence supports
it, and what happens next" without guessing.

## 2. Single source of truth

| Concern | Canonical record | Legacy records retained (not authoritative) |
|---|---|---|
| Project state | `STATE.md` | `PROJECT_STATE.md`, `docs/CURRENT_STATUS_20261223.md`, `docs/DEVELOPMENT_LEDGER.md` (status snapshot), `NEXT_ACTIONS.md` |
| Workstreams | `LEDGER.md` §1 | `docs/TASK_LEDGER.md` WP table, plan packet §workstreams |
| Authorization | `AUTHORIZATIONS.md` | `DECISIONS.md` safety rows, `docs/A6_PROMOTION_GATE_DECISION.md`, S182/E1 decision records in sibling repos |
| Decisions | `DECISIONS.md` | root `DECISIONS.md`, S182 `S182_Decision_Record.md`, E1 `DECISION_LOG`/`DECISION_POINTS` |
| Evidence | `LEDGER.md` §2 + `reports/` artifacts by hash | `VERIFICATION_REPORT.md`, `AUDIT_FINDINGS.md`, `docs/BASELINE_*`, `docs/CURRENT_PR5.md`, plan packet |
| Handoffs | `HANDOFF.md` | `S182_.../HANDOFF_2026-12-05.md`, E1 `ITERATION_*.md`, plan packet |

A fact appearing in more than one place is acceptable only when one is marked
canonical and the other is explicitly historical. Two live "current" claims are a
defect, not redundancy.

## 3. Evidence and status language

Every claim carries one label: `FACT` (directly observed/commanded), `INFERENCE`
(reasoned from FACTs), `HYPOTHESIS` (plausible, untested), `UNKNOWN` (not
determined), `CONTRADICTION` (sources disagree), `RECOMMENDATION` (proposal, not
execution), or `AUTHORIZED DECISION` (owner-approved, with scope and date).

Status is never collapsed. Distinguish at minimum:

`PROPOSED` → `AUTHORIZED` → `IMPLEMENTED` → `TESTED` → `VERIFIED` → `COMMITTED`
→ `PUBLISHED`

A change can be implemented and tested without being verified on the current tree,
committed, or published. Each step requires its own evidence (command, exit code,
counts, or SHA). "Green" is not a status; the command and its result are.

## 4. Update protocol

1. **Consult first.** Read the canonical record(s) for the concern before acting.
2. **Scope the write.** Name the exact file(s) and the reason before editing.
3. **Verify before recording.** No row, status, or decision without a command,
   exit code, count, or SHA. If verification was not run, say so (`UNKNOWN`).
4. **Append, don't rewrite.** `LEDGER.md` is append-only. Corrections are new rows
   referencing the row they correct. Decisions are superseded by a new row, never
   edited in place.
5. **One owner per record.** The lead agent owns `GOVERNANCE.md`,
   `AUTHORIZATIONS.md`, and `HANDOFF.md`; the lead or a named agent owns
   `STATE.md`/`LEDGER.md`; `DECISIONS.md` changes require owner approval.
6. **Report the diff.** Every change states file scope, reason, and verification.

## 5. Prohibitions (absolute unless separately authorized)

- No deletion, pruning, force-push, history rewrite, or overwrite of uncommitted work.
- No automatic commits, pushes, merges, or PR creation.
- No action on the §182 HARD HOLD; this governance does not lift, reinterpret,
  or bypass it.
- No manufactured approvals, decisions, or completion statuses.
- No action outside the currently authorized phase. Phase 5–6 require separate
  explicit approval.

## 6. Change and migration rules

- Changes are small, reversible, and scoped. A backup or bundle exists before any
  structural change (see `HANDOFF.md` for the Phase 0 bundle).
- Legacy originals are preserved until migration is independently verified. Archiving
  is an owner decision, not a cleanup default.
- A record is "current" only if its pinned SHA/branch matches live state at the time
  of writing. Otherwise it is historical and must be labelled.
- The checker (`check_governance.py`) is read-only and is the minimum enforcement;
  it does not authorize anything.

## 7. Agent coordination (Hermes/Muse)

- Work per task in an isolated worktree or a clearly named branch; never edit
  shared `main` directly unless authorized.
- A handoff entry states agent, worktree/branch, commit, done/verified/not-done,
  exact next action, blockers, and files touched.
- Parallel agents must not write the same canonical record. Partition by concern;
  conflicts are resolved by the owner, not by last-writer-wins.
- Preserve Muse-originated artifacts and lineage. If lineage is unproven, record it
  as `UNKNOWN` rather than assuming supersession.