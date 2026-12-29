# EP-0001 cost-sensitivity evidence — provenance and known limitations

> **Reconciliation 2026-12-28:** the verified/authoritative set for the EP-0001
> cost-sensitivity verdict is `reports/economic_sensitivity_final/` (both presets
> COMPLETED, 0 admissible, NEGATIVE; bundles consistent; acceptance re-derivation
> identical). `reports/economic_sensitivity/` is a staging copy with a stale
> zero-cost bundle and an uncommitted 23:09:08Z manifest whose candidate metrics
> are identical. See
> `reports/economic_sensitivity_final/RECONCILIATION_20261228.md`.

Canonical set: `reports/economic_sensitivity/`.

## What each artifact is

| Artifact | Provenance |
|---|---|
| `zero_cost/SENS-zero_cost/manifest.json`, `high_cost/SENS-high_cost/manifest.json` | Produced by the runner after commit `e78035d` (PBO scored against the full strategy set). All six candidates have PBO evaluated with 6 combinations; fold sharpes are identical to the pre-fix manifests. |
| `*/acceptance.json` | Re-derived with the current evaluator (commit `9a0290b`, fixed PBO max-gate) by `scripts/regenerate_acceptance.py` from the manifests and the frozen variant pre-registrations. Tallies: zero_cost 20 passed / 45 failed / 0 not-evaluable; high_cost 17 / 48 / 0. All six PBO checks PASS (0.1667 and 0.0000 <= 0.5). |
| `summary.json`, `SENSITIVITY.md` | Regenerated with the current summarizer (commit `c57d378`) via `--summary-only`. Separates flat/no-trade books from admissible and active candidates and discloses when the top net return is flat. |
| `variants/*.json` | Frozen per-preset cost variants derived from `proof/prereg/APEX-EP-0001.json` (which records `"synthetic": false`). |

## Provenance

Both canonical manifests were produced after `6b6ae99`, so their `limitations`
text is provenance-derived and matches the pre-registration
(`data.synthetic = false`). The zero_cost manifest was re-run with the current
code and promoted after the earlier high_cost-only run.

The superseded pre-`6b6ae99` zero_cost manifest (hard-coded "Synthetic" text,
identical metrics) is preserved at
`reports/_archive/20261228/zero_cost_pre-6b6ae99/` for audit.

## Reproduction / re-derivation

```bash
# re-derive acceptance from completed manifests with the current gate
python3 scripts/regenerate_acceptance.py --out reports/economic_sensitivity

# re-render summary.json + SENSITIVITY.md from the manifests (no execution)
python3 scripts/run_cost_sensitivity.py --out reports/economic_sensitivity --summary-only
```

Both fail closed: a missing/incomplete manifest or a fingerprint mismatch exits
non-zero and writes no acceptance file (`tests/test_regenerate_acceptance.py`).