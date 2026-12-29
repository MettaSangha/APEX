# Archived evidence runs (2026-12-28)

Superseded or incomplete runs, kept explicit rather than deleted.

| Directory | Why archived |
|---|---|
| `economic_sensitivity_pre-fix/` | Pre-fix: PBO computed incrementally (C-001/C-002 "not evaluable: fewer than 3 strategies" in a 6-strategy study) and the PBO acceptance gate inverted (0.667 passed, 0.0 failed). Superseded by the canonical `reports/economic_sensitivity/`. |
| `economic_sensitivity_pbofix-run/` | Post-PBO-fix but pre-acceptance-fix: full-set PBO values are correct, but the inverted gate still mis-marked the 0.0 PBO checks. Its manifests are the basis of the canonical set; its acceptance.json was regenerated in place. |
| `economic_sensitivity_20261228b-duplicate/` | Duplicate of the same sweep; not canonical. |
| `econ_sens_mixed/`, `economic_sensitivity_reaped-partial/` | Interrupted promotion/re-run scratch containing a `RUNNING` manifest and no completed result. Not evidence. |
| `economic_sensitivity_final-reaped/` | Killed mid-run by the runtime reaper (`RUNNING` manifest, no process). Not evidence. The directory `reports/economic_sensitivity_final/` remains in the working tree with open sqlite handles from the reaped process; it is not evidence and is not committed. |

The canonical, post-fix evidence set is `reports/economic_sensitivity/`
(see its `EVIDENCE_NOTES.md` for provenance and the disclosed pre-fix
limitations string).
| `economic_sensitivity_final-completed-duplicate/` | A second full sweep that completed (both presets COMPLETED) but ran before the acceptance/summarizer fixes, so its acceptance.json/summary are stale. Duplicate; canonical is `reports/economic_sensitivity/`. The directory could not be renamed (held lock) and remains at `reports/economic_sensitivity_final/`, untracked and not canonical. |
