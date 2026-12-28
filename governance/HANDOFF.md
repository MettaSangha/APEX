# HANDOFF — APEX (canonical)

**Status:** Canonical handoff, established 2026-12-23. Legacy handoffs are retained
and not authoritative.
**Template (use for every handoff):**

```
Agent:            <name/role>
Date / time:      <UTC and Haiti>
Scope:            <phases or tasks authorized>
Worktree/branch:  <path> @ <branch> @ <full SHA>
Base:             <base branch/SHA>
Done:             <what changed, file scope>
Verified:         <command → exit → counts/SHA>
Not verified:     <what remains unknown or unrun>
Committed:        <SHA or "no commit">
Published:        <remote/SHA or "none">
Next exact action:<one concrete action + scope + precondition>
Blockers:         <none | description>
Risks:            <material risks>
Files touched:    <paths>
Authorization:    <authorization ID + what it does NOT cover>
```

## Current entry — H-2026-12-23-01 (Phases 0–4)

- **Agent:** Lead (this session).
- **Date/time:** 2026-12-23 ~19:10 Haiti (2026-12-24T00:10Z).
- **Scope:** Phases 0–4 only. No commits, pushes, merges, PRs, deletions, or
  archiving. §182 active and untouched.
- **Worktree/branch:** `C:/Users/metta/Desktop/APEX` @
  `research/net-cost-evaluation` @ `5dae478ea10c543934269aa4746d2ad15c3ae1d3`.
- **Done:** Phase 0 backup at
  `C:/Users/metta/Desktop/APEX_phase0_backup_20261223c/` (all-refs bundle verified,
  469 uncommitted/untracked files copied, `MANIFEST.txt` with hashes and git state).
  Six canonical governance records added under `governance/` (additive; originals intact).
  Read-only checker added. Phase 4 conflict resolution recorded in `STATE.md` §6 and
  `LEDGER.md` §1.
- **Verified:** backup bundle verify = "complete history"; backup manifest written;
  git state matches `STATE.md` §1 at time of writing (to be re-checked by the
  checker). Checker result: see §below / `LEDGER.md` E-004.
- **Not verified:** no test suite was run in Phases 0–4; the uncommitted pagination
  change is unverified; S182/E1/Muse lineage not reviewed; legacy copies not
  content-audited.
- **Committed:** none. **Published:** none.
- **Next exact action:** run `python governance/check_governance.py` from the repo
  root and record the output as `LEDGER.md` E-004 (or append a correction row).
  Then stop and report; Phase 5 requires separate approval.
- **Blockers:** none technical. Owner decisions pending: A-01/A6, A-02 commit/push,
  A-03 origin/main integration, A-04 archive disposition.
- **Risks:** working tree dirty on a feature branch; `main` 2 behind `origin/main`;
  legacy documents contradict each other and remain in place; the pre-existing
  `.git.bak-...` lacks `HEAD`/`refs`, so it is not a recovery path on its own.
- **Files touched:** `governance/GOVERNANCE.md`, `STATE.md`, `DECISIONS.md`,
  `AUTHORIZATIONS.md`, `LEDGER.md`, `HANDOFF.md`, `check_governance.py` (plus backup
  outside the repo). No existing repository file modified.
- **Authorization:** 2026-12-23 Phases 0–4. Does not cover Phase 5–6, commits,
  pushes, merges, deletions, or §182 actions.

## Checker result (fill after run)

```
<paste output; record exit code and timestamp>
```

If the checker reports FAIL, do not treat the governance system as consistent;
append a correction row and state the gap in the next handoff.