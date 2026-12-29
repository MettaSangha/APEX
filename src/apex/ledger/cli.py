"""Command-line interface for the APEX research ledger."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .ledger import BudgetExceeded, Ledger, LedgerError


def _dump(value: object) -> None:
    # ASCII-only JSON keeps the CLI byte-stable across platforms: a raw
    # non-ASCII snippet (e.g. the FTS ellipsis U+2026) would otherwise be
    # encoded as cp1252 0x85 on Windows and corrupt the parent's UTF-8 decode.
    print(json.dumps(value, indent=2, default=str, ensure_ascii=True))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="apex.ledger", description=__doc__)
    parser.add_argument("--ledger", default="data/research_ledger.sqlite3")
    sub = parser.add_subparsers(dest="command", required=True)

    def _add_ledger_option(subparser: argparse.ArgumentParser) -> None:
        # Accept --ledger before or after the subcommand; SUPPRESS preserves
        # the top-level value when the option is not repeated.
        subparser.add_argument(
            "--ledger",
            default=argparse.SUPPRESS,
            help="path to the ledger database",
        )

    search = sub.add_parser("search", help="BM25 search the ledger")
    _add_ledger_option(search)
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--study")
    search.add_argument("--kind")

    stats = sub.add_parser("stats", help="ledger counts and budget status")
    _add_ledger_option(stats)
    stats.add_argument("--study")

    verify = sub.add_parser("verify", help="verify the hash chain and integrity")
    _add_ledger_option(verify)
    verify.add_argument("--expect-ok", action="store_true", help="exit 1 when verification fails")

    neighbors = sub.add_parser("neighbors", help="graph neighbors of an event")
    _add_ledger_option(neighbors)
    neighbors.add_argument("event_id")
    neighbors.add_argument("--depth", type=int, default=1)
    neighbors.add_argument("--relation")

    args = parser.parse_args(argv)
    ledger_path = Path(args.ledger)

    try:
        with Ledger(ledger_path) as ledger:
            if args.command == "search":
                _dump(
                    ledger.search(
                        args.query,
                        limit=args.limit,
                        study_id=args.study,
                        kind=args.kind,
                    )
                )
                return 0
            if args.command == "stats":
                payload = {
                    "path": str(ledger_path),
                    "events": ledger._conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"],
                    "trials": ledger._conn.execute("SELECT COUNT(*) AS n FROM trials").fetchone()["n"],
                    "edges": ledger._conn.execute("SELECT COUNT(*) AS n FROM edges").fetchone()["n"],
                }
                if args.study:
                    payload["budget_status"] = ledger.budget_status(args.study)
                _dump(payload)
                return 0
            if args.command == "verify":
                result = ledger.verify()
                _dump(result)
                if args.expect_ok and not result["ok"]:
                    return 1
                return 0 if result["ok"] else 1
            if args.command == "neighbors":
                _dump(ledger.neighbors(args.event_id, depth=args.depth, relation=args.relation))
                return 0
    except BudgetExceeded as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2
    except (LedgerError, KeyError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())