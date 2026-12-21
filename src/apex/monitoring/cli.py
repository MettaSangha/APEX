"""CLI for read-only manifest/baseline degradation checks.

Exit codes: 0 ok, 1 degraded, 3 insufficient_data, 2 usage/input error.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from apex.monitoring.degradation import DegradationReport
from apex.monitoring.manifest import check_manifest_files

EXIT_OK = 0
EXIT_DEGRADED = 1
EXIT_INSUFFICIENT = 3
EXIT_ERROR = 2

_EXIT_CODES = {
    "ok": EXIT_OK,
    "degraded": EXIT_DEGRADED,
    "insufficient_data": EXIT_INSUFFICIENT,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m apex.monitoring",
        description="Check a cycle manifest against a baseline snapshot (read-only).",
    )
    parser.add_argument("manifest", help="path to a cycle manifest JSON")
    parser.add_argument("baseline", help="path to a baseline snapshot JSON")
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit a single JSON object instead of human-readable text",
    )
    parser.add_argument(
        "--alert-log",
        metavar="PATH",
        help="append a JSONL alert record when the status is not ok (or with --always-alert)",
    )
    parser.add_argument(
        "--always-alert",
        action="store_true",
        help="also write an alert record when the status is ok",
    )
    parser.add_argument(
        "--max-log-bytes",
        type=int,
        default=0,
        metavar="N",
        help="rotate the alert log to PATH.1 when it reaches N bytes (0 disables)",
    )
    parser.add_argument(
        "--log-backups",
        type=int,
        default=1,
        metavar="N",
        help="number of rotated alert-log backups to keep (default 1)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.max_log_bytes < 0:
        print("error: --max-log-bytes must be >= 0", file=sys.stderr)
        return EXIT_ERROR
    if args.log_backups < 1:
        print("error: --log-backups must be >= 1", file=sys.stderr)
        return EXIT_ERROR
    try:
        report = check_manifest_files(Path(args.manifest), Path(args.baseline))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    _emit(report, args.json)
    if args.alert_log and (args.always_alert or report.status != "ok"):
        try:
            _append_alert(
                args.alert_log,
                args.manifest,
                args.baseline,
                report,
                args.max_log_bytes,
                args.log_backups,
            )
        except OSError as exc:
            print(f"error: could not write alert log: {exc}", file=sys.stderr)
            return EXIT_ERROR
    return _EXIT_CODES.get(report.status, EXIT_ERROR)


def _emit(report: DegradationReport, as_json: bool) -> None:
    payload = {
        "status": report.status,
        "reasons": list(report.reasons),
        "evaluated": list(report.evaluated),
    }
    if as_json:
        print(json.dumps(payload, sort_keys=True))
    else:
        print(f"status: {report.status}")
        for reason in report.reasons:
            print(f"  - {reason}")


def _rotate_if_needed(target: Path, max_bytes: int, backups: int) -> None:
    if max_bytes <= 0 or backups < 1:
        return
    if not (target.exists() and target.stat().st_size >= max_bytes):
        return
    suffix = target.suffix
    stem = target.name[: -len(suffix)] if suffix else target.name
    oldest = target.with_name(f"{stem}{suffix}.{backups}")
    if oldest.exists():
        oldest.unlink()
    for index in range(backups - 1, 0, -1):
        src = target.with_name(f"{stem}{suffix}.{index}")
        if src.exists():
            src.replace(target.with_name(f"{stem}{suffix}.{index + 1}"))
    target.replace(target.with_name(f"{stem}{suffix}.1"))


def _append_alert(
    path: str,
    manifest: str,
    baseline: str,
    report: DegradationReport,
    max_bytes: int = 0,
    backups: int = 1,
) -> None:
    target = Path(path)
    _rotate_if_needed(target, max_bytes, backups)
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "manifest": manifest,
        "baseline": baseline,
        "status": report.status,
        "reasons": list(report.reasons),
        "evaluated": list(report.evaluated),
    }
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
