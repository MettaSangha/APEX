#!/usr/bin/env python3
"""Preflight health check for delegated subagent dispatch.

Probes the providers/models configured under ``fallback_providers`` in the
Hermes config and reports whether a dispatch can use the delegation tool or
must fall back to direct execution.

Safety properties:
  * never prints a credential;
  * never mutates the repository;
  * exits 0 when at least one provider is inference-ready,
    2 when none is, and 3 when no provider credentials are available.

Usage:
    python scripts/swarm_health_check.py [--config PATH] [--json]

The check is advisory for the human/lead: a non-zero exit means "do not
dispatch blind"; it is not a claim that direct execution is impossible.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request
from typing import Any

DEFAULT_CONFIG = pathlib.Path(
    os.environ.get("HERMES_HOME", pathlib.Path.home() / "AppData/Local/hermes")
) / "config.yaml"


def _load_config(path: pathlib.Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(text)
        return data if isinstance(data, dict) else {}
    except Exception:
        # Minimal fallback parser for the fallback_providers block.
        providers: list[dict[str, str]] = []
        in_block = False
        current: dict[str, str] = {}
        for line in text.splitlines():
            if line.strip() == "fallback_providers:":
                in_block = True
                continue
            if in_block:
                if line and not line.startswith(" "):
                    break
                stripped = line.strip()
                if stripped.startswith("- provider:"):
                    if current:
                        providers.append(current)
                    current = {"provider": stripped.split(":", 1)[1].strip()}
                elif current and ":" in stripped:
                    key, value = stripped.split(":", 1)
                    current[key.strip()] = value.strip().strip('"').strip("'")
        if current:
            providers.append(current)
        return {"fallback_providers": providers}


def _env_key(names: list[str]) -> str | None:
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    hermes_home = pathlib.Path(
        os.environ.get("HERMES_HOME", pathlib.Path.home() / "AppData/Local/hermes")
    )
    env_file = hermes_home / ".env"
    if not env_file.exists():
        return None
    wanted = set(names)
    for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() in wanted:
            return value.strip().strip('"').strip("'")
    return None


def _post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float = 20.0):
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, headers={**headers, "Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read(512)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(512)
    except Exception as exc:  # noqa: BLE001 - report the class, not the payload
        return 0, str(exc).encode("utf-8", errors="replace")


def _probe_openai_compatible(
    name: str, base_url: str, model: str, api_key: str | None, key_env: str | None
) -> dict[str, str]:
    if not api_key:
        return {"provider": name, "model": model, "status": "NO_CREDENTIAL"}
    status, body = _post_json(
        base_url.rstrip("/") + "/chat/completions",
        {
            "model": model,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
            "temperature": 0,
        },
        {"Authorization": f"Bearer {api_key}"},
    )
    return {
        "provider": name,
        "model": model,
        "status": "READY" if status == 200 else f"FAILED_HTTP_{status}",
        "detail": body[:120].decode("utf-8", errors="replace") if status != 200 else "ok",
    }


def _probe_openrouter(model: str, api_key: str | None) -> dict[str, str]:
    if not api_key:
        return {"provider": "openrouter", "model": model, "status": "NO_CREDENTIAL"}
    status, body = _post_json(
        "https://openrouter.ai/api/v1/chat/completions",
        {
            "model": model,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
            "temperature": 0,
        },
        {"Authorization": f"Bearer {api_key}"},
    )
    return {
        "provider": "openrouter",
        "model": model,
        "status": "READY" if status == 200 else f"FAILED_HTTP_{status}",
        "detail": body[:120].decode("utf-8", errors="replace") if status != 200 else "ok",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=pathlib.Path, default=DEFAULT_CONFIG)
    parser.add_argument("--json", action="store_true", help="emit JSON only")
    args = parser.parse_args()

    if not args.config.exists():
        print(f"CONFIG_MISSING {args.config}", file=sys.stderr)
        return 3

    config = _load_config(args.config)
    fallbacks = config.get("fallback_providers") or []
    if not fallbacks:
        print("NO_FALLBACK_PROVIDERS", file=sys.stderr)
        return 3

    results: list[dict[str, str]] = []
    for entry in fallbacks:
        provider = str(entry.get("provider", "unknown"))
        model = str(entry.get("model", ""))
        base_url = str(entry.get("base_url", "")).rstrip("/")
        if provider == "openrouter":
            key = _env_key(["OPENROUTER_API_KEY", "OPENROUTER_KEY"])
            results.append(_probe_openrouter(model, key))
        elif provider == "custom" and base_url:
            key_env = entry.get("key_env")
            key_names = [key_env] if key_env else []
            if "groq.com" in base_url:
                # The config uses a long Hermes-specific alias; the conventional
                # Groq variable is also present in .env. Probe both, never print.
                key_names.append("GROQ_API_KEY")
            key = _env_key([name for name in key_names if name])
            results.append(_probe_openai_compatible(provider, base_url, model, key, key_env))
        elif provider == "gemini":
            key = _env_key(["GOOGLE_API_KEY", "GEMINI_API_KEY"])
            if not key:
                results.append(
                    {"provider": provider, "model": model, "status": "NO_CREDENTIAL"}
                )
            else:
                status, body = _post_json(
                    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
                    {
                        "model": model,
                        "messages": [{"role": "user", "content": "ping"}],
                        "max_tokens": 1,
                        "temperature": 0,
                    },
                    {"Authorization": f"Bearer {key}"},
                )
                results.append(
                    {
                        "provider": provider,
                        "model": model,
                        "status": "READY" if status == 200 else f"FAILED_HTTP_{status}",
                        "detail": body[:120].decode("utf-8", errors="replace")
                        if status != 200
                        else "ok",
                    }
                )

    ready = [r for r in results if r["status"] == "READY"]
    dispatch = "DELEGATE" if ready else "DIRECT"
    if not any(r["status"] != "NO_CREDENTIAL" for r in results):
        dispatch = "DIRECT"
        reason = "NO_CREDENTIAL"
    elif ready:
        reason = "READY_PROBE"
    else:
        reason = "ALL_PROBES_FAILED"

    report = {
        "config": str(args.config),
        "dispatch": dispatch,
        "reason": reason,
        "providers": results,
    }
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"DISPATCH={dispatch} REASON={reason}")
        for row in results:
            print(
                f"  {row['provider']}/{row['model']}: {row['status']}"
                + (f" ({row['detail']})" if row.get("detail") and row["status"] != "READY" else "")
            )
    return 0 if ready else 2


if __name__ == "__main__":
    raise SystemExit(main())