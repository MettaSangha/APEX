# APEX synthetic research study - pre-registered audit

Bars: 2000 (synthetic, seed 7, 1h BTC/USD). Horizon 1, embargo 1, purge 2, 2 walk-forward folds, random_state 42. Pooled OOS rows per model: 951 (476 + 475; final row dropped for NaN label).

## Pre-registered hypotheses and decision rule

- **H1**: hist_gradient_boosting has a positive out-of-sample forward-return edge after costs.
- **H2**: logistic_regression has a positive out-of-sample forward-return edge after costs.
- Statistic: mean net return per calendar bar of the long-only rule (p>=0.5, re-enter on every predicted-up bar), net of a 18 bps round-trip cost per traded bar (repo config: 2 fee + 2 spread + 5 slippage per side).
- Decision: ACCEPT only if the one-sided 97.5% lower confidence bound on mean net per bar > 0 AND the label/return permutation empirical p < 0.025 (Bonferroni, 2 tests).
- No tuning, no threshold optimisation, no rerun until positive. Confirmatory family = these 2 pooled tests; single-split and per-fold numbers are descriptive only.

## hist_gradient_boosting

- Pooled OOS: n=951, predicted-up n=332 (34.9%), mean return all=2.5015 bps, up=5.6662 bps, down=0.8042 bps.
- Selection skill vs unconditional mean: 3.1647 bps (SE 6.9647, 97.5% CI [-10.5102, 16.8395], t=0.4544, two-sided p=0.65, permutation p=0.242).
- Gross long-only per bar: 1.9781 bps; cost 6.2839 bps; net -4.3058 bps (SE 1.9559, 97.5% CI low -8.1442, t=-2.2014, one-sided p=0.986, permutation p=0.242).
- Permutation null 97.5th pct: skill 8.9386 bps, net -2.2901 bps.
- AUC 0.5131 (bootstrap 95% [0.4767, 0.5515]); min detectable effect at 80% power: 19.5323 bps.
- Hold-until-flip turnover: 0.387 trades/bar -> net -4.9872 bps/bar (analyst approximation; engine has no position logic).
- Fold detail: f1 n=476 auc=0.5045 mean=4.3425 up=16.1636 down=0.2236 n_up=123; f2 n=475 auc=0.5170 mean=0.6567 up=-0.5117 down=1.5747 n_up=209
- Single split (descriptive, NOT independent - contained in fold 2 test): n=286 auc=0.5013 mean=4.9365 up=3.7565 down=6.0064.

## logistic_regression

- Pooled OOS: n=951, predicted-up n=135 (14.2%), mean return all=2.5015 bps, up=5.4873 bps, down=2.0076 bps.
- Selection skill vs unconditional mean: 2.9858 bps (SE 9.4947, 97.5% CI [-15.7482, 21.7198], t=0.3145, two-sided p=0.754, permutation p=0.356).
- Gross long-only per bar: 0.7790 bps; cost 2.5552 bps; net -1.7762 bps (SE 1.2449, 97.5% CI low -4.2194, t=-1.4268, one-sided p=0.923, permutation p=0.356).
- Permutation null 97.5th pct: skill 15.8085 bps, net 0.0440 bps.
- AUC 0.5033 (bootstrap 95% [0.4672, 0.5405]); min detectable effect at 80% power: 26.6276 bps.
- Hold-until-flip turnover: 0.166 trades/bar -> net -2.2116 bps/bar (analyst approximation; engine has no position logic).
- Fold detail: f1 n=476 auc=0.4920 mean=4.3425 up=7.7480 down=3.9067 n_up=54; f2 n=475 auc=0.5115 mean=0.6567 up=3.9802 down=-0.0265 n_up=81
- Single split (descriptive, NOT independent - contained in fold 2 test): n=286 auc=0.4483 mean=4.9365 up=-6.2790 down=9.7592.

## Cost sensitivity (net long-only per bar, bps)

| cost bps/round trip | HGB | LR |
|---|---:|---:|
| 0 | 1.9781 | 0.7790 |
| 4 | 0.5817 | 0.2111 |
| 8 | -0.8147 | -0.3567 |
| 12 | -2.2112 | -0.9245 |
| 18 | -4.3058 | -1.7762 |
| 25 | -6.7495 | -2.7699 |
| 40 | -11.9861 | -4.8993 |

## Verdict

- **H1 (hist_gradient_boosting)**: REJECT - net -4.3058 bps/bar, 97.5% CI low -8.1442, permutation p 0.242. No positive OOS edge after costs was detected.
- **H2 (logistic_regression)**: REJECT - net -1.7762 bps/bar, 97.5% CI low -4.2194, permutation p 0.356. No positive OOS edge after costs was detected.

This is a valid negative result: failure to detect an edge, not proof of zero edge. The design's 80%-power MDE is 19.5323 bps (HGB) and 26.6276 bps (LR) per bar, so small edges (<~20 bps) would not be reliably detected.

## Audit checks performed

- Feature causality: truncating future bars leaves all earlier feature rows bit-identical (max abs diff 0.0) for T=200..1905.
- Label causality: truncated close reproduces all earlier labels/returns exactly.
- Ledger labels recomputed from bars: max abs return diff 1e-16, 0 label mismatches, 951/951 rows.
- Purges: 2-bar gaps at every train/val and val/test boundary; max(train)+horizon < min(val/test); folds disjoint; 952 unique test positions, 951 usable after the final NaN label.
- Determinism: repeat HGB run identical except artifact paths.
- No cost/fee/slippage logic exists in the research package; costs are an analyst overlay.
- Feature importance is computed on the single-split TEST set (test-label diagnostic, not used for decisions).
- `predictions.csv` contains fold_val/fold_test only; single-split test rows are not in the ledger.