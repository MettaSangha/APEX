"""TOML configuration loading with fail-closed validation.

APEX has no credential fields. If a credential-like key appears anywhere in
the configuration, loading fails. The exchange must be Binance.US spot and
the paper mode must be enabled.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class ConfigError(ValueError):
    """Raised when configuration is missing, malformed, or unsafe."""


def _require(mapping: dict[str, Any], key: str, section: str) -> Any:
    if not isinstance(mapping, dict) or key not in mapping:
        raise ConfigError(f"Missing required key [{section}].{key}")
    return mapping[key]


def _section(mapping: dict[str, Any], name: str) -> dict[str, Any]:
    value = mapping.get(name)
    if not isinstance(value, dict):
        raise ConfigError(f"Missing or invalid table [{name}]")
    return value


def _parse_utc(value: str, field: str) -> datetime:
    if not isinstance(value, str):
        raise ConfigError(f"{field} must be an ISO-8601 UTC string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ConfigError(f"{field} is not a valid ISO-8601 timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise ConfigError(f"{field} must include a timezone (use Z or +00:00)")
    return parsed.astimezone(timezone.utc)


@dataclass(frozen=True)
class AppConfig:
    name: str
    environment: str


@dataclass(frozen=True)
class ExchangeConfig:
    id: str
    market_type: str
    public_only: bool
    enable_rate_limit: bool


@dataclass(frozen=True)
class DataConfig:
    default_symbol: str
    default_timeframe: str
    cache_dir: str
    store_path: str
    download_limit: int


@dataclass(frozen=True)
class ResearchConfig:
    start: datetime
    end: datetime
    horizon_bars: int
    train_frac: float
    val_frac: float
    test_frac: float
    n_folds: int
    embargo_bars: int
    min_train_bars: int
    model: str
    random_state: int


@dataclass(frozen=True)
class BacktestConfig:
    initial_equity: float
    fee_bps: float
    spread_bps: float
    slippage_bps: float
    impact_coef_bps: float
    max_participation: float


@dataclass(frozen=True)
class PaperConfig:
    mode: str
    live_enabled: bool
    ledger_path: str
    log_path: str


@dataclass(frozen=True)
class RiskConfig:
    target_vol: float
    lookback_bars: int
    max_leverage: float
    drawdown_stop: float
    max_weight: float


@dataclass(frozen=True)
class Config:
    app: AppConfig
    exchange: ExchangeConfig
    data: DataConfig
    research: ResearchConfig
    backtest: BacktestConfig
    paper: PaperConfig
    risk: RiskConfig

    def __post_init__(self) -> None:
        _validate_config(self)


def _number(mapping: dict[str, Any], key: str, section: str) -> float:
    value = _require(mapping, key, section)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"[{section}].{key} must be a number")
    return float(value)


def _integer(mapping: dict[str, Any], key: str, section: str) -> int:
    value = _require(mapping, key, section)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"[{section}].{key} must be an integer")
    return value


def _boolean(mapping: dict[str, Any], key: str, section: str) -> bool:
    value = _require(mapping, key, section)
    if not isinstance(value, bool):
        raise ConfigError(f"[{section}].{key} must be a boolean")
    return value


def load_config(path: str | Path = "config.example.toml") -> Config:
    """Load and validate a TOML configuration. Fail closed on any violation."""
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"Configuration file not found: {path}")
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML in {path}: {exc}") from exc

    app = _section(raw, "app")
    exchange = _section(raw, "exchange")
    data = _section(raw, "data")
    research = _section(raw, "research")
    backtest = _section(raw, "backtest")
    paper = _section(raw, "paper")
    risk = _section(raw, "risk")

    cfg = Config(
        app=AppConfig(
            name=str(_require(app, "name", "app")),
            environment=str(_require(app, "environment", "app")).lower(),
        ),
        exchange=ExchangeConfig(
            id=str(_require(exchange, "id", "exchange")),
            market_type=str(_require(exchange, "market_type", "exchange")).lower(),
            public_only=_boolean(exchange, "public_only", "exchange"),
            enable_rate_limit=_boolean(exchange, "enable_rate_limit", "exchange"),
        ),
        data=DataConfig(
            default_symbol=str(_require(data, "default_symbol", "data")),
            default_timeframe=str(_require(data, "default_timeframe", "data")),
            cache_dir=str(_require(data, "cache_dir", "data")),
            store_path=str(_require(data, "store_path", "data")),
            download_limit=_integer(data, "download_limit", "data"),
        ),
        research=ResearchConfig(
            start=_parse_utc(str(_require(research, "start", "research")), "research.start"),
            end=_parse_utc(str(_require(research, "end", "research")), "research.end"),
            horizon_bars=_integer(research, "horizon_bars", "research"),
            train_frac=_number(research, "train_frac", "research"),
            val_frac=_number(research, "val_frac", "research"),
            test_frac=_number(research, "test_frac", "research"),
            n_folds=_integer(research, "n_folds", "research"),
            embargo_bars=_integer(research, "embargo_bars", "research"),
            min_train_bars=_integer(research, "min_train_bars", "research"),
            model=str(_require(research, "model", "research")),
            random_state=_integer(research, "random_state", "research"),
        ),
        backtest=BacktestConfig(
            initial_equity=_number(backtest, "initial_equity", "backtest"),
            fee_bps=_number(backtest, "fee_bps", "backtest"),
            spread_bps=_number(backtest, "spread_bps", "backtest"),
            slippage_bps=_number(backtest, "slippage_bps", "backtest"),
            impact_coef_bps=_number(backtest, "impact_coef_bps", "backtest"),
            max_participation=_number(backtest, "max_participation", "backtest"),
        ),
        paper=PaperConfig(
            mode=str(_require(paper, "mode", "paper")).lower(),
            live_enabled=_boolean(paper, "live_enabled", "paper"),
            ledger_path=str(_require(paper, "ledger_path", "paper")),
            log_path=str(_require(paper, "log_path", "paper")),
        ),
        risk=RiskConfig(
            target_vol=_number(risk, "target_vol", "risk"),
            lookback_bars=_integer(risk, "lookback_bars", "risk"),
            max_leverage=_number(risk, "max_leverage", "risk"),
            drawdown_stop=_number(risk, "drawdown_stop", "risk"),
            max_weight=_number(risk, "max_weight", "risk"),
        ),
    )

    return cfg


def assert_safety(config: Config) -> None:
    """Re-run the safety assertions on a loaded configuration."""
    from .safety import assert_binanceus_spot, assert_no_credentials, assert_paper_only

    assert_binanceus_spot(config)
    assert_paper_only(config)
    assert_no_credentials(config)


def _validate_config(cfg: Config) -> None:
    for section, key, value in (
        ("exchange", "public_only", cfg.exchange.public_only),
        ("exchange", "enable_rate_limit", cfg.exchange.enable_rate_limit),
        ("paper", "live_enabled", cfg.paper.live_enabled),
    ):
        if not isinstance(value, bool):
            raise ConfigError(f"[{section}].{key} must be a boolean")

    # Domain checks, shared by load_config, direct construction, and replace().
    if cfg.app.environment != "paper":
        raise ConfigError("app.environment must be 'paper'")
    if cfg.exchange.id.lower() != "binanceus":
        raise ConfigError("exchange.id must be 'binanceus'")
    if cfg.exchange.market_type != "spot":
        raise ConfigError("exchange.market_type must be 'spot'")
    if not cfg.exchange.public_only:
        raise ConfigError("exchange.public_only must be true")
    if cfg.paper.mode != "paper":
        raise ConfigError("paper.mode must be 'paper'")
    if cfg.paper.live_enabled:
        raise ConfigError("paper.live_enabled must be false")
    if cfg.research.start >= cfg.research.end:
        raise ConfigError("research.start must be before research.end")
    if cfg.research.horizon_bars < 1:
        raise ConfigError("research.horizon_bars must be >= 1")
    if cfg.research.n_folds < 1:
        raise ConfigError("research.n_folds must be >= 1")
    if cfg.research.embargo_bars < 0:
        raise ConfigError("research.embargo_bars must be >= 0")
    if cfg.research.min_train_bars < 1:
        raise ConfigError("research.min_train_bars must be >= 1")
    total = cfg.research.train_frac + cfg.research.val_frac + cfg.research.test_frac
    if abs(total - 1.0) > 1e-6:
        raise ConfigError("research fractions must sum to 1.0")
    if min(cfg.research.train_frac, cfg.research.val_frac, cfg.research.test_frac) <= 0:
        raise ConfigError("research fractions must all be > 0")
    if cfg.data.download_limit < 1:
        raise ConfigError("data.download_limit must be >= 1")
    if cfg.backtest.initial_equity <= 0:
        raise ConfigError("backtest.initial_equity must be > 0")
    for name in ("fee_bps", "spread_bps", "slippage_bps", "impact_coef_bps"):
        if getattr(cfg.backtest, name) < 0:
            raise ConfigError(f"backtest.{name} must be >= 0")
    if not (0 < cfg.backtest.max_participation <= 1):
        raise ConfigError("backtest.max_participation must be in (0, 1]")
    if cfg.risk.target_vol <= 0:
        raise ConfigError("risk.target_vol must be > 0")
    if cfg.risk.lookback_bars < 1:
        raise ConfigError("risk.lookback_bars must be >= 1")
    if cfg.risk.max_leverage <= 0:
        raise ConfigError("risk.max_leverage must be > 0")
    if not (0 <= cfg.risk.drawdown_stop < 1):
        raise ConfigError("risk.drawdown_stop must be in [0, 1)")
    if cfg.risk.max_weight <= 0:
        raise ConfigError("risk.max_weight must be > 0")

    assert_safety(cfg)


__all__ = ["Config", "ConfigError", "load_config"]
