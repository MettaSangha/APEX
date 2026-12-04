"""Backtest-specific errors and data-quality exceptions."""

from __future__ import annotations


class BacktestError(RuntimeError):
    """Base class for backtest failures that must stop execution."""


class BacktestDataError(BacktestError, ValueError):
    """The input bars are malformed, incomplete, or non-comparable."""


class BacktestStrategyError(BacktestError, ValueError):
    """A strategy returned an invalid target or raised during evaluation."""


class BacktestExecutionError(BacktestError, RuntimeError):
    """The backtest could not execute a valid order."""


__all__ = [
    "BacktestDataError",
    "BacktestError",
    "BacktestExecutionError",
    "BacktestStrategyError",
]