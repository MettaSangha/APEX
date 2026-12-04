"""Helpers for reproducible-experiment comparisons.

Cycle identifiers, timestamps, and registry run IDs are execution metadata.
They must not make two substantively identical runs look different.
"""

from __future__ import annotations

from typing import Any

_VOLATILE_KEYS = frozenset(
    {
        "run_id",
        "registry_run_id",
        "cycle_id",
        "started_at",
        "completed_at",
    }
)
_VOLATILE_CONFIG_KEYS = frozenset({"output_dir", "registry_path"})


def _format_path(path: tuple[str, ...]) -> str:
    out = ""
    for part in path:
        if part.startswith("["):
            out += part
        else:
            out = f"{out}/{part}" if out else part
    return out


def normalise_for_comparison(value: Any, path: tuple[str, ...] = ()) -> Any:
    """Return a deep copy without cycle-specific identifiers and timestamps."""

    if isinstance(value, dict):
        normalised: dict[str, Any] = {}
        for key, child in value.items():
            key_text = str(key)
            child_path = path + (key_text,)
            if key_text in _VOLATILE_KEYS:
                continue
            if (
                child_path[-2:] == ("config", key_text)
                and key_text in _VOLATILE_CONFIG_KEYS
            ):
                continue
            normalised[key_text] = normalise_for_comparison(child, child_path)
        return normalised
    if isinstance(value, list):
        return [
            normalise_for_comparison(child, path + (f"[{index}]",))
            for index, child in enumerate(value)
        ]
    return value


def diff_paths(left: Any, right: Any, path: tuple[str, ...] = ()) -> list[str]:
    """Return the paths at which two JSON-like values differ."""

    if type(left) is not type(right):
        return [_format_path(path)]
    if isinstance(left, dict):
        diffs: list[str] = []
        for key in sorted(set(left) | set(right), key=str):
            child_path = path + (str(key),)
            if key not in left or key not in right:
                diffs.append(_format_path(child_path))
            else:
                diffs.extend(diff_paths(left[key], right[key], child_path))
        return diffs
    if isinstance(left, list):
        if len(left) != len(right):
            return [
                _format_path(path) + f" (length {len(left)} != {len(right)})"
            ]
        diffs = []
        for index, (left_item, right_item) in enumerate(zip(left, right)):
            diffs.extend(
                diff_paths(
                    left_item,
                    right_item,
                    path + (f"[{index}]",),
                )
            )
        return diffs
    return [] if left == right else [_format_path(path)]