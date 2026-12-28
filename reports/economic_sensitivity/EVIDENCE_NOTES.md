# EP-0001 cost-sensitivity evidence — provenance and known limitations

Canonical set: `reports/economic_sensitivity/`.

## What each artifact is

| Artifact | Provenance |
|---|---|
| `zero_cost/SENS-zero_cost/manifest.json`, `high_cost/SENS-high_cost/manifest.json` | Produced by the runner after commit `e78035d` (PBO scored against the full strategy set). All six candidates have PBO evaluated with 6 combinations; fold sharpes are identical to the pre-fix manifests. |
| `*/acceptance.json` | Re-derived with the current evaluator (commit `9a0290b`, fixed PBO max-gate) by `scripts/regenerate_acceptance.py` from the manifests and the frozen variant pre-registrations. Tallies: zero_cost 20 passed / 45 failed / 0 not-evaluable; high_cost 17 / 48 / 0. All six PBO checks PASS (0.1667 and 0.0000 <= 0.5). |
| `summary.json`, `SENSITIVITY.md` | Regenerated with the current summarizer (commit `c57d378`) via `--summary-only`. Separates flat/no-trade books from admissible and active candidates and discloses when the top net return is flat. |
| `variants/*.json` | Frozen per-preset cost variants derived from `proof/prereg/APEX-EP-0001.json` (which records `"synthetic": false`). |

## Provenance by preset (mixed; disclosed per file)

| Preset | Manifest completed_at | Provenance text | `config.synthetic` | PBO |
|---|---|---|---|---|
| `zero_cost` | 2026-12-28T21:14:10Z | pre-fix "Synthetic/public 1-hour data…" (predates `6b6ae99`) | absent | full-set, all 6 evaluated (0.1667) |
| `high_cost` | 2026-12-28T22:45:14Z | post-fix "Local 1-hour market panel…" (`6b6ae99`) | `false` | full-set, all 6 evaluated (0.0000) |

Both manifests are post-`e78035d` (PBO against the full strategy set) and carry
identical fold sharpes. `zero_cost` is being re-run into `reports/economic_sensitivity_zc/`
with the current code to refresh its text; if that run completes, its directory
replaces the staged one and acceptance/summary are re-derived. If the runtime
reaps it, the existing zero_cost manifest stands and this table remains accurate.

## Known limitation (disclosed, not hidden)

For the pre-fix zero_cost manifest, the `limitations` string says
"Synthetic/public 1-hour data…" while the frozen pre-registration records
`data.synthetic = false`, so that string is inaccurate.

- Scope: text only. No metric, verdict, gate result, or fingerprint depends on it.
- The code fix is verified by `tests/test_tournament_pbo.py::
  test_run_cycle_data_limitation_tracks_provenance` (both flags), which fails on
  the old hard-coded text.
- Background reaping is intermittent: the full two-preset sweep completed, but
  earlier single-run attempts were reaped with a `RUNNING` manifest and no
  process. See `reports/_archive/20261228/README.md`.

Until the zero_cost re-run completes, treat the pre-fix wording as such and the
pre-registration (`data.synthetic=false`) as authoritative.

## Reproduction / re-derivation

```bash
# re-derive acceptance from completed manifests with the current gate
python3 scripts/regenerate_acceptance.py --out reports/economic_sensitivity

# re-render summary.json + SENSITIVITY.md from the manifests (no execution)
python3 scripts/run_cost_sensitivity.py --out reports/economic_sensitivity --summary-only
```

Both fail closed: a missing/incomplete manifest or a fingerprint mismatch exits
non-zero and writes no acceptance file (`tests/test_regenerate_acceptance.py`).