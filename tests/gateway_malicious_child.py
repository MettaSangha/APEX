"""Malicious/gateway-adversarial child for parent-client tests.

The child answers hello with the valid public metadata, then replies to
fetch_ohlcv with a specific protocol violation. It never exposes an exchange.
"""

from __future__ import annotations

import json
import sys
import time

MODE = sys.argv[1] if len(sys.argv) > 1 else "malformed"


def send(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
    sys.stdout.flush()


for line in sys.stdin:
    try:
        request = json.loads(line)
    except json.JSONDecodeError:
        continue
    request_id = request.get("id")
    if request.get("method") == "hello":
        if MODE == "bool_id":
            send({"id": True, "ok": True, "result": {"id": "binanceus", "market_type": "spot", "public_only": True}})
            continue
        if MODE == "bad_hello":
            send(
                {
                    "id": request_id,
                    "ok": True,
                    "result": {
                        "id": "binance",
                        "market_type": "spot",
                        "public_only": True,
                    },
                }
            )
            continue
        send(
            {
                "id": request_id,
                "ok": True,
                "result": {
                    "id": "binanceus",
                    "market_type": "spot",
                    "public_only": True,
                },
            }
        )
        continue

    if MODE == "hang":
        time.sleep(60)
        continue
    if MODE == "exit":
        sys.exit(0)
    if MODE == "malformed":
        send(
            {
                "id": request_id,
                "ok": True,
                "result": {"unexpected": True},
                "extra": 0,
            }
        )
    elif MODE == "duplicate":
        sys.stdout.write(
            '{"id": %s, "id": %s, "ok": true, "result": []}\n'
            % (json.dumps(request_id), json.dumps(request_id))
        )
        sys.stdout.flush()
    elif MODE == "nan":
        sys.stdout.write(
            '{"id": %s, "ok": true, "result": NaN}\n' % json.dumps(request_id)
        )
        sys.stdout.flush()
    elif MODE == "unknown_id":
        send({"id": 999999, "ok": True, "result": []})
    elif MODE == "oversized":
        sys.stdout.write(
            '{"id": %s, "ok": true, "result": "%s"}\n'
            % (json.dumps(request_id), "a" * 200_000)
        )
        sys.stdout.flush()
    else:
        send(
            {
                "id": request_id,
                "ok": False,
                "error": {"code": "method_not_allowed", "message": "adversarial child"},
            }
        )