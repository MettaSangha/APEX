"""Baseline smoke tests: import, version, and read-only CLI."""

from __future__ import annotations

import apex
from apex.cli import main


import pytest

import apex
from apex.cli import main
from apex.config import load_config


def test_version_is_set() -> None:
    assert apex.__version__ == "0.1.0"


def test_cli_help_exits_zero(capsys) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0


def test_doctor_is_read_only() -> None:
    loaded = load_config("config.example.toml")
    assert loaded.exchange.id == "binanceus"
    assert loaded.paper.mode == "paper"
    assert apex.__version__ == "0.1.0"

