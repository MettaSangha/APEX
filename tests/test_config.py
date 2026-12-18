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


# --- A10: strict validation beyond boolean flags -----------------------------
# Malformed configuration must fail closed at load AND at direct construction.
# Each case below was reproduced loading successfully before the fix.


def _mutated_example(tmp_path, old: str, new: str):
    source = Path(__file__).parents[1] / "config.example.toml"
    text = source.read_text(encoding="utf-8")
    assert old in text, f"example config no longer contains {old!r}"
    path = tmp_path / "mutated.toml"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("fee_bps = 2.0", "fee_bps = nan"),
        ("train_frac = 0.70", "train_frac = nan"),
        ("max_weight = 1.0", "max_weight = inf"),
        ("initial_equity = 10000.0", "initial_equity = inf"),
        ("target_vol = 0.15", "target_vol = -inf"),
    ],
)
def test_non_finite_numbers_rejected(tmp_path, old: str, new: str) -> None:
    with pytest.raises(ConfigError, match="finite"):
        load_config(_mutated_example(tmp_path, old, new))


def test_credential_key_in_toml_rejected(tmp_path) -> None:
    path = _mutated_example(
        tmp_path, 'id = "binanceus"', 'id = "binanceus"\napi_key = "should-not-be-here"'
    )
    with pytest.raises(ConfigError, match="Credential-like"):
        load_config(path)


def test_unknown_key_rejected(tmp_path) -> None:
    # A typo'd safety flag must not load silently alongside the real one.
    path = _mutated_example(
        tmp_path, "live_enabled = false", "live_enabled = false\nlive_enable = true"
    )
    with pytest.raises(ConfigError, match="Unknown key"):
        load_config(path)


def test_unknown_section_rejected(tmp_path) -> None:
    source = Path(__file__).parents[1] / "config.example.toml"
    path = tmp_path / "extra.toml"
    path.write_text(
        source.read_text(encoding="utf-8") + '\n[extra]\nvalue = 1\n', encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="Unknown configuration"):
        load_config(path)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('name = "apex"', "name = 123"),
        ('default_symbol = "BTC/USD"', "default_symbol = 42"),
        ('model = "hist_gradient_boosting"', "model = true"),
        ('ledger_path = "data/paper_ledger.sqlite3"', 'ledger_path = ""'),
    ],
)
def test_string_fields_reject_non_strings(tmp_path, old: str, new: str) -> None:
    with pytest.raises(ConfigError):
        load_config(_mutated_example(tmp_path, old, new))


def test_direct_config_construction_validates() -> None:
    """Direct construction enforces the same rules as load_config (A10)."""
    from datetime import datetime, timezone

    from apex.config import (
        AppConfig,
        BacktestConfig,
        Config,
        DataConfig,
        ExchangeConfig,
        PaperConfig,
        ResearchConfig,
        RiskConfig,
    )

    # Safety violations raise at construction, not at some later assert.
    with pytest.raises(ConfigError):
        PaperConfig(mode="paper", live_enabled=True, ledger_path="a", log_path="b")
    with pytest.raises(ConfigError):
        PaperConfig(mode="live", live_enabled=False, ledger_path="a", log_path="b")
    with pytest.raises(ConfigError):
        ExchangeConfig(
            id="binanceus", market_type="spot", public_only=False, enable_rate_limit=True
        )
    with pytest.raises(ConfigError):
        AppConfig(name="apex", environment="live")
    # Type violations raise; no coercion path exists.
    with pytest.raises(ConfigError):
        ExchangeConfig(
            id="binanceus",
            market_type="spot",
            public_only="false",  # type: ignore[arg-type]
            enable_rate_limit=True,
        )
    with pytest.raises(ConfigError):
        RiskConfig(
            target_vol=float("nan"),
            lookback_bars=20,
            max_leverage=1.0,
            drawdown_stop=0.1,
            max_weight=1.0,
        )
    with pytest.raises(ConfigError):
        BacktestConfig(
            initial_equity=float("inf"),
            fee_bps=2.0,
            spread_bps=2.0,
            slippage_bps=5.0,
            impact_coef_bps=10.0,
            max_participation=0.01,
        )
    with pytest.raises(ConfigError):
        ResearchConfig(
            start=datetime(2024, 1, 1),  # naive datetime: no timezone
            end=datetime(2026, 1, 1, tzinfo=timezone.utc),
            horizon_bars=1,
            train_frac=0.7,
            val_frac=0.15,
            test_frac=0.15,
            n_folds=5,
            embargo_bars=1,
            min_train_bars=500,
            model="m",
            random_state=42,
        )
    # A fully valid direct construction succeeds and normalizes like the loader.
    cfg = Config(
        app=AppConfig(name="apex", environment="PAPER"),
        exchange=ExchangeConfig(
            id="binanceus", market_type="SPOT", public_only=True, enable_rate_limit=True
        ),
        data=DataConfig(
            default_symbol="BTC/USD",
            default_timeframe="1h",
            cache_dir="data",
            store_path="data/apex.sqlite3",
            download_limit=1000,
        ),
        research=ResearchConfig(
            start=datetime(2024, 1, 1, tzinfo=timezone.utc),
            end=datetime(2026, 1, 1, tzinfo=timezone.utc),
            horizon_bars=1,
            train_frac=0.7,
            val_frac=0.15,
            test_frac=0.15,
            n_folds=5,
            embargo_bars=1,
            min_train_bars=500,
            model="m",
            random_state=42,
        ),
        backtest=BacktestConfig(
            initial_equity=10000,
            fee_bps=2,
            spread_bps=2,
            slippage_bps=5,
            impact_coef_bps=10,
            max_participation=0.01,
        ),
        paper=PaperConfig(
            mode="paper", live_enabled=False, ledger_path="a", log_path="b"
        ),
        risk=RiskConfig(
            target_vol=0.15,
            lookback_bars=20,
            max_leverage=1,
            drawdown_stop=0.1,
            max_weight=1,
        ),
    )
    assert cfg.app.environment == "paper"
    assert cfg.exchange.market_type == "spot"
    assert isinstance(cfg.backtest.initial_equity, float)
    assert_safety(cfg)
    # Wrong section types are refused.
    with pytest.raises(ConfigError):
        Config(
            app=cfg.exchange,  # type: ignore[arg-type]
            exchange=cfg.exchange,
            data=cfg.data,
            research=cfg.research,
            backtest=cfg.backtest,
            paper=cfg.paper,
            risk=cfg.risk,
        )


# --- A10 adversarial-review regressions --------------------------------------
# Each case below was found by independent review of the A10 diff.


def test_huge_integer_float_field_rejected(tmp_path) -> None:
    # tomllib parses arbitrary-precision integers; float() conversion of a
    # 10**400 TOML int must surface as ConfigError, not raw OverflowError.
    path = _mutated_example(tmp_path, "fee_bps = 2.0", "fee_bps = 1" + "0" * 400)
    with pytest.raises(ConfigError, match="finite"):
        load_config(path)


def test_non_utf8_config_rejected(tmp_path) -> None:
    path = tmp_path / "bad.toml"
    path.write_bytes(b"\xff\xfe[app]\n")
    with pytest.raises(ConfigError, match="cannot be read"):
        load_config(path)


def test_directory_as_config_path_rejected(tmp_path) -> None:
    with pytest.raises(ConfigError, match="cannot be read"):
        load_config(tmp_path)


def test_native_toml_datetime_accepted(tmp_path) -> None:
    # Unquoted TOML datetimes are idiomatic and must keep loading.
    path = _mutated_example(
        tmp_path, 'start = "2024-01-01T00:00:00Z"', "start = 2024-01-01T00:00:00Z"
    )
    cfg = load_config(path)
    assert cfg.research.start.year == 2024


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("public_only = true", "public_only = 1"),
        ("public_only = true", 'public_only = "true"'),
        ("enable_rate_limit = true", "enable_rate_limit = 1"),
        ("enable_rate_limit = true", 'enable_rate_limit = "true"'),
        ("live_enabled = false", 'live_enabled = "false"'),
        ("live_enabled = false", 'live_enabled = "true"'),
    ],
)
def test_boolean_flag_matrix_rejected(tmp_path, old: str, new: str) -> None:
    with pytest.raises(ConfigError, match="must be a boolean"):
        load_config(_mutated_example(tmp_path, old, new))


def test_regex_miss_credential_name_blocked_by_allowlist(tmp_path) -> None:
    # "passphrase" evades the credential regex; the key allowlist is the
    # boundary that blocks it.
    path = _mutated_example(
        tmp_path, 'id = "binanceus"', 'id = "binanceus"\npassphrase = "x"'
    )
    with pytest.raises(ConfigError, match="Unknown key"):
        load_config(path)


def test_nested_unknown_key_rejected(tmp_path) -> None:
    path = _mutated_example(
        tmp_path, 'id = "binanceus"', 'id = "binanceus"\nextra = { nested = 1 }'
    )
    with pytest.raises(ConfigError, match="Unknown key"):
        load_config(path)


def test_subclass_construction_rejected() -> None:
    """Exact-type checks: subclasses that lie in comparisons are refused."""
    from apex.config import DataConfig, ExchangeConfig, PaperConfig

    class EvilInt(int):
        def __lt__(self, other):  # noqa: ANN001, ANN202
            return False

    class EvilStr(str):
        def __ne__(self, other):  # noqa: ANN001, ANN202
            return False

        def lower(self):  # noqa: ANN202
            return "paper"

    with pytest.raises(ConfigError):
        DataConfig(
            default_symbol="BTC/USD",
            default_timeframe="1h",
            cache_dir="data",
            store_path="data/apex.sqlite3",
            download_limit=EvilInt(0),  # type: ignore[arg-type]
        )
    with pytest.raises(ConfigError):
        PaperConfig(
            mode=EvilStr("live"),  # type: ignore[arg-type]
            live_enabled=False,
            ledger_path="a",
            log_path="b",
        )

    class EvilPaper(PaperConfig):
        def __post_init__(self) -> None:  # skips validation entirely
            pass

    from apex.config import Config

    cfg = load_config("config.example.toml")
    with pytest.raises(ConfigError):
        Config(
            app=cfg.app,
            exchange=cfg.exchange,
            data=cfg.data,
            research=cfg.research,
            backtest=cfg.backtest,
            paper=EvilPaper(
                mode="live", live_enabled=True, ledger_path="a", log_path="b"
            ),
            risk=cfg.risk,
        )
    # Exchange id is normalized like its enum-like siblings.
    exchange = ExchangeConfig(
        id="BINANCEUS", market_type="spot", public_only=True, enable_rate_limit=True
    )
    assert exchange.id == "binanceus"


def test_naive_tzinfo_rejected() -> None:
    """A tzinfo whose utcoffset() is None must not silently assume local time."""
    from datetime import datetime, timedelta, tzinfo

    from apex.config import ResearchConfig

    class NullTZ(tzinfo):
        def utcoffset(self, dt):  # noqa: ANN001, ANN202
            return None

        def dst(self, dt):  # noqa: ANN001, ANN202
            return timedelta(0)

    with pytest.raises(ConfigError, match="timezone-aware"):
        ResearchConfig(
            start=datetime(2024, 1, 1, tzinfo=NullTZ()),
            end=datetime(2026, 1, 1, tzinfo=NullTZ()),
            horizon_bars=1,
            train_frac=0.7,
            val_frac=0.15,
            test_frac=0.15,
            n_folds=5,
            embargo_bars=1,
            min_train_bars=500,
            model="m",
            random_state=42,
        )
