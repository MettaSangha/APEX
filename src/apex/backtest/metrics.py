"""Risk, performance, and trade statistics used by APEX backtests.

The functions here are deliberately dependency-light (NumPy/Pandas only) so
backtests remain auditable without pulling in a heavier statistics stack.
"""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np
import pandas as pd

TRADING_DAYS_PER_YEAR = 365.25


def periods_per_year(
    timestamps: Sequence[int] | pd.Series | pd.Index,
    override: float | None = None,
) -> float:
    """Infer periods per year from median timestamp spacing (milliseconds)."""
    if override is not None:
        if override <= 0 or not math.isfinite(float(override)):
            raise ValueError("periods_per_year override must be positive and finite")
        return float(override)
    values = pd.Series(list(timestamps), dtype="float64").dropna()
    if values.empty:
        raise ValueError("cannot infer periods_per_year from empty timestamps")
    diffs = np.diff(values.to_numpy(dtype="float64"))
    diffs = diffs[diffs > 0]
    if diffs.size == 0:
        return 365.0 * 24.0 * 60.0
    seconds = float(np.median(diffs)) / 1_000.0
    if seconds <= 0:
        raise ValueError("timestamp spacing must be positive")
    return TRADING_DAYS_PER_YEAR * 24.0 * 60.0 * 60.0 / seconds


def _max_drawdown(equity: pd.Series) -> float:
    if equity.empty:
        return 0.0
    peak = equity.cummax()
    drawdown = equity / peak - 1.0
    return float(drawdown.min())


def _drawdown_duration(equity: pd.Series) -> int:
    if equity.empty:
        return 0
    peak = equity.cummax()
    underwater = equity < peak
    longest = 0
    current = 0
    for flag in underwater.to_numpy(dtype=bool):
        if flag:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return int(longest)


def _trade_metrics(trades: pd.DataFrame) -> dict[str, float | int | None]:
    if trades.empty:
        return {
            "trade_count": 0,
            "closed_trade_count": 0,
            "open_trade_count": 0,
            "win_rate": None,
            "avg_trade_pnl": None,
            "expectancy": None,
            "profit_factor": None,
            "total_pnl": 0.0,
            "total_fees": 0.0,
            "total_cost_bps": None,
            "avg_fee": None,
            "avg_cost_bps": None,
        }
    closed = trades[trades["status"] == "closed"] if "status" in trades else trades
    pnl = pd.to_numeric(closed.get("pnl", pd.Series(dtype=float)), errors="coerce").dropna()
    fees = pd.to_numeric(trades.get("fee", pd.Series(dtype=float)), errors="coerce").fillna(0.0)
    cost_bps = pd.to_numeric(trades.get("cost_bps", pd.Series(dtype=float)), errors="coerce").dropna()
    wins = float((pnl > 0).sum()) if len(pnl) else 0.0
    losses = float((pnl < 0).sum()) if len(pnl) else 0.0
    gross_profit = float(pnl[pnl > 0].sum()) if len(pnl) else 0.0
    gross_loss = float(-pnl[pnl < 0].sum()) if len(pnl) else 0.0
    return {
        "trade_count": int(len(trades)),
        "closed_trade_count": int(len(pnl)),
        "open_trade_count": int(len(trades) - len(pnl)),
        "win_rate": wins / len(pnl) if len(pnl) else None,
        "avg_trade_pnl": float(pnl.mean()) if len(pnl) else None,
        "expectancy": float(pnl.mean()) if len(pnl) else None,
        "profit_factor": gross_profit / gross_loss if gross_loss > 0 else None,
        "total_pnl": float(pnl.sum()) if len(pnl) else 0.0,
        "total_fees": float(fees.sum()),
        "total_cost_bps": float(cost_bps.mean()) if len(cost_bps) else None,
        "avg_fee": float(fees.mean()) if len(fees) else None,
        "avg_cost_bps": float(cost_bps.mean()) if len(cost_bps) else None,
    }


def risk_report(
    *,
    equity: pd.Series,
    trades: pd.DataFrame,
    periods_per_year: float,
    initial_equity: float,
    exposure: Sequence[float] | None = None,
    benchmark_equity: pd.Series | None = None,
) -> dict[str, object]:
    """Compute performance, risk, trade, and benchmark statistics."""
    if periods_per_year <= 0 or not math.isfinite(periods_per_year):
        raise ValueError("periods_per_year must be positive and finite")
    if initial_equity <= 0:
        raise ValueError("initial_equity must be positive")

    eq = pd.Series(equity).astype(float).copy()
    if not eq.index.is_unique:
        eq = pd.Series(eq.to_numpy(), index=pd.RangeIndex(len(eq)))
    eq = eq.replace([np.inf, -np.inf], np.nan).dropna()
    if len(eq) == 0:
        raise ValueError("equity series is empty")
    if float(eq.iloc[0]) <= 0:
        raise ValueError("equity must remain strictly positive")

    returns = eq.pct_change(fill_method=None).dropna()
    if len(returns) == 0:
        returns = pd.Series(dtype=float)
    total_return = float(eq.iloc[-1] / initial_equity - 1.0)
    years = max(len(returns) / periods_per_year, 1e-12)
    compounded = (float(eq.iloc[-1]) / initial_equity) ** (1.0 / years) - 1.0
    mean_return = float(returns.mean()) if len(returns) else 0.0
    std_return = float(returns.std(ddof=1)) if len(returns) > 1 else 0.0
    annualized_vol = std_return * math.sqrt(periods_per_year) if std_return > 0 else 0.0
    sharpe = mean_return / std_return * math.sqrt(periods_per_year) if std_return > 0 else 0.0
    downside = returns[returns < 0]
    downside_std = float(downside.std(ddof=1)) if len(downside) > 1 else 0.0
    sortino = (
        mean_return / downside_std * math.sqrt(periods_per_year)
        if downside_std > 0
        else 0.0
    )
    max_dd = _max_drawdown(eq)
    dd_duration = _drawdown_duration(eq)
    calmar = compounded / abs(max_dd) if max_dd < 0 else None
    var_95 = float(-returns.quantile(0.05)) if len(returns) else 0.0
    cvar_95 = float(-returns[returns <= returns.quantile(0.05)].mean()) if len(returns) else 0.0

    expo = np.asarray(exposure, dtype=float) if exposure is not None else np.zeros(len(eq))
    if expo.size != len(eq):
        expo = np.resize(exo, len(eq))
    exposure_values = expo[np.isfinite(expo)]

    result: dict[str, object] = {
        "initial_equity": float(initial_equity),
        "final_equity": float(eq.iloc[-1]),
        "total_return": total_return,
        "annualized_return": float(compounded),
        "years": float(years),
        "bars": int(len(eq)),
        "periods_per_year": float(periods_per_year),
        "volatility_annualized": float(annualized_vol),
        "sharpe": float(sharpe),
        "sortino": float(sortino),
        "max_drawdown": float(max_dd),
        "drawdown_duration_bars": int(dd_duration),
        "calmar": float(calmar) if calmar is not None else None,
        "var_95_daily": float(var_95),
        "cvar_95_daily": float(cvar_95),
        "skewness": float(returns.skew()) if len(returns) > 2 else 0.0,
        "kurtosis": float(returns.kurt()) if len(returns) > 3 else 0.0,
        "mean_exposure": float(np.mean(np.abs(exposure_values))) if exposure_values.size else 0.0,
        "max_exposure": float(np.max(np.abs(exposure_values))) if exposure_values.size else 0.0,
        "return_stderr": float(std_return / math.sqrt(len(returns))) if len(returns) > 1 else None,
        "sharpe_stderr": float(
            math.sqrt((1.0 + 0.5 * sharpe * sharpe) / max(len(returns) - 1, 1))
        )
        if len(returns) > 1
        else None,
    }
    result.update(_trade_metrics(trades))

    if benchmark_equity is not None:
        bench = pd.Series(benchmark_equity).astype(float)
        if len(bench) == len(eq) and not bench.index.equals(eq.index):
            bench = pd.Series(bench.to_numpy(), index=eq.index)
        bench = bench.replace([np.inf, -np.inf], np.nan).dropna()
        if len(bench) == len(eq):
            bench_ret = bench.pct_change(fill_method=None).dropna()
            strat_ret = returns.reindex(bench.index).dropna()
            aligned = pd.concat(
                [strat_ret.rename("strategy"), bench_ret.rename("benchmark")],
                axis=1,
                join="inner",
            ).dropna()
            if len(aligned) > 1:
                diff = aligned["strategy"] - aligned["benchmark"]
                te = float(diff.std(ddof=1) * math.sqrt(periods_per_year))
                ir = float(diff.mean() / diff.std(ddof=1) * math.sqrt(periods_per_year)) if diff.std(ddof=1) > 0 else None
                result["benchmark_total_return"] = float(bench.iloc[-1] / eq.iloc[0] - 1.0)
                result["benchmark_sharpe"] = float(
                    aligned["benchmark"].mean()
                    / aligned["benchmark"].std(ddof=1)
                    * math.sqrt(periods_per_year)
                ) if aligned["benchmark"].std(ddof=1) > 0 else 0.0
                result["tracking_error"] = te
                result["information_ratio"] = ir
                result["excess_return"] = float(
                    (eq.iloc[-1] / eq.iloc[0] - 1.0) - (bench.iloc[-1] / eq.iloc[0] - 1.0)
                )
            else:
                result["benchmark_total_return"] = float(bench.iloc[-1] / eq.iloc[0] - 1.0)
        else:
            result["benchmark_total_return"] = None

    return result


def returns_from_equity(equity: pd.Series) -> pd.Series:
    """Simple period returns from an equity curve."""
    return pd.Series(equity).astype(float).pct_change(fill_method=None)


def max_drawdown(equity: pd.Series) -> float:
    return _max_drawdown(pd.Series(equity).astype(float))


def drawdown_series(equity: pd.Series) -> pd.Series:
    """Peak-to-trough drawdown, expressed as a negative fraction."""
    series = pd.Series(equity).astype(float)
    return series / series.cummax() - 1.0


def drawdown_duration(equity: pd.Series) -> int:
    return _drawdown_duration(pd.Series(equity).astype(float))


def _as_returns(returns: pd.Series | Sequence[float] | pd.Series | pd.DataFrame) -> pd.Series:
    if isinstance(returns, pd.DataFrame):
        returns = returns.iloc[:, 0]
    return pd.Series(returns).astype(float).dropna()


def sharpe(
    returns: pd.Series | Sequence[float],
    periods_per_year: float = 252.0,
) -> float:
    values = _as_returns(returns)
    if len(values) < 2:
        return 0.0
    std = float(values.std(ddof=1))
    if std <= 0:
        return 0.0
    return float(values.mean() / std * math.sqrt(periods_per_year))


def sortino(
    returns: pd.Series | Sequence[float],
    periods_per_year: float = 252.0,
) -> float:
    values = _as_returns(returns)
    downside = values[values < 0]
    if len(downside) < 2:
        return 0.0
    std = float(downside.std(ddof=1))
    if std <= 0:
        return 0.0
    return float(values.mean() / std * math.sqrt(periods_per_year))


def cagr(
    equity: pd.Series,
    periods_per_year: float = 252.0,
) -> float:
    series = pd.Series(equity).astype(float)
    if len(series) < 2 or series.iloc[0] <= 0 or series.iloc[-1] <= 0:
        return 0.0
    years = (len(series) - 1) / periods_per_year
    if years <= 0:
        return 0.0
    return float((series.iloc[-1] / series.iloc[0]) ** (1.0 / years) - 1.0)


def calmar(
    equity: pd.Series,
    periods_per_year: float = 252.0,
) -> float:
    eq = pd.Series(equity).astype(float)
    if len(eq) < 2:
        return 0.0
    mdd = max_drawdown(eq)
    if mdd >= 0:
        return 0.0
    return float(cagr(eq, periods_per_year) / abs(mdd))


def beta_and_alpha(
    returns: pd.Series | Sequence[float],
    benchmark_returns: pd.Series | Sequence[float],
    periods_per_year: float = 252.0,
) -> tuple[float, float]:
    """Ordinary least-squares beta and Jensen alpha (annualized)."""
    strategy = _as_returns(returns)
    benchmark = _as_returns(benchmark_returns)
    aligned = pd.concat(
        [strategy.rename("strategy"), benchmark.rename("benchmark")],
        axis=1,
        join="inner",
    ).dropna()
    if len(aligned) < 2:
        return 0.0, 0.0
    bench = aligned["benchmark"].to_numpy(dtype=float)
    strat = aligned["strategy"].to_numpy(dtype=float)
    variance = float(np.var(bench, ddof=1))
    if variance <= 0:
        return 0.0, 0.0
    beta = float(np.cov(bench, strat, ddof=1)[0, 1] / variance)
    alpha_per_period = float(strat.mean() - beta * bench.mean())
    return beta, alpha_per_period * periods_per_year


def turnover_and_exposure(
    trades: pd.DataFrame,
    equity: pd.Series | None = None,
) -> dict[str, float | int]:
    """Compute one-way turnover from the trade ledger and average exposure."""
    if trades is None or trades.empty:
        return {"trade_count": 0, "turnover": 0.0, "annualized_turnover": 0.0, "mean_exposure": 0.0, "max_exposure": 0.0}
    notional = pd.to_numeric(trades.get("notional", pd.Series(dtype=float)), errors="coerce").fillna(0.0)
    total_notional = float(notional.sum())
    if equity is None:
        avg_equity = 1.0
    else:
        eq = pd.Series(equity).astype(float).dropna()
        avg_equity = float(eq.mean()) if len(eq) else 1.0
    turnover = total_notional / (2.0 * avg_equity) if avg_equity > 0 else 0.0
    years = max(len(eq) / 252.0, 1e-12) if eq is not None and len(eq) else 0.0
    return {
        "trade_count": int(len(trades)),
        "turnover": float(turnover),
        "annualized_turnover": float(turnover / years) if years > 0 else float(turnover),
        "mean_exposure": 0.0,
        "max_exposure": 0.0,
    }


def var_historical(
    returns: pd.Series | Sequence[float],
    confidence: float = 0.95,
) -> float:
    """Historical VaR as a positive loss magnitude."""
    if not (0 < confidence < 1):
        raise ValueError("confidence must be in (0, 1)")
    values = _as_returns(returns)
    if values.empty:
        return 0.0
    return float(-values.quantile(1.0 - confidence))


def var_parametric(
    returns: pd.Series | Sequence[float],
    confidence: float = 0.95,
) -> float:
    """Parametric (normal) VaR as a positive loss magnitude."""
    if not (0 < confidence < 1):
        raise ValueError("confidence must be in (0, 1)")
    values = _as_returns(returns)
    if values.empty:
        return 0.0
    z = float(_norm_ppf(confidence))
    return float(-(values.mean() - z * values.std(ddof=1)))


def expected_shortfall(
    returns: pd.Series | Sequence[float],
    confidence: float = 0.95,
) -> float:
    """Historical expected shortfall / CVaR as a positive loss magnitude."""
    if not (0 < confidence < 1):
        raise ValueError("confidence must be in (0, 1)")
    values = _as_returns(returns)
    if values.empty:
        return 0.0
    tail = values[values <= values.quantile(1.0 - confidence)]
    return float(-tail.mean()) if len(tail) else 0.0


def _norm_ppf(probability: float) -> float:
    """Inverse normal CDF without SciPy at import time."""
    # Acklam's rational approximation; sufficient for 95/99% VaR.
    a = [-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02,
         1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00]
    b = [-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02,
         6.680131188771972e01, -1.328068155288572e01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00,
         -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00,
         3.754408661907416e00]
    p_low, p_high = 0.02425, 1 - 0.02425
    if probability < p_low:
        q = math.sqrt(-2 * math.log(probability))
        return _ppf_rational(q, c, d)
    if probability > p_high:
        q = math.sqrt(-2 * math.log(1 - probability))
        return -_ppf_rational(q, c, d)
    q = probability - 0.5
    r = q * q
    return _ppf_rational(q, a, b)


def _ppf_rational(q: float, numerator: list[float], denominator: list[float]) -> float:
    """Evaluate the Acklam rational approximation for inverse normal CDF."""
    num = numerator[-1]
    for coefficient in reversed(numerator[:-1]):
        num = num * q + coefficient
    den = denominator[-1]
    for coefficient in reversed(denominator[:-1]):
        den = den * q + coefficient
    return num / den


__all__ = [
    "beta_and_alpha",
    "cagr",
    "calmar",
    "drawdown_duration",
    "drawdown_series",
    "expected_shortfall",
    "max_drawdown",
    "periods_per_year",
    "returns_from_equity",
    "risk_report",
    "sharpe",
    "sortino",
    "turnover_and_exposure",
    "var_historical",
    "var_parametric",
]