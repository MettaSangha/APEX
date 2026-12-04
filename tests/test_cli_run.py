"""Regression tests for the paper-only synthetic CLI run path."""

from __future__ import annotations

import json
from typing import Any

from apex.cli import build_parser, main


def _run_json(capsys, argv: list[str]) -> dict[str, Any]:
    exit_code = main(argv)
    captured = capsys.readouterr().out
    assert exit_code == 0
    lines = [line for line in captured.splitlines() if line.strip()]
    payload = json.loads(lines[-1])
    assert payload["ok"] is True
    return payload


def test_cli_momentum_run_is_synthetic_paper_only(capsys) -> None:
    payload = _run_json(capsys, ["run", "--strategy", "momentum", "--lookback", "20", "--bars", "120"])
    assert payload["synthetic"] is True
    assert payload["mode"] == "paper"
    assert payload["final_equity"] > 0
    assert isinstance(payload["trade_count"], int)


def test_cli_equal_weight_run_is_synthetic_paper_only(capsys) -> None:
    payload = _run_json(capsys, ["run", "--strategy", "equal_weight", "--bars", "120"])
    assert payload["synthetic"] is True
    assert payload["mode"] == "paper"
    assert payload["final_equity"] > 0


def test_backtest_parser_keeps_output_option() -> None:
    args = build_parser().parse_args(["backtest", "--out", "reports/custom.json"])
    assert args.out == "reports/custom.json"

def test_backtest_writes_report(tmp_path, capsys) -> None:
    out = tmp_path / "report.json"
    assert main(["backtest", "--out", str(out), "--bars", "120"]) == 0
    payload = json.loads(out.read_text())
    assert payload["status"] == "COMPLETED"
    assert payload["synthetic"] is True
    assert payload["artifacts"]["report"] == str(out)
