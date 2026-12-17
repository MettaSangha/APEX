"""Run the gateway child with a fake exchange scenario."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from apex.data.gateway import run_server

from gateway_fakes import FakeExchange


def main() -> int:
    if len(sys.argv) != 2:
        return 2
    scenario_path = Path(sys.argv[1])
    scenario = json.loads(scenario_path.read_text(encoding="utf-8"))
    return run_server(FakeExchange(scenario))


if __name__ == "__main__":
    raise SystemExit(main())