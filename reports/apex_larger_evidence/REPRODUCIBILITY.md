# Larger 6-fold reproducibility — 2026-12-04

Configuration: 5000 bars, `BTC/USD` / `ETH/USD` / `SOL/USD`, 1h, seed
`20261204`, 6 folds, `min_test_bars=400`, embargo 24, bootstrap 200 draws /
block 24, cost stress multiplier 2.0.

Both runs completed with `status=COMPLETED`, data audit passed, no coverage
rejections, six fold results, and six candidates.  All six candidates are
`REJECTED` in both runs; no candidate was promoted.

## Comparison result

`comparison.json` reports:

- `equal: true` after removing cycle-specific metadata
- `raw_equal: false` with 18 raw differences
- `normalised_differences: 0`
- equal baseline fingerprint `11de544955ee97d478f163608ac55769aa539f5046f1a87489f1a20aa4b51818`
- equal fold results and equal candidate summaries

The 18 raw differences are all execution metadata:

- `baseline_fold_records[0-5]/run_id`
- `candidates[0-5]/registry_run_id`
- `completed_at`, `started_at`, `cycle_id`
- `config/cycle_id`, `config/output_dir`, `config/registry_path`

No substantive metric, fold selection, return series, Sharpe, gate value, or
lifecycle differs between the runs.

## Reproduction and regression

```bash
python3 reports/run_larger_experiment.py --compare-only
python3 -m pytest -q tests/test_larger_reproducibility.py
```

`tests/test_larger_reproducibility.py` asserts the full manifests are equal
after metadata normalization, that the raw differences are exactly the volatile
metadata, and that substantive values are preserved by the normalizer.