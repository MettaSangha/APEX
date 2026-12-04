# APEX 1996 Sharpe anomaly — evidence and resolution

Date: 2026-12-04 (UTC)
Scope: 2 symbols (`BTC/USD`, `ETH/USD`), 900 synthetic 1-hour bars, seed
`20261204`, 2 folds, the APEX default cost model, and the legacy pre-registered
fold grid `[[200, 800], [800, 900]]`.

## Bottom line

FACT: The historical `19.957602763264717` figure is the **equal-weight baseline
(V-BASELINE) fold 2**, not a candidate.  It is the 100-bar final fold of the
legacy grid.  The current corrected pipeline reproduces it as
`19.957692436830026`; the difference is `8.967355e-05`.

FACT: No candidate is promoted.  All six candidates are `REJECTED` in both the
historical and current runs, including C-001 (`20/60`-family walk-forward).
The 19.96 baseline figure never enters the candidate ranking.

FACT: The same final fold on the default balanced 2-fold grid (`200–550`,
`550–900`) has a baseline Sharpe of `8.48673449660157`, not 19.96.  The anomaly
is fold-grid dependent: it is a short-window estimate, not a universal pipeline
defect.

FACT: The current return derivation emits `N-1` returns for an `N`-bar window
(99 returns for the 100-bar final fold).  The old and current baseline return
arrays for that fold have 99 values each and a maximum absolute difference of
`6.341312407398547e-07`; the Sharpe difference is `8.967355e-05`.  The 19.96
figure is therefore not a leading-zero/N-vs-N−1 artifact.

## Historical versus current reproduction

| Quantity | Historical (`tmp_repro_oldgrid`) | Current (`reports/apex_1996_evidence`) | Delta |
|---|---:|---:|---:|
| Baseline fold 2 Sharpe | 19.957602763264717 | 19.957692436830026 | 8.967355e-05 |
| Baseline fold 2 net total | 0.19365263676330935 | 0.1936534008365267 | 7.640732e-07 |
| Baseline fold 2 max drawdown | -0.04004618506254143 | -0.04004618506254143 | 0 |
| Candidate fold 2 Sharpe (V-001-01) | 16.750738153899377 | 16.750833731856716 | 9.5578e-05 |
| C-001 fold Sharpes | [2.8413403181790855, 16.750738153899377] | [2.841384920680229, 16.750833731856716] | max 9.5578e-05 |
| C-001 pooled Sharpe | 5.008198409102134 | 5.008250382300616 | 5.1973e-05 |
| C-001 pooled total | 0.36315037378883086 | 0.36315511342479034 | 4.7396e-06 |
| C-001 max drawdown | -0.23750555279467345 | -0.23750482895067015 | 7.2384e-07 |

The historical default 2-fold run (`tmp_repro_verify1996`) gives C-001 pooled
Sharpe `5.7871587065987224`; the current default 2-fold run gives
`5.787271714713718` (delta `1.130e-04`).  The historical default baseline
fold 2 Sharpe is `8.486711915360655`; current is `8.48673449660157`.

## Why 19.96 is high

FACT: The final fold is 100 bars with 99 returns, 4 baseline trades, net total
return `0.1936534`, and maximum drawdown `-0.0400462`.

FACT: A block-bootstrap of the current 99 net baseline returns
(`n_boot=2000`, `block=24`, seed `20261204`, 8760 periods/year) gives:

- Sharpe `20.00787611136958`
- 95% CI `[6.440120372787992, 36.369862959264786]`
- `p(Sharpe > 0) = 1.0`

INFERENCE: The point estimate is genuinely high for this short, low-volatility
window, but the confidence interval is wide.  The estimate is driven by a small
number of returns and a low dispersion; it is not stable evidence of a
persistent edge.  The default 350-bar final fold reduces the baseline Sharpe to
`8.4867`, confirming the short-window sensitivity.

FACT: The candidate fold 2 Sharpe is `16.750833731856716`, below the baseline's
`19.957692436830026`.  The candidate's own gates reject it: DSR `0.2121` (limit
`0.95`), PBO `1.0` (limit `0.50`), parameter sensitivity `2.5241` (limit
`0.75`), and a minimum fold Sharpe of `1.4639` (limit `-0.50` is passed, but
the adversarial challenge fails on sensitivity).  The candidate is not
promoted and is not the source of the 19.96.

## Interpretation

FACT: The 19.96 is a real output of the corrected pipeline for the exact legacy
configuration.  It is not a missing-fold, alignment, or return-length error.
It is a short-sample statistic on the baseline, and the fold grid makes it look
larger than the same strategy on a longer final fold.

INFERENCE: The original claim should be reported as "baseline fold 2 Sharpe
19.96 on the 100-bar legacy final fold", not as a candidate or strategy edge.
The reproducible corrected value is 19.957692; the historical value is
19.957603.  The residual ~9e-05 difference is panel/backtest drift between the
historical and current code paths, far below the short-window uncertainty.

## Validation gates and lifecycle

Both current runs:

- data audit: `passed`
- fold coverage: complete for every candidate (no `coverage_rejections`)
- C-001 through C-006: `REJECTED`
- rejection reason: `Independent validation failed: statistical significance/DSR/PBO; risk limits; adversarial challenge`
- no `PAPER_TRADING`, `APPROVED_FOR_REVIEW`, or `CONDITIONALLY_ACCEPTED` lifecycle

The historical manifests also show all six candidates `REJECTED`.  The historical
manifest `completed_at` is the interactive date-prompt string from the old shell
`date` call; the current manifests use timezone-aware UTC ISO-8601 timestamps.
This is evidence for the timestamp-finalization fix, not a research result.

## Reproduction and evidence

Run:

```bash
python3 run_repro_1996.py
```

The script regenerates:

- `reports/apex_1996_evidence/APEX-1996-OLDGRID/manifest.json`
- `reports/apex_1996_evidence/APEX-1996-DEFAULT-2FOLD/manifest.json`
- `reports/apex_1996_evidence/summary.json`

Historical inputs are preserved under:

- `reports/apex_1996_evidence/historical/oldgrid/`
- `reports/apex_1996_evidence/historical/default_2fold/`

The current manifests include full fold returns, candidate metrics, registry run
IDs, data audits, and fold grids.  The `summary.json` is a compact extract for
quick comparison.