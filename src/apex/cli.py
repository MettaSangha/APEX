"""APEX command-line interface.

The CLI is intentionally small in the baseline. Public-data and paper
subcommands are added as the system is implemented; the baseline must
never contact the network.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .agents import DEFAULT_REGISTRY_PATH, AgentError, ResearchAgent
from .api import _port_argument, run_api
from .backtest.engine import run_backtest
from .backtest.panel import build_panel, synthetic_bars
from .backtest.signals import make_strategy
from .config import ConfigError, load_config
from .data.adapter import PublicMarketDataClient
from .data.pipeline import ensure_bars
from .data.store import LocalDataStore
from .data.synthetic import SyntheticMarketDataClient
from .data.timeframes import _timeframe_ms
from .registry import ExperimentRegistry, RegistryError
from .research.engine import ResearchError, run_research, write_research_report
from .safety import assert_safety


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="apex", description="APEX v2 paper-trading research harness")
    parser.add_argument("--version", action="version", version="apex 0.1.0")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("doctor", help="Read-only local health check").add_argument(
        "--config", default=None, help="Config path (default: config.toml or config.example.toml)"
    )
    sub.add_parser("init", help="Create local runtime directories")
    registry = sub.add_parser("registry", help="Experiment registry commands")
    registry_sub = registry.add_subparsers(dest="registry_command", required=True)

    reg_init = registry_sub.add_parser("init", help="Initialize the registry database")
    reg_init.add_argument("--db", default=None)

    reg_create = registry_sub.add_parser("create", help="Create an experiment")
    reg_create.add_argument("--name", required=True)
    reg_create.add_argument("--description", default="")
    reg_create.add_argument("--owner", default="")
    reg_create.add_argument("--db", default=None)

    reg_run = registry_sub.add_parser(
        "run", help="Record a backtest/research JSON report as a run"
    )
    reg_run.add_argument("report")
    reg_run.add_argument("--experiment", default="apex")
    reg_run.add_argument("--description", default="")
    reg_run.add_argument("--owner", default="")
    reg_run.add_argument("--status", default="COMPLETED")
    reg_run.add_argument("--notes", default="")
    reg_run.add_argument("--seed", type=int, default=None)
    reg_run.add_argument("--parent", default=None)
    reg_run.add_argument("--run-id", default=None)
    reg_run.add_argument(
        "--recorded-by",
        default=None,
        help="Who is recording this run (required for VALIDATED status; "
        "promotion approver must differ)",
    )
    reg_run.add_argument("--db", default=None)

    reg_record = registry_sub.add_parser("record", help="Record an immutable run")
    reg_record.add_argument("--experiment", required=True)
    reg_record.add_argument("--config-file", required=True, help="JSON config file")
    reg_record.add_argument("--metrics-file", required=True, help="JSON metrics file")
    reg_record.add_argument("--dataset-file", required=True, help="JSON provenance file")
    reg_record.add_argument("--status", default="COMPLETED")
    reg_record.add_argument("--notes", default="")
    reg_record.add_argument("--seed", type=int, default=None)
    reg_record.add_argument("--parent", default=None)
    reg_record.add_argument("--run-id", default=None)
    reg_record.add_argument(
        "--recorded-by",
        default=None,
        help="Who is recording this run (required for VALIDATED status; "
        "promotion approver must differ)",
    )
    reg_record.add_argument("--db", default=None)

    reg_list = registry_sub.add_parser("list", help="List runs")
    reg_list.add_argument("--experiment", default=None)
    reg_list.add_argument("--status", default=None)
    reg_list.add_argument("--limit", type=int, default=None)
    reg_list.add_argument("--db", default=None)

    reg_show = registry_sub.add_parser("show", help="Show one run")
    reg_show.add_argument("run_id")
    reg_show.add_argument("--db", default=None)

    reg_compare = registry_sub.add_parser("compare", help="Compare runs")
    reg_compare.add_argument("run_ids", nargs="+")
    reg_compare.add_argument("--out", default=None)
    reg_compare.add_argument("--db", default=None)

    reg_promote = registry_sub.add_parser("promote", help="Promote a validated run with approval")
    reg_promote.add_argument("run_id")
    reg_promote.add_argument("--by", required=True)
    reg_promote.add_argument("--ref", required=True)
    reg_promote.add_argument("--reason", default="")
    reg_promote.add_argument("--db", default=None)

    run_parser = sub.add_parser("run", help="Run a paper-only synthetic backtest and print a JSON summary")
    run_parser.add_argument("--strategy", choices=["momentum", "equal_weight"], default="momentum")
    run_parser.add_argument("--lookback", type=int, default=20)
    run_parser.add_argument("--bars", type=int, default=300)
    run_parser.add_argument("--timeframe", default="1h")
    run_parser.add_argument("--symbol", default="BTC/USD")
    run_parser.add_argument("--initial-equity", type=float, default=10000.0)
    run_parser.add_argument("--config", default=None, help="Safety config to validate first")

    backtest_parser = sub.add_parser("backtest", help="Run a synthetic paper backtest and write a JSON report")
    backtest_parser.add_argument("--strategy", choices=["momentum", "equal_weight"], default="momentum")
    backtest_parser.add_argument("--lookback", type=int, default=20)
    backtest_parser.add_argument("--bars", type=int, default=300)
    backtest_parser.add_argument("--timeframe", default="1h")
    backtest_parser.add_argument("--symbol", default="BTC/USD")
    backtest_parser.add_argument("--initial-equity", type=float, default=10000.0)
    backtest_parser.add_argument("--out", default="reports/backtest.json")
    backtest_parser.add_argument("--config", default=None)

    agent_parser = sub.add_parser("agent", help="Run the paper-only synthetic research agent")
    agent_sub = agent_parser.add_subparsers(dest="agent_command", required=True)
    agent_run = agent_sub.add_parser("run", help="Run a synthetic research study and record it")
    agent_run.add_argument("--experiment", default="agent-run", help="Experiment id in the registry")
    agent_run.add_argument("--strategy", choices=["momentum", "equal_weight"], default="momentum")
    agent_run.add_argument("--symbols", nargs="+", default=["BTC/USD"], help="Symbols to study")
    agent_run.add_argument("--timeframe", default="1h")
    agent_run.add_argument("--bars", type=int, default=600)
    agent_run.add_argument("--lookback", type=int, default=20)
    agent_run.add_argument("--initial-equity", type=float, default=10000.0)
    agent_run.add_argument("--fee-bps", type=float, default=2.0)
    agent_run.add_argument("--spread-bps", type=float, default=0.5)
    agent_run.add_argument("--slippage-bps", type=float, default=1.0)
    agent_run.add_argument("--max-weight", type=float, default=1.0)
    agent_run.add_argument("--max-leverage", type=float, default=1.0)
    agent_run.add_argument("--seed", type=int, default=7)
    agent_run.add_argument("--n-bootstraps", type=int, default=300)
    agent_run.add_argument("--alpha", type=float, default=0.05)
    agent_run.add_argument("--db", default=None, help="Registry database path")

    research_parser = sub.add_parser("research", help="Run a purged research study on synthetic or exchange data")
    research_parser.add_argument("--config", default=None)
    research_parser.add_argument("--out", default="reports/research.json")
    research_parser.add_argument("--synthetic", action="store_true", help="Use the built-in deterministic synthetic data (no network)")
    research_parser.add_argument("--bars", type=int, default=None, help="With --synthetic, cap the generated history (minimum 1000)")
    research_parser.add_argument("--model", default=None, help="Model name; defaults to the config value")

    data_parser = sub.add_parser("data", help="Local data commands")
    data_sub = data_parser.add_subparsers(dest="data_command", required=True)
    fetch_parser = data_sub.add_parser("fetch", help="Download and verify bars into the local store")
    fetch_parser.add_argument("--config", default=None)
    fetch_parser.add_argument("--symbol", default=None)
    fetch_parser.add_argument("--timeframe", default=None)
    fetch_parser.add_argument("--start", required=True, help="ISO-8601 UTC start")
    fetch_parser.add_argument("--end", required=True, help="ISO-8601 UTC end (exclusive)")
    fetch_parser.add_argument("--store", default=None, help="SQLite store path (default: config.data.store_path)")
    fetch_parser.add_argument("--download-limit", type=int, default=None)

    api_parser = sub.add_parser("api", help="Run the local read-only paper API and dashboard")
    api_parser.add_argument("--host", default="127.0.0.1")
    # Digits only: int() would accept "8_000"/"+8000"/" 8000 ".
    api_parser.add_argument("--port", type=_port_argument, default=8000)
    api_parser.add_argument("--db", default=None, help="Registry database path")
    api_parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="allow binding a non-loopback host (no authentication; trusted networks only)",
    )

    return parser



def _resolve_config_path(args: argparse.Namespace) -> str:
    path = getattr(args, "config", None)
    if path:
        return path
    for candidate in ("config.toml", "config.example.toml"):
        if Path(candidate).exists():
            return candidate
    raise ConfigError("No configuration file found")


def _read_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _write_json(path: str | None, payload: object) -> None:
    text = json.dumps(payload, indent=2, sort_keys=True, default=_json_default)
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


def _json_default(value):
    if hasattr(value, "item"):
        try:
            return value.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (set, tuple)):
        return list(value)
    return str(value)


def _registry_path(args: argparse.Namespace) -> str:
    return getattr(args, "db", None) or os.environ.get(
        "APEX_REGISTRY_PATH", "data/apex_registry.sqlite3"
    )


def _dataset_from_report(report: dict, *, source: str) -> dict:
    data = report.get("data") or {}
    if not isinstance(data, dict):
        data = {}
    return {
        "source": source,
        "symbol": data.get("symbol"),
        "timeframe": data.get("timeframe"),
        "start_ms": data.get("start_ms"),
        "end_ms": data.get("end_ms"),
        "rows": data.get("rows"),
        "first_timestamp": data.get("first_timestamp"),
        "last_timestamp": data.get("last_timestamp"),
        "store_path": data.get("store_path"),
        "fingerprint": data.get("fingerprint"),
    }


def _cmd_registry(args: argparse.Namespace) -> int:
    command = args.registry_command
    if command == "init":
        with ExperimentRegistry(_registry_path(args)) as registry:
            print(json.dumps({"ok": True, "db": str(registry.path)}, sort_keys=True))
        return 0

    if command == "create":
        with ExperimentRegistry(_registry_path(args)) as registry:
            experiment_id = registry.create_experiment(
                args.name, description=args.description, owner=args.owner
            )
        print(json.dumps({"ok": True, "experiment_id": experiment_id}, sort_keys=True))
        return 0

    if command == "record":
        with ExperimentRegistry(_registry_path(args)) as registry:
            experiment_id = registry.experiment_id(args.experiment)
            run_id = registry.record_run(
                experiment_id,
                config=_read_json(args.config_file),
                metrics=_read_json(args.metrics_file),
                dataset=_read_json(args.dataset_file),
                status=args.status,
                notes=args.notes,
                seed=args.seed,
                parent_run_id=args.parent,
                run_id=args.run_id,
                recorded_by=args.recorded_by,
            )
        print(json.dumps({"ok": True, "run_id": run_id}, sort_keys=True))
        return 0

    if command == "run":
        with ExperimentRegistry(_registry_path(args)) as registry:
            report = _read_json(args.report)
            if not isinstance(report, dict):
                raise ValueError("report must be a JSON object")
            config = report.get("config")
            metrics = report.get("metrics")
            dataset = report.get("dataset")
            if not isinstance(config, dict):
                config = {"run_id": report.get("run_id"), "strategy": report.get("strategy")}
            if not isinstance(metrics, dict):
                metrics = report.get("summary") or {}
            if not isinstance(dataset, dict):
                raise ValueError("report is missing a dataset provenance mapping")
            experiment_id = registry.ensure_experiment(
                args.experiment, description=args.description, owner=args.owner
            )
            run_id = registry.record_run(
                experiment_id,
                config=config,
                metrics=metrics,
                dataset=dataset,
                status=args.status,
                notes=args.notes,
                seed=args.seed,
                parent_run_id=args.parent,
                run_id=args.run_id,
                recorded_by=args.recorded_by,
            )
        print(json.dumps({"ok": True, "run_id": run_id}, sort_keys=True))
        return 0

    if command == "list":
            with ExperimentRegistry(_registry_path(args)) as registry:
                if args.experiment:
                    try:
                        experiment_id = registry.get_experiment(args.experiment)["id"]
                    except RegistryError as exc:
                        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
                        return 1
                    runs = registry.list_runs(
                        experiment_id=experiment_id, status=args.status, limit=args.limit
                    )
                else:
                    runs = registry.list_runs(status=args.status, limit=args.limit)
            _write_json(None, [run.to_dict() for run in runs])
            return 0

    if command == "show":
        with ExperimentRegistry(_registry_path(args)) as registry:
            record = registry.get_run(args.run_id)
        print(json.dumps(record.to_dict(), indent=2, sort_keys=True))
        return 0

    if command == "compare":
        with ExperimentRegistry(_registry_path(args)) as registry:
            payload = registry.compare(args.run_ids)
        _write_json(args.out, payload)
        return 0

    if command == "promote":
        with ExperimentRegistry(_registry_path(args)) as registry:
            promotion = registry.promote(
                args.run_id,
                approved_by=args.by,
                approval_ref=args.ref,
                reason=args.reason,
            )
        print(json.dumps(promotion.__dict__, indent=2, sort_keys=True))
        return 0

    print(f"error: unknown registry command: {command}", file=sys.stderr)
    return 2


def cmd_init(args: argparse.Namespace) -> int:
    for directory in ("data", "logs", "reports"):
        Path(directory).mkdir(parents=True, exist_ok=True)
    print(json.dumps({"ok": True, "created": ["data", "logs", "reports"]}, sort_keys=True))
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    try:
        config_path = _resolve_config_path(args)
        config = load_config(config_path)
        assert_safety(config)
    except (ConfigError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 2
    report = {
        "ok": True,
        "mode": "paper",
        "exchange": config.exchange.id,
        "market_type": config.exchange.market_type,
        "public_only": config.exchange.public_only,
        "live_enabled": config.paper.live_enabled,
        "version": "0.1.0",
        "config": str(Path(config_path).resolve()),
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def _load_for_backtest(args: argparse.Namespace):
    config_path = _resolve_config_path(args)
    config = load_config(config_path)
    assert_safety(config)
    return config


def _synthetic_panel(args: argparse.Namespace):
    bars = synthetic_bars(bars=args.bars, symbol=args.symbol, timeframe=args.timeframe)
    panel = build_panel(bars)
    if args.strategy == "momentum":
        fn = make_strategy("momentum", lookback=args.lookback)
        min_bars = args.lookback
    else:
        fn = make_strategy("equal_weight")
        min_bars = 0
    return panel, fn, min_bars


def _backtest_result(args: argparse.Namespace):
    panel, fn, min_bars = _synthetic_panel(args)
    return run_backtest(
        panel,
        fn,
        initial_equity=args.initial_equity,
        strategy_name=args.strategy,
        strategy_version="1.0.0",
        min_bars=min_bars,
    )


def cmd_run(args: argparse.Namespace) -> int:
    """Run a clearly labeled synthetic paper backtest."""
    try:
        _load_for_backtest(args)
        result = _backtest_result(args)
    except (ConfigError, OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 2 if isinstance(exc, ConfigError) else 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 1

    print(
        json.dumps(
            {
                "ok": True,
                "synthetic": True,
                "mode": "paper",
                "strategy": args.strategy,
                "lookback": args.lookback if args.strategy == "momentum" else None,
                "bars": args.bars,
                "timeframe": args.timeframe,
                "symbol": args.symbol,
                "final_equity": float(result.final_equity),
                "total_return": float(result.total_return),
                "sharpe": result.metrics.get("sharpe"),
                "max_drawdown": result.metrics.get("max_drawdown"),
                "trade_count": len(result.trades),
            },
            sort_keys=True,
        )
    )
    return 0


def cmd_backtest(args: argparse.Namespace) -> int:
    try:
        _load_for_backtest(args)
        result = _backtest_result(args)
    except (ConfigError, OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 2 if isinstance(exc, ConfigError) else 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 1

    try:
        panel = build_panel(
            synthetic_bars(bars=args.bars, symbol=args.symbol, timeframe=args.timeframe)
        )
        payload = {
            "status": "COMPLETED",
            "synthetic": True,
            "mode": "paper",
            "run_id": result.run_id,
            "strategy": args.strategy,
            "config": result.config,
            "metrics": result.metrics,
            "summary": result.summary(),
            "data_quality": result.data_quality,
            "dataset": panel.provenance,
            "artifacts": {"report": str(Path(args.out))},
        }
        _write_json(args.out, payload)
        print(json.dumps({"ok": True, "run_id": result.run_id, "out": str(Path(args.out))}, sort_keys=True))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 1
    return 0


def _synthetic_config(config: Any, bars: int) -> Any:
    timeframe_ms = _timeframe_ms(config.data.default_timeframe)
    start = config.research.start
    end = start + timedelta(seconds=bars * timeframe_ms / 1000.0)
    n_folds = max(2, min(int(config.research.n_folds), 2))
    min_train = min(int(config.research.min_train_bars), max(20, bars // 10))
    research = replace(
        config.research,
        start=start,
        end=end,
        n_folds=n_folds,
        min_train_bars=min_train,
    )
    return replace(config, research=research)


def cmd_agent_run(args: argparse.Namespace) -> int:
    """Run the paper-only agent and print a machine-readable report."""
    try:
        agent = ResearchAgent(
            experiment=args.experiment,
            strategy=args.strategy,
            symbols=tuple(args.symbols),
            timeframe=args.timeframe,
            bars=args.bars,
            lookback=args.lookback,
            initial_equity=args.initial_equity,
            fee_bps=args.fee_bps,
            spread_bps=args.spread_bps,
            slippage_bps=args.slippage_bps,
            max_weight=args.max_weight,
            max_leverage=args.max_leverage,
            seed=args.seed,
            n_bootstraps=args.n_bootstraps,
            alpha=args.alpha,
            registry_path=args.db or DEFAULT_REGISTRY_PATH,
        )
        report = agent.run()
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True, default=str))
        return 0 if report.ok else 1
    except (AgentError, ValueError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 2


def cmd_api(args: argparse.Namespace) -> int:
    # allow_remote is only forwarded when explicitly opted in, keeping
    # the default call shape (and its loopback-only refusal in run_api).
    # argparse store_true always yields a bool; anything else (a config
    # string such as "false" plumbed into a hand-built namespace) is
    # refused, never read as consent (H2).
    allow_remote = getattr(args, "allow_remote", False)
    kwargs: dict[str, Any] = {}
    try:
        if not isinstance(allow_remote, bool):
            raise ValueError(f"allow_remote must be a bool, got {allow_remote!r}")
        if allow_remote:
            kwargs["allow_remote"] = True
        return run_api(
            host=args.host,
            port=args.port,
            registry_path=args.db or DEFAULT_REGISTRY_PATH,
            **kwargs,
        )
    except (ValueError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 2


def cmd_research(args: argparse.Namespace) -> int:
    # argparse store_true always yields a bool; a truthy non-bool such
    # as "false" in a hand-built namespace is refused rather than
    # coerced, same strict-bool opt-in rule as allow_remote (H2 audit).
    synthetic = getattr(args, "synthetic", False)
    if not isinstance(synthetic, bool):
        print(
            json.dumps(
                {"ok": False, "error": f"synthetic must be a bool, got {synthetic!r}"},
                sort_keys=True,
            )
        )
        return 2
    try:
        config_path = _resolve_config_path(args)
        config = load_config(config_path)
        assert_safety(config)
    except (ConfigError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 2

    try:
        if synthetic:
            bars = int(args.bars or 2000)
            if bars < 1000:
                raise ValueError("--bars with --synthetic must be at least 1000")
            config = _synthetic_config(config, bars)
            out_dir = Path(args.out).parent / (Path(args.out).stem + "_artifacts")
            report = run_research(
                config,
                client=SyntheticMarketDataClient(
                    symbol=config.data.default_symbol,
                    timeframe=config.data.default_timeframe,
                ),
                store=LocalDataStore(":memory:"),
                out_dir=out_dir,
                model_name=args.model,
                config_path=config_path,
            )
            report["data"]["source"] = "synthetic"
            report["data"]["store_path"] = ":memory:"
        else:
            out_dir = Path(args.out).parent / (Path(args.out).stem + "_artifacts")
            report = run_research(
                config,
                out_dir=out_dir,
                model_name=args.model,
                config_path=config_path,
            )
        report["dataset"] = _dataset_from_report(
            report, source="synthetic" if synthetic else "exchange"
        )
        write_research_report(report, args.out)
        print(
            json.dumps(
                {
                    "ok": True,
                    "synthetic": synthetic,
                    "out": str(Path(args.out)),
                    "run_id": report.get("run_id"),
                    "rows": report.get("data", {}).get("rows"),
                    "metrics": report.get("metrics"),
                },
                sort_keys=True,
                default=_json_default,
            )
        )
    except (ResearchError, ValueError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 1
    return 0


def _parse_iso_ms(value: str) -> int:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a timezone (use Z or +00:00)")
    return int(parsed.timestamp() * 1000)


def cmd_data_fetch(args: argparse.Namespace) -> int:
    try:
        config_path = _resolve_config_path(args)
        config = load_config(config_path)
        assert_safety(config)
        start_ms = _parse_iso_ms(args.start)
        end_ms = _parse_iso_ms(args.end)
        symbol = args.symbol or config.data.default_symbol
        timeframe = args.timeframe or config.data.default_timeframe
        store = LocalDataStore(args.store or config.data.store_path)
        client = PublicMarketDataClient()
        bars = ensure_bars(
            client,
            store,
            symbol,
            timeframe,
            start_ms,
            end_ms,
            download_limit=args.download_limit or config.data.download_limit,
            max_pages=100,
        )
        print(
            json.dumps(
                {
                    "ok": True,
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "rows": len(bars),
                    "first_timestamp": int(bars["timestamp"].min()),
                    "last_timestamp": int(bars["timestamp"].max()),
                    "store_path": str(store.path),
                },
                sort_keys=True,
            )
        )
    except (ConfigError, OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "doctor":
        return cmd_doctor(args)
    if args.command == "registry":
        return _cmd_registry(args)
    if args.command == "init":
        return cmd_init(args)
    if args.command == "run":
        return cmd_run(args)
    if args.command == "backtest":
        return cmd_backtest(args)
    if args.command == "agent":
        if args.agent_command == "run":
            return cmd_agent_run(args)
    if args.command == "api":
        return cmd_api(args)
    if args.command == "research":
        return cmd_research(args)
    if args.command == "data":
        if args.data_command == "fetch":
            return cmd_data_fetch(args)
        print(f"error: unknown data command: {args.data_command}", file=sys.stderr)
        return 2
    print(f"error: unknown command: {args.command}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
