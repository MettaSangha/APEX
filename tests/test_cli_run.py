"""Regression tests for the paper-only synthetic CLI run path."""

from __future__ import annotations

import json
from typing import Any

from apex.cli import DEFAULT_REGISTRY_PATH, build_parser, main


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


def test_readme_quick_start_backtest_and_research_commands_are_valid() -> None:
    parser = build_parser()
    parser.parse_args(["backtest", "--strategy", "momentum", "--out", "reports/synthetic.json"])
    parser.parse_args(["research", "--synthetic", "--out", "reports/research.json"])


def test_cli_api_dispatches_to_server(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_run_api(host: str, port: int, registry_path: str) -> int:
        captured["host"] = host
        captured["port"] = port
        captured["registry_path"] = registry_path
        return 0

    monkeypatch.setattr("apex.cli.run_api", fake_run_api)

    assert main(["api", "--host", "127.0.0.1", "--port", "8123", "--db", "r.sqlite3"]) == 0
    assert captured == {
        "host": "127.0.0.1",
        "port": 8123,
        "registry_path": "r.sqlite3",
    }


def test_cli_api_defaults_to_registry_path(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_run_api(host: str, port: int, registry_path: str) -> int:
        captured["host"] = host
        captured["port"] = port
        captured["registry_path"] = registry_path
        return 0

    monkeypatch.setattr("apex.cli.run_api", fake_run_api)

    assert main(["api"]) == 0
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 8000
    assert captured["registry_path"] == DEFAULT_REGISTRY_PATH

def test_backtest_writes_report(tmp_path, capsys) -> None:
    out = tmp_path / "report.json"
    assert main(["backtest", "--out", str(out), "--bars", "120"]) == 0
    payload = json.loads(out.read_text())
    assert payload["status"] == "COMPLETED"
    assert payload["synthetic"] is True
    assert payload["artifacts"]["report"] == str(out)


def test_cli_research_synthetic_writes_report(tmp_path, capsys) -> None:
    out = tmp_path / "research.json"
    payload = _run_json(capsys, ["research", "--synthetic", "--bars", "1000", "--out", str(out)])
    assert payload["ok"] is True
    assert payload["synthetic"] is True
    assert payload["rows"] >= 1000
    saved = json.loads(out.read_text())
    assert saved["status"] == "ok"
    assert saved["data"]["source"] == "synthetic"
    assert saved["data"]["rows"] == payload["rows"]
