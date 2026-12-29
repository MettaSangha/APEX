# AUTHORIZATIONS — APEX (canonical)

**Status:** Canonical authorization record, established 2026-12-23.
**Rule:** An authorization is valid only with scope, actor, and (where relevant)
expiry. Goals, prior actions, or technical capability never imply permission.
§182 remains active and is not modified by this file.

## 1. Active restrictions (no authorization in this phase lifts them)

| ID | Restriction | Basis | State |
|---|---|---|---|
| R-01 | §182 HARD HOLD: no SoloEmpire commercial/financial actions | Owner hold, active since 2026-11-25 per vault records | ACTIVE |
| R-02 | Paper/research only; no live orders, credentials, real capital, or execution paths | `DECISIONS.md` D-001/D-002; repository design | ACTIVE |
| R-03 | No destructive Git/filesystem operations: no delete, prune, force-push, history rewrite, or overwrite of uncommitted work | Owner instruction, 2026-12-23 | ACTIVE |
| R-04 | No automatic commits, pushes, merges, or PR creation | Owner instruction, 2026-12-23 | ACTIVE |
| R-05 | No manufacturing of approvals, decisions, or completion statuses | Owner instruction; evidence-first standard | ACTIVE |

## 2. This authorization (Phases 0–4)

**Authorized:** read-only inspection; creating additive files under `governance/`;
creating a backup directory outside the repository (bundle + uncommitted copy +
manifest); implementing a read-only consistency checker; running that checker;
reporting results, risks, and the next required authorization.

**Explicitly not authorized by this phase:** commits, pushes, merges, rebases,
PR creation, branch deletion, worktree removal, file deletion, archiving/deletion of
legacy copies, any change to `main` or `origin/main`, any action under §182, and
any claim that Phases 5–6 are complete.

**Preconditions met:** backup created at
`C:/Users/metta/Desktop/APEX_phase0_backup_20261223c/` (bundle, uncommitted copy,
`MANIFEST.txt`); no existing file was overwritten; all original governance/status
files retained.

## 3. Open approval items (owner decisions, not inferred)

| ID | Decision needed | Why it matters | State |
|---|---|---|---|
| A-01 | A6 option A, B, or other | Changes promotion security; no code until chosen | OPEN |
| A-02 | Commit/push the uncommitted pagination work | Work is unverified and at risk of being lost | OPEN |
| A-03 | Integrate `origin/main` (2 commits) into `main` | `main` is behind; documents disagree | OPEN |
| A-04 | Archive legacy copies (not delete) after independent verification | Consolidation without loss | OPEN |

## 4. Phase boundary

This authorization covers Phases 0–4 only. Phase 5 (independent verification audit)
and Phase 6 (definitive handoff) require a separate explicit approval. Running the
checker is part of Phase 4; the checker's PASS is a self-check, not an independent
audit.

## 5. Record of action

- 2026-12-23: backup created and manifest written; no repository file modified or
  deleted; `governance/` records added additively; checker to be added and run.
- No commit, push, merge, PR, deletion, or overwrite occurred in this phase.