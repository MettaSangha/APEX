"""Abrupt-exit helper: starts a client, uses it, then exits without cleanup."""

from __future__ import annotations

import json
import os
import sys

from apex.data import PublicMarketDataClient


def main() -> int:
    scenario_path = sys.argv[1]
    child_path = sys.argv[2]
    scenario = json.loads(open(scenario_path, encoding="utf-8").read())
    client = PublicMarketDataClient(
        gateway_command=[sys.executable, child_path, scenario_path],
        max_attempts=1,
        request_timeout=30.0,
    )
    frame = client.fetch_ohlcv("BTC/USD", "1h", limit=1)
    if len(frame) != 1:
        return 3
    # Deliberately skip close()/__del__ cleanup: the OS must reclaim the
    # process tree when this helper exits.
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())