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
from pathlib import Path

from .config import ConfigError, load_config
from .registry import ExperimentRegistry
from .safety import assert_safety


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="apex", description="APEX v2 paper-trading research harness")
    parser.add_argument("--version", action="version", version="apex 0.1.0")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("doctor", help="Read-only local health check")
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

    return parser


def cmd_doctor(args: argparse.Namespace) -> int:
    try:
        config = load_config(args.config)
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
        "config": str(Path(args.config).resolve()),
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def _read_json(path: str) -> dict:
    import json as _json

    with open(path, "r", encoding="utf-8") as handle:
        return _json.load(handle)


def _write_json(path: str | None, payload: object) -> None:
    text = json.dumps(payload, indent=2, sort_keys=True)
    if path:
        Path(path).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


def _registry_path(args: argparse.Namespace) -> str:
    return getattr(args, "db", None) or os.environ.get(
        "APEX_REGISTRY_PATH", "data/apex_registry.sqlite3"
    )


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
            )
        print(json.dumps({"ok": True, "run_id": run_id}, sort_keys=True))
        return 0

    if command == "list":
        with ExperimentRegistry(_registry_path(args)) as registry:
            runs = registry.list_runs(
                args.experiment, status=args.status, limit=args.limit
            )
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

    print_error(f"Unknown registry command: {command}")
    return 2


def cmd_init(args: argparse.Namespace) -> int:
    for directory in ("data", "logs", "reports"):
        Path(directory).mkdir(parents=True, exist_ok=True)
    print(json.dumps({"ok": True, "created": ["data", "logs", "reports"]}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    parser.add_argument("--config", default="config.toml")
    args, _unknown = parser.parse_known_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "doctor":
        return cmd_doctor(args)
    if args.command == "init":
        return cmd_init(args)
    if args.command == "registry":
        return _cmd_registry(args)
    parser.print_error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
