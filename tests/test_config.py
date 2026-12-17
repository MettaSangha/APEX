"""Configuration fail-closed tests."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from apex.config import ConfigError, load_config
from apex.safety import assert_safety


def test_example_config_is_safe() -> None:
    cfg = load_config("config.example.toml")
    assert cfg.exchange.id == "binanceus"
    assert cfg.exchange.market_type == "spot"
    assert cfg.paper.mode == "paper"
    assert cfg.paper.live_enabled is False
    assert_safety(cfg)


def test_missing_key_fails_closed(tmp_path) -> None:
    path = tmp_path / "bad.toml"
    path.write_text(
        textwrap.dedent(
            """
            [app]
            name = "apex"
            environment = "paper"

            [exchange]
            id = "binanceus"
            market_type = "spot"
            public_only = true
            enable_rate_limit = true
            """
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_config(path)


def test_live_mode_is_rejected(tmp_path) -> None:
    path = tmp_path / "live.toml"
    path.write_text(
        textwrap.dedent(
            """
            [app]
            name = "apex"
            environment = "paper"

            [exchange]
            id = "binanceus"
            market_type = "spot"
            public_only = true
            enable_rate_limit = true

            [data]
            default_symbol = "BTC/USD"
            default_timeframe = "1h"
            cache_dir = "data"
            store_path = "data/apex.sqlite3"
            download_limit = 1000

            [research]
            start = "2024-01-01T00:00:00Z"
            end = "2026-12-01T00:00:00Z"
            horizon_bars = 1
            train_frac = 0.70
            val_frac = 0.15
            test_frac = 0.15
            n_folds = 5
            embargo_bars = 1
            min_train_bars = 500
            model = "hist_gradient_boosting"
            random_state = 42

            [backtest]
            initial_equity = 10000.0
            fee_bps = 2.0
            spread_bps = 2.0
            slippage_bps = 5.0
            impact_coef_bps = 10.0
            max_participation = 0.01

            [paper]
            mode = "live"
            live_enabled = true
            ledger_path = "data/paper_ledger.sqlite3"
            log_path = "logs/paper.log"

            [risk]
            target_vol = 0.15
            lookback_bars = 20
            max_leverage = 1.0
            drawdown_stop = 0.10
            max_weight = 1.0
            """
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_config(path)


_NON_BOOLEAN_VALUES = {
    "public_only": "public_only = true",
    "enable_rate_limit": "enable_rate_limit = true",
    "live_enabled": "live_enabled = false",
}


@pytest.mark.parametrize(
    ("key", "replacement"),
    [
        ("public_only", 'public_only = "false"'),
        ("enable_rate_limit", 'enable_rate_limit = "false"'),
        ("live_enabled", "live_enabled = 0"),
    ],
)
def test_non_boolean_flags_are_rejected(tmp_path, key: str, replacement: str) -> None:
    source = Path(__file__).parents[1] / "config.example.toml"
    text = source.read_text(encoding="utf-8")
    path = tmp_path / f"{key}.toml"
    path.write_text(text.replace(_NON_BOOLEAN_VALUES[key], replacement, 1), encoding="utf-8")

    with pytest.raises(ConfigError, match=key):
        load_config(path)
