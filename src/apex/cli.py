"""APEX command-line interface.

The CLI is intentionally small in the baseline. Public-data and paper
subcommands are added as the system is implemented; the baseline must
never contact the network.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import ConfigError, load_config
from .safety import assert_safety


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="apex", description="APEX v2 paper-trading research harness")
    parser.add_argument("--version", action="version", version="apex 0.1.0")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("doctor", help="Read-only local health check")
    sub.add_parser("init", help="Create local runtime directories")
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
    parser.print_error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
