"""Gateway child that also spawns a grandchild, for process-tree tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def _send(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def main() -> int:
    scenario = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    pid_path = scenario.get("pid_path")
    if pid_path:
        Path(pid_path).write_text(f"{os.getpid()}\n", encoding="utf-8")
    grandchild_path = scenario.get("grandchild_path")
    grandchild = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(600)"]
    )
    if grandchild_path:
        Path(grandchild_path).write_text(f"{grandchild.pid}\n", encoding="utf-8")

    for line in sys.stdin:
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = request.get("method")
        if method == "hello":
            _send(
                {
                    "id": request.get("id"),
                    "ok": True,
                    "result": {
                        "id": "binanceus",
                        "market_type": "spot",
                        "public_only": True,
                    },
                }
            )
        elif method == "fetch_ohlcv":
            _send(
                {
                    "id": request.get("id"),
                    "ok": True,
                    "result": scenario.get("ohlcv", {}).get("rows", []),
                }
            )
        else:
            _send(
                {
                    "id": request.get("id"),
                    "ok": False,
                    "error": {
                        "code": "method_not_allowed",
                        "message": "adversarial child",
                    },
                }
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())