"""TOML configuration loading with fail-closed validation.

APEX has no credential fields. If a credential-like key appears anywhere in
the configuration, loading fails. Unknown sections and keys are rejected so
typos cannot silently disable a setting. The exchange must be Binance.US
spot and the paper mode must be enabled.

Validation is enforced at construction: every config dataclass validates its
own types and domain in ``__post_init__``, so direct construction and
``load_config`` enforce identical rules. There is no coercion path that turns
a malformed value into a valid one.

Threat model: this enforces against malformed files and ordinary
construction mistakes. It is not an in-process security boundary — code
already running in the application process can mutate frozen dataclasses via
``object.__setattr__`` regardless of validation here.
"""

from __future__ import annotations

import math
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


# --- Construction-time field validators -------------------------------------
# These run in __post_init__ so no construction path bypasses them. They never
# coerce across types: a string is not a boolean, a boolean is not a number,
# and non-finite numbers are rejected outright (NaN comparisons are all False,
# which would otherwise let NaN slip past every domain check below).


def _check_str(value: Any, field: str) -> str:
    # Exact type: a str subclass can lie in __ne__/lower and defeat the
    # domain checks that compare the stored value.
    if type(value) is not str or not value.strip():
        raise ConfigError(f"{field} must be a non-empty string")
    return value


def _check_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{field} must be a boolean")
    return value


def _check_int(value: Any, field: str) -> int:
    # Exact type: an int subclass can lie in comparisons (and in __int__),
    # so neither isinstance nor int() normalization is sufficient.
    if type(value) is not int:
        raise ConfigError(f"{field} must be an integer")
    return value


def _check_float(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{field} must be a number")
    try:
        result = float(value)
    except OverflowError as exc:
        raise ConfigError(f"{field} must be finite") from exc
    if not math.isfinite(result):
        raise ConfigError(f"{field} must be finite")
    return result


def _check_utc(value: Any, field: str) -> datetime:
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ConfigError(f"{field} must be a timezone-aware datetime")
    return value.astimezone(timezone.utc)


def _parse_utc(value: Any, field: str) -> datetime:
    if isinstance(value, datetime):
        # Native TOML datetime (unquoted) is idiomatic; validate it the same
        # way as a directly constructed one.
        return _check_utc(value, field)
    if type(value) is not str:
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

    def __post_init__(self) -> None:
        _check_str(self.name, "app.name")
        object.__setattr__(
            self, "environment", _check_str(self.environment, "app.environment").lower()
        )
        if self.environment != "paper":
            raise ConfigError("app.environment must be 'paper'")


@dataclass(frozen=True)
class ExchangeConfig:
    id: str
    market_type: str
    public_only: bool
    enable_rate_limit: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _check_str(self.id, "exchange.id").lower())
        object.__setattr__(
            self, "market_type", _check_str(self.market_type, "exchange.market_type").lower()
        )
        _check_bool(self.public_only, "exchange.public_only")
        _check_bool(self.enable_rate_limit, "exchange.enable_rate_limit")
        if self.id != "binanceus":
            raise ConfigError("exchange.id must be 'binanceus'")
        if self.market_type != "spot":
            raise ConfigError("exchange.market_type must be 'spot'")
        if self.public_only is not True:
            raise ConfigError("exchange.public_only must be true")


@dataclass(frozen=True)
class DataConfig:
    default_symbol: str
    default_timeframe: str
    cache_dir: str
    store_path: str
    download_limit: int

    def __post_init__(self) -> None:
        _check_str(self.default_symbol, "data.default_symbol")
        _check_str(self.default_timeframe, "data.default_timeframe")
        _check_str(self.cache_dir, "data.cache_dir")
        _check_str(self.store_path, "data.store_path")
        _check_int(self.download_limit, "data.download_limit")
        if self.download_limit < 1:
            raise ConfigError("data.download_limit must be >= 1")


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

    def __post_init__(self) -> None:
        object.__setattr__(self, "start", _check_utc(self.start, "research.start"))
        object.__setattr__(self, "end", _check_utc(self.end, "research.end"))
        _check_int(self.horizon_bars, "research.horizon_bars")
        for name in ("train_frac", "val_frac", "test_frac"):
            object.__setattr__(
                self, name, _check_float(getattr(self, name), f"research.{name}")
            )
        _check_int(self.n_folds, "research.n_folds")
        _check_int(self.embargo_bars, "research.embargo_bars")
        _check_int(self.min_train_bars, "research.min_train_bars")
        _check_str(self.model, "research.model")
        _check_int(self.random_state, "research.random_state")
        if self.start >= self.end:
            raise ConfigError("research.start must be before research.end")
        if self.horizon_bars < 1:
            raise ConfigError("research.horizon_bars must be >= 1")
        if self.n_folds < 1:
            raise ConfigError("research.n_folds must be >= 1")
        if self.embargo_bars < 0:
            raise ConfigError("research.embargo_bars must be >= 0")
        if self.min_train_bars < 1:
            raise ConfigError("research.min_train_bars must be >= 1")
        total = self.train_frac + self.val_frac + self.test_frac
        if abs(total - 1.0) > 1e-6:
            raise ConfigError("research fractions must sum to 1.0")
        if min(self.train_frac, self.val_frac, self.test_frac) <= 0:
            raise ConfigError("research fractions must all be > 0")


@dataclass(frozen=True)
class BacktestConfig:
    initial_equity: float
    fee_bps: float
    spread_bps: float
    slippage_bps: float
    impact_coef_bps: float
    max_participation: float

    def __post_init__(self) -> None:
        for name in (
            "initial_equity",
            "fee_bps",
            "spread_bps",
            "slippage_bps",
            "impact_coef_bps",
            "max_participation",
        ):
            object.__setattr__(
                self, name, _check_float(getattr(self, name), f"backtest.{name}")
            )
        if self.initial_equity <= 0:
            raise ConfigError("backtest.initial_equity must be > 0")
        for name in ("fee_bps", "spread_bps", "slippage_bps", "impact_coef_bps"):
            if getattr(self, name) < 0:
                raise ConfigError(f"backtest.{name} must be >= 0")
        if not (0 < self.max_participation <= 1):
            raise ConfigError("backtest.max_participation must be in (0, 1]")


@dataclass(frozen=True)
class PaperConfig:
    mode: str
    live_enabled: bool
    ledger_path: str
    log_path: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "mode", _check_str(self.mode, "paper.mode").lower())
        _check_bool(self.live_enabled, "paper.live_enabled")
        _check_str(self.ledger_path, "paper.ledger_path")
        _check_str(self.log_path, "paper.log_path")
        if self.mode != "paper":
            raise ConfigError("paper.mode must be 'paper'")
        if self.live_enabled is not False:
            raise ConfigError("paper.live_enabled must be false")


@dataclass(frozen=True)
class RiskConfig:
    target_vol: float
    lookback_bars: int
    max_leverage: float
    drawdown_stop: float
    max_weight: float

    def __post_init__(self) -> None:
        for name in ("target_vol", "max_leverage", "drawdown_stop", "max_weight"):
            object.__setattr__(
                self, name, _check_float(getattr(self, name), f"risk.{name}")
            )
        _check_int(self.lookback_bars, "risk.lookback_bars")
        if self.target_vol <= 0:
            raise ConfigError("risk.target_vol must be > 0")
        if self.lookback_bars < 1:
            raise ConfigError("risk.lookback_bars must be >= 1")
        if self.max_leverage <= 0:
            raise ConfigError("risk.max_leverage must be > 0")
        if not (0 <= self.drawdown_stop < 1):
            raise ConfigError("risk.drawdown_stop must be in [0, 1)")
        if self.max_weight <= 0:
            raise ConfigError("risk.max_weight must be > 0")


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
        for name, kind in (
            ("app", AppConfig),
            ("exchange", ExchangeConfig),
            ("data", DataConfig),
            ("research", ResearchConfig),
            ("backtest", BacktestConfig),
            ("paper", PaperConfig),
            ("risk", RiskConfig),
        ):
            if type(getattr(self, name)) is not kind:
                raise ConfigError(f"config.{name} must be a {kind.__name__}")


# --- TOML loading ------------------------------------------------------------

_SECTION_KEYS: dict[str, frozenset[str]] = {
    "app": frozenset({"name", "environment"}),
    "exchange": frozenset({"id", "market_type", "public_only", "enable_rate_limit"}),
    "data": frozenset(
        {"default_symbol", "default_timeframe", "cache_dir", "store_path", "download_limit"}
    ),
    "research": frozenset(
        {
            "start",
            "end",
            "horizon_bars",
            "train_frac",
            "val_frac",
            "test_frac",
            "n_folds",
            "embargo_bars",
            "min_train_bars",
            "model",
            "random_state",
        }
    ),
    "backtest": frozenset(
        {
            "initial_equity",
            "fee_bps",
            "spread_bps",
            "slippage_bps",
            "impact_coef_bps",
            "max_participation",
        }
    ),
    "paper": frozenset({"mode", "live_enabled", "ledger_path", "log_path"}),
    "risk": frozenset(
        {"target_vol", "lookback_bars", "max_leverage", "drawdown_stop", "max_weight"}
    ),
}


def _reject_unknown_keys(raw: dict[str, Any]) -> None:
    unknown_sections = sorted(set(raw) - set(_SECTION_KEYS))
    if unknown_sections:
        raise ConfigError(f"Unknown configuration table(s): {unknown_sections}")
    for section, allowed in _SECTION_KEYS.items():
        table = raw.get(section)
        if isinstance(table, dict):
            unknown = sorted(set(table) - allowed)
            if unknown:
                raise ConfigError(f"Unknown key(s) in [{section}]: {unknown}")


def _number(mapping: dict[str, Any], key: str, section: str) -> float:
    return _check_float(_require(mapping, key, section), f"[{section}].{key}")


def _integer(mapping: dict[str, Any], key: str, section: str) -> int:
    return _check_int(_require(mapping, key, section), f"[{section}].{key}")


def _boolean(mapping: dict[str, Any], key: str, section: str) -> bool:
    return _check_bool(_require(mapping, key, section), f"[{section}].{key}")


def _string(mapping: dict[str, Any], key: str, section: str) -> str:
    return _check_str(_require(mapping, key, section), f"[{section}].{key}")


def load_config(path: str | Path = "config.example.toml") -> Config:
    """Load and validate a TOML configuration. Fail closed on any violation."""
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"Configuration file not found: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"Configuration file cannot be read: {path}: {exc}") from exc
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML in {path}: {exc}") from exc

    # Credential-like keys anywhere in the file fail loading, before any
    # construction. This makes the module docstring an enforced property,
    # not a claim about the constructed Config's fixed field names.
    from .safety import scan_for_credentials

    credential_keys = scan_for_credentials(raw)
    if credential_keys:
        raise ConfigError(
            f"Credential-like configuration keys are forbidden: {credential_keys}"
        )
    _reject_unknown_keys(raw)

    app = _section(raw, "app")
    exchange = _section(raw, "exchange")
    data = _section(raw, "data")
    research = _section(raw, "research")
    backtest = _section(raw, "backtest")
    paper = _section(raw, "paper")
    risk = _section(raw, "risk")

    # Construction validates types and domain (see __post_init__); the typed
    # accessors above it exist to name the offending TOML key precisely.
    cfg = Config(
        app=AppConfig(
            name=_string(app, "name", "app"),
            environment=_string(app, "environment", "app"),
        ),
        exchange=ExchangeConfig(
            id=_string(exchange, "id", "exchange"),
            market_type=_string(exchange, "market_type", "exchange"),
            public_only=_boolean(exchange, "public_only", "exchange"),
            enable_rate_limit=_boolean(exchange, "enable_rate_limit", "exchange"),
        ),
        data=DataConfig(
            default_symbol=_string(data, "default_symbol", "data"),
            default_timeframe=_string(data, "default_timeframe", "data"),
            cache_dir=_string(data, "cache_dir", "data"),
            store_path=_string(data, "store_path", "data"),
            download_limit=_integer(data, "download_limit", "data"),
        ),
        research=ResearchConfig(
            start=_parse_utc(_require(research, "start", "research"), "research.start"),
            end=_parse_utc(_require(research, "end", "research"), "research.end"),
            horizon_bars=_integer(research, "horizon_bars", "research"),
            train_frac=_number(research, "train_frac", "research"),
            val_frac=_number(research, "val_frac", "research"),
            test_frac=_number(research, "test_frac", "research"),
            n_folds=_integer(research, "n_folds", "research"),
            embargo_bars=_integer(research, "embargo_bars", "research"),
            min_train_bars=_integer(research, "min_train_bars", "research"),
            model=_string(research, "model", "research"),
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
            mode=_string(paper, "mode", "paper"),
            live_enabled=_boolean(paper, "live_enabled", "paper"),
            ledger_path=_string(paper, "ledger_path", "paper"),
            log_path=_string(paper, "log_path", "paper"),
        ),
        risk=RiskConfig(
            target_vol=_number(risk, "target_vol", "risk"),
            lookback_bars=_integer(risk, "lookback_bars", "risk"),
            max_leverage=_number(risk, "max_leverage", "risk"),
            drawdown_stop=_number(risk, "drawdown_stop", "risk"),
            max_weight=_number(risk, "max_weight", "risk"),
        ),
    )

    assert_safety(cfg)
    return cfg


def assert_safety(config: Config) -> None:
    """Re-run the safety assertions on a loaded configuration."""
    from .safety import assert_binanceus_spot, assert_no_credentials, assert_paper_only

    assert_binanceus_spot(config)
    assert_paper_only(config)
    assert_no_credentials(config)


__all__ = [
    "AppConfig",
    "BacktestConfig",
    "Config",
    "ConfigError",
    "DataConfig",
    "ExchangeConfig",
    "PaperConfig",
    "ResearchConfig",
    "RiskConfig",
    "load_config",
]
