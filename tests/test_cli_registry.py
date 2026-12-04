import json

from apex.cli import main


def _write_report(path):
    path.write_text(
        json.dumps(
            {
                "config": {"strategy": "momentum", "lookback": 20},
                "metrics": {"final_equity": 10000.0, "total_return": 0.0},
                "dataset": {
                    "source": "synthetic",
                    "symbol": "BTC/USD",
                    "timeframe": "1h",
                    "start_ms": 0,
                    "end_ms": 1,
                    "rows": 2,
                },
            }
        ),
        encoding="utf-8",
    )


def test_registry_list_resolves_experiment_name(tmp_path, capsys):
    db = tmp_path / "registry.sqlite3"
    report = tmp_path / "report.json"
    _write_report(report)

    assert main(["registry", "run", str(report), "--experiment", "apex-test", "--db", str(db)]) == 0
    run_output = json.loads(capsys.readouterr().out)
    assert run_output["ok"] is True
    assert main(["registry", "list", "--experiment", "apex-test", "--db", str(db)]) == 0

    runs = json.loads(capsys.readouterr().out)
    assert len(runs) == 1
    assert runs[0]["experiment_name"] == "apex-test"


def test_registry_list_unknown_experiment_returns_error(tmp_path, capsys):
    db = tmp_path / "registry.sqlite3"
    assert main(["registry", "list", "--experiment", "missing", "--db", str(db)]) == 1
    captured = capsys.readouterr()
    assert "missing" in captured.err + captured.out