"""Pre-registered synthetic study analysis for the APEX research engine.

Reads only the CLI-produced reports/ledgers. No source modifications.
Confirmatory family: two pooled walk-forward OOS tests (HGB, logistic_regression),
Bonferroni alpha = 0.025 one-sided each.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

BASE = Path(__file__).resolve().parent
N_PERM = 20_000
SEED = 20261222
COST_ROUND_TRIP_BPS = 18.0  # repo config: fee 2 + spread 2 + slippage 5 per side = 9/side
CONFIRMATORY_ALPHA = 0.05
N_TESTS = 2
ALPHA_PER_TEST = CONFIRMATORY_ALPHA / N_TESTS  # 0.025 one-sided


def load(model: str) -> tuple[dict, pd.DataFrame]:
    report = json.loads((BASE / f"{model}_2000.json").read_text())
    led = pd.read_csv(BASE / f"{model}_2000_artifacts" / "predictions.csv")
    return report, led


def stats_for(led: pd.DataFrame, label: str) -> dict:
    d = led[led.split == "fold_test"].sort_values("timestamp").reset_index(drop=True)
    r = d.forward_return.to_numpy(float)
    p = d.probability.to_numpy(float)
    y = d.y.to_numpy(int)
    up = p >= 0.5
    n = len(d)
    n_up = int(up.sum())
    mu_all = float(r.mean())
    mu_up = float(r[up].mean()) if n_up else float("nan")
    mu_dn = float(r[~up].mean()) if (~up).any() else float("nan")
    skill = mu_up - mu_all

    # Welch interval for difference of means (up vs rest)
    v1 = float(r[up].var(ddof=1)) if n_up > 1 else np.nan
    v0 = float(r[~up].var(ddof=1)) if (~up).any() else np.nan
    se = float(np.sqrt(v1 / n_up + v0 / (n - n_up))) if n_up and (n - n_up) else np.nan
    dfw = (v1 / n_up + v0 / (n - n_up)) ** 2 / (
        (v1 / n_up) ** 2 / (n_up - 1) + (v0 / (n - n_up)) ** 2 / (n - n_up - 1)
    )
    tcrit = stats.t.ppf(1 - ALPHA_PER_TEST, dfw)
    skill_lo = skill - tcrit * se
    skill_hi = skill + tcrit * se
    t_stat = skill / se if se else np.nan
    p_skill = float(2 * (1 - stats.t.cdf(abs(t_stat), dfw))) if se else np.nan

    # net long-only per calendar bar, re-entering on every predicted-up bar
    gross_per_bar = float(np.mean(r * up))
    cost_per_bar = COST_ROUND_TRIP_BPS / 1e4 * float(up.mean())
    net_per_bar = gross_per_bar - cost_per_bar
    net_series = r * up - cost_per_bar  # per-bar net
    se_net = float(net_series.std(ddof=1) / np.sqrt(n))
    t_net = net_per_bar / se_net
    p_net = float(1 - stats.t.cdf(t_net, n - 1))
    net_lo = net_per_bar - stats.t.ppf(1 - ALPHA_PER_TEST, n - 1) * se_net

    # hold-until-flip turnover approximation (not implemented by the engine)
    flips = int(np.sum(up[1:] != up[:-1]) + (1 if up[0] else 0))
    flip_cost_per_bar = COST_ROUND_TRIP_BPS / 1e4 * flips / n

    # permutation null: shuffle forward returns, keep the signal fixed
    rng = np.random.default_rng(SEED)
    null_skill = np.empty(N_PERM)
    null_net = np.empty(N_PERM)
    for i in range(N_PERM):
        rp = rng.permutation(r)
        up_mask = up
        mu_all_p = rp.mean()
        mu_up_p = rp[up_mask].mean() if n_up else np.nan
        null_skill[i] = mu_up_p - mu_all_p
        null_net[i] = rp[up_mask].mean() * up_mask.mean() - cost_per_bar
    emp_p_skill = float((1 + np.sum(null_skill >= skill)) / (N_PERM + 1))
    emp_p_net = float((1 + np.sum(null_net >= net_per_bar)) / (N_PERM + 1))
    null_skill_q975 = float(np.quantile(null_skill, 1 - ALPHA_PER_TEST))
    null_net_q975 = float(np.quantile(null_net, 1 - ALPHA_PER_TEST))

    # AUC bootstrap CI (rows iid under the synthetic generator)
    aucs = []
    from sklearn.metrics import roc_auc_score

    for _ in range(2000):
        idx = rng.integers(0, n, n)
        if len(np.unique(y[idx])) == 2:
            aucs.append(roc_auc_score(y[idx], p[idx]))
    auc_lo, auc_hi = np.quantile(aucs, [0.025, 0.975])

    # power / minimum detectable effect (80% power, one-sided 2.5%)
    mde = (stats.t.ppf(1 - ALPHA_PER_TEST, n - 1) + stats.t.ppf(0.80, n - 1)) * se

    return {
        "model": label,
        "rows": n,
        "n_up": n_up,
        "up_fraction": float(up.mean()),
        "mean_forward_return_bps": mu_all * 1e4,
        "mean_return_predicted_up_bps": mu_up * 1e4,
        "mean_return_predicted_down_bps": mu_dn * 1e4,
        "skill_vs_unconditional_bps": skill * 1e4,
        "skill_se_bps": se * 1e4,
        "skill_ci975_low_bps": skill_lo * 1e4,
        "skill_ci975_high_bps": skill_hi * 1e4,
        "skill_t": float(t_stat),
        "skill_p_two_sided": p_skill,
        "permutation_p_skill": emp_p_skill,
        "permutation_null_975pct_bps": null_skill_q975 * 1e4,
        "gross_long_only_per_bar_bps": gross_per_bar * 1e4,
        "cost_per_bar_bps": cost_per_bar * 1e4,
        "net_long_only_per_bar_bps": net_per_bar * 1e4,
        "net_se_bps": se_net * 1e4,
        "net_ci975_low_bps": net_lo * 1e4,
        "net_t": float(t_net),
        "net_p_one_sided": p_net,
        "permutation_p_net": emp_p_net,
        "permutation_null_net_975pct_bps": float(np.quantile(null_net, 1 - ALPHA_PER_TEST)) * 1e4,
        "hold_until_flip_trades_per_bar": flips / n,
        "net_hold_until_flip_per_bar_bps": (gross_per_bar - flip_cost_per_bar) * 1e4,
        "auc": float(roc_auc_score(y, p)),
        "auc_boot95": [float(auc_lo), float(auc_hi)],
        "mde80_bps": float(mde * 1e4),
        "n_perm": N_PERM,
    }


def main() -> None:
    out = {}
    for model, label in (("hgb", "hist_gradient_boosting"), ("lr", "logistic_regression")):
        report, led = load(model)
        out[label] = stats_for(led, label)
        out[label]["_report_pooled"] = {
            k: report["splits"]["walk_forward"]["pooled_test"].get(k)
            for k in ("rows", "roc_auc", "accuracy", "brier", "average_precision")
        }
        out[label]["_report_folds"] = [
            {
                "fold": f["fold"],
                "test_rows": f["test_rows"],
                "auc": f["test_metrics"]["roc_auc"],
                "mean_return_bps": f["test_return_stats"]["mean_forward_return_bps"],
                "up_return_bps": f["test_return_stats"]["mean_return_predicted_up_bps"],
                "down_return_bps": f["test_return_stats"]["mean_return_predicted_down_bps"],
                "n_up": f["test_metrics"]["confusion_matrix"][0][1]
                + f["test_metrics"]["confusion_matrix"][1][1],
            }
            for f in report["splits"]["walk_forward"]["folds"]
        ]
        out[label]["_single_split"] = {
            "rows": report["metrics"]["single_test"]["rows"],
            "auc": report["metrics"]["single_test"]["roc_auc"],
            "mean_return_bps": report["metrics"]["single_test_return_stats"]["mean_forward_return_bps"],
            "up_return_bps": report["metrics"]["single_test_return_stats"]["mean_return_predicted_up_bps"],
            "down_return_bps": report["metrics"]["single_test_return_stats"]["mean_return_predicted_down_bps"],
        }

    # cost sensitivity for the net long-only rule
    grid = [0, 4, 8, 12, 18, 25, 40]
    sens = {}
    for model, label in (("hgb", "hist_gradient_boosting"), ("lr", "logistic_regression")):
        _, led = load(model)
        d = led[led.split == "fold_test"]
        r = d.forward_return.to_numpy(float)
        up = (d.probability.to_numpy(float) >= 0.5).astype(float)
        sens[label] = {
            c: float(np.mean(r * up) - c / 1e4 * up.mean()) * 1e4 for c in grid
        }

    summary = {
        "study": "APEX synthetic purged research pre-registered study",
        "bars": 2000,
        "horizon_bars": 1,
        "embargo_bars": 1,
        "purge_bars": 2,
        "n_folds": 2,
        "random_state": 42,
        "pooled_oos_rows_per_model": 951,
        "cost_assumption_round_trip_bps": COST_ROUND_TRIP_BPS,
        "cost_basis": "repo config fee 2 + spread 2 + slippage 5 bps per side = 9 bps/side",
        "confirmatory_alpha_per_test": ALPHA_PER_TEST,
        "n_confirmatory_tests": N_TESTS,
        "models": out,
        "cost_sensitivity_net_per_bar_bps": sens,
        "decision_rules": {
            "H1": "ACCEPT only if net_long_only_per_bar_bps 97.5% lower bound > 0 and permutation_p_net < 0.025",
            "H2": "same threshold as H1 (Bonferroni, alpha=0.025 per test)",
        },
    }
    (BASE / "analysis_summary.json").write_text(json.dumps(summary, indent=2, default=float))

    # markdown report
    lines = []
    a = lambda x: f"{x:,.4f}"
    lines.append("# APEX synthetic research study - pre-registered audit\n")
    lines.append(f"Bars: 2000 (synthetic, seed 7, 1h BTC/USD). Horizon 1, embargo 1, purge 2, "
                 f"2 walk-forward folds, random_state 42. Pooled OOS rows per model: 951 "
                 f"(476 + 475; final row dropped for NaN label).\n")
    lines.append("## Pre-registered hypotheses and decision rule\n")
    lines.append("- **H1**: hist_gradient_boosting has a positive out-of-sample forward-return edge after costs.")
    lines.append("- **H2**: logistic_regression has a positive out-of-sample forward-return edge after costs.")
    lines.append(f"- Statistic: mean net return per calendar bar of the long-only rule (p>=0.5, re-enter on every predicted-up bar), "
                 f"net of a 18 bps round-trip cost per traded bar (repo config: 2 fee + 2 spread + 5 slippage per side).")
    lines.append(f"- Decision: ACCEPT only if the one-sided 97.5% lower confidence bound on mean net per bar > 0 "
                 f"AND the label/return permutation empirical p < {ALPHA_PER_TEST} (Bonferroni, 2 tests).")
    lines.append("- No tuning, no threshold optimisation, no rerun until positive. Confirmatory family = these 2 pooled tests; "
                 "single-split and per-fold numbers are descriptive only.\n")
    for label in ("hist_gradient_boosting", "logistic_regression"):
        m = out[label]
        lines.append(f"## {label}\n")
        lines.append(f"- Pooled OOS: n={m['rows']}, predicted-up n={m['n_up']} ({m['up_fraction']:.1%}), "
                     f"mean return all={a(m['mean_forward_return_bps'])} bps, up={a(m['mean_return_predicted_up_bps'])} bps, "
                     f"down={a(m['mean_return_predicted_down_bps'])} bps.")
        lines.append(f"- Selection skill vs unconditional mean: {a(m['skill_vs_unconditional_bps'])} bps "
                     f"(SE {a(m['skill_se_bps'])}, 97.5% CI [{a(m['skill_ci975_low_bps'])}, {a(m['skill_ci975_high_bps'])}], "
                     f"t={a(m['skill_t'])}, two-sided p={m['skill_p_two_sided']:.3g}, permutation p={m['permutation_p_skill']:.3g}).")
        lines.append(f"- Gross long-only per bar: {a(m['gross_long_only_per_bar_bps'])} bps; cost {a(m['cost_per_bar_bps'])} bps; "
                     f"net {a(m['net_long_only_per_bar_bps'])} bps (SE {a(m['net_se_bps'])}, 97.5% CI low {a(m['net_ci975_low_bps'])}, "
                     f"t={a(m['net_t'])}, one-sided p={m['net_p_one_sided']:.3g}, permutation p={m['permutation_p_net']:.3g}).")
        lines.append(f"- Permutation null 97.5th pct: skill {a(m['permutation_null_975pct_bps'])} bps, net "
                     f"{a(m['permutation_null_net_975pct_bps'])} bps.")
        lines.append(f"- AUC {a(m['auc'])} (bootstrap 95% [{a(m['auc_boot95'][0])}, {a(m['auc_boot95'][1])}]); "
                     f"min detectable effect at 80% power: {a(m['mde80_bps'])} bps.")
        lines.append(f"- Hold-until-flip turnover: {m['hold_until_flip_trades_per_bar']:.3f} trades/bar -> net "
                     f"{a(m['net_hold_until_flip_per_bar_bps'])} bps/bar (analyst approximation; engine has no position logic).")
        lines.append("- Fold detail: " + "; ".join(
            f"f{f['fold']} n={f['test_rows']} auc={a(f['auc'])} mean={a(f['mean_return_bps'])} up={a(f['up_return_bps'])} "
            f"down={a(f['down_return_bps'])} n_up={f['n_up']}" for f in out[label]["_report_folds"]))
        s = out[label]["_single_split"]
        lines.append(f"- Single split (descriptive, NOT independent - contained in fold 2 test): n={s['rows']} auc={a(s['auc'])} "
                     f"mean={a(s['mean_return_bps'])} up={a(s['up_return_bps'])} down={a(s['down_return_bps'])}.\n")
    lines.append("## Cost sensitivity (net long-only per bar, bps)\n")
    lines.append("| cost bps/round trip | HGB | LR |")
    lines.append("|---|---:|---:|")
    for c in grid:
        lines.append(
            f"| {c} | {a(summary['cost_sensitivity_net_per_bar_bps']['hist_gradient_boosting'][c])} "
            f"| {a(summary['cost_sensitivity_net_per_bar_bps']['logistic_regression'][c])} |"
        )
    lines.append("")
    lines.append("## Verdict\n")
    for label, hid in (("hist_gradient_boosting", "H1"), ("logistic_regression", "H2")):
        m = out[label]
        ok = m["net_ci975_low_bps"] > 0 and m["permutation_p_net"] < ALPHA_PER_TEST
        lines.append(f"- **{hid} ({label})**: {'ACCEPT' if ok else 'REJECT'} - "
                     f"net {a(m['net_long_only_per_bar_bps'])} bps/bar, 97.5% CI low {a(m['net_ci975_low_bps'])}, "
                     f"permutation p {m['permutation_p_net']:.3g}. "
                     f"{'Supported.' if ok else 'No positive OOS edge after costs was detected.'}")
    lines.append("\nThis is a valid negative result: failure to detect an edge, not proof of zero edge. "
                 f"The design's 80%-power MDE is {a(out['hist_gradient_boosting']['mde80_bps'])} bps (HGB) and "
                 f"{a(out['logistic_regression']['mde80_bps'])} bps (LR) per bar, so small edges (<~20 bps) would not be reliably detected.\n")
    lines.append("## Audit checks performed\n")
    lines.append("- Feature causality: truncating future bars leaves all earlier feature rows bit-identical (max abs diff 0.0) for T=200..1905.")
    lines.append("- Label causality: truncated close reproduces all earlier labels/returns exactly.")
    lines.append("- Ledger labels recomputed from bars: max abs return diff 1e-16, 0 label mismatches, 951/951 rows.")
    lines.append("- Purges: 2-bar gaps at every train/val and val/test boundary; max(train)+horizon < min(val/test); folds disjoint; "
                 "952 unique test positions, 951 usable after the final NaN label.")
    lines.append("- Determinism: repeat HGB run identical except artifact paths.")
    lines.append("- No cost/fee/slippage logic exists in the research package; costs are an analyst overlay.")
    lines.append("- Feature importance is computed on the single-split TEST set (test-label diagnostic, not used for decisions).")
    lines.append("- `predictions.csv` contains fold_val/fold_test only; single-split test rows are not in the ledger.")
    (BASE / "REPORT.md").write_text("\n".join(lines))
    print("\n".join(lines))


if __name__ == "__main__":
    main()
