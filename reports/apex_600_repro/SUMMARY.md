# APEX 600-bar / 2-fold tournament reproduction

- **Status:** `COMPLETED` (rc 0), 27.31s runtime / 32.08s wall.
- **Completed at:** `2026-12-04T21:24:43.383014Z`.
- **Purpose:** bounded reproducibility check of the 2-fold/600-bar tournament path. This is a research diagnostic, not a promotion, capital allocation, or live-trading action.

## Config

- 600 bars, 2 symbols (`BTC/USD`, `ETH/USD`), 1h, seed `20261204`.
- 2 folds, `min_test_bars=100`, `embargo=24`, `bootstrap_n=100`,
  `bootstrap_block=24`, cost stress 2.0, `min_validation_dsr=0.95`,
  `max_pbo=0.5`, `max_drawdown=-0.2`, `min_fold_sharpe=-0.5`,
  `allow_paper_trading=False`, `approve_for_review=False`.
- The manifest also records `min_folds=3`; this run used 2 folds. It is a
  reproducibility check, not a min-folds-3 promotion.

## Data audit

- 600 bars per symbol, 1200 total; 0 duplicate keys, 0 gaps; fingerprint
  `sha256:75c17606b5cd096eb44d4044e1410568a876d6270a0fc8981a7272f5aeda7293`.
- Folds contiguous, ordered, non-overlapping, purged by 24 bars:
  fold 1 `[200,400)` with train_end `176`; fold 2 `[400,600)` with
  train_end `376`.

## Result

- Coverage rejections: none.
- Candidates: 6/6 `REJECTED`.
- Fold 1: selection `V-001-03`, test Sharpe `1.5159` (baseline `0.4955`),
  total return `0.02175`, 8 trades.
- Fold 2: selection `V-001-02`, test Sharpe `0.9305` (baseline `1.2696`),
  total return `0.00971`, 10 trades.
- Fold results: `evidence/fold_results.jsonl`; candidate metrics:
  `evidence/candidate_metrics.jsonl`.

## Interpretation

The earlier 90s kill is **not reproduced** with this configuration; it may
have been a different configuration or resource contention. The pipeline
completes and rejects all candidates in 27.31s. This is a negative/positive
reproducibility result, not evidence of a tradable edge.

## Manifest

- `manifest.json`: full run manifest, config, data audit, folds, candidates,
  fold results, coverage rejections, limitations.
- `candidates.json`: candidate detail.
- `evidence/`: fold results, coverage rejections, candidate metrics, events.

No live-trading path is exercised; promotion requires explicit owner approval.