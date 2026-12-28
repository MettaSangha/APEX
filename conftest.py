"""Pytest bootstrap: ensure the suite imports this checkout, not a stale install.

A stale editable install (for example one pointing at a sibling worktree)
registers a meta-path finder that wins over ``sys.path``.  pytest would then
collect against a different source tree, and pass/fail results would describe
code that is not in this repository -- silently.

This module neutralizes any ``apex`` resolver whose origin is outside
``<repo>/src`` and re-imports from this checkout.  It fails closed with an
explicit error if it cannot, rather than letting the suite run against the
wrong tree.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
SRC = REPO_ROOT / "src"
EXPECTED = (SRC / "apex" / "__init__.py").resolve()


_STANDARD_RESOLVERS = {"BuiltinImporter", "PathFinder", "FrozenImporter"}


def _is_standard(finder: object) -> bool:
    cls = type(finder)
    return cls.__name__ in _STANDARD_RESOLVERS or cls.__module__.startswith(
        "_frozen_importlib"
    )


def _claimed_origin(finder: object) -> str | None:
    try:
        spec = finder.find_spec("apex")  # type: ignore[attr-defined]
    except Exception:
        return None
    if spec is None:
        return None
    origin = getattr(spec, "origin", None)
    return str(Path(origin).resolve()) if origin else None


def _ensure_local_apex() -> None:
    if not EXPECTED.is_file():
        raise RuntimeError(f"repository source not found at {EXPECTED}")

    if str(SRC) in sys.path:
        sys.path.remove(str(SRC))
    sys.path.insert(0, str(SRC))

    removed: list[str] = []
    for finder in list(sys.meta_path):
        if _is_standard(finder):
            continue
        origin = _claimed_origin(finder)
        if origin is None:
            continue
        if origin != str(EXPECTED):
            sys.meta_path.remove(finder)
            removed.append(type(finder).__module__ + "." + type(finder).__name__)

    for name in [m for m in sys.modules if m == "apex" or m.startswith("apex.")]:
        del sys.modules[name]
    importlib.invalidate_caches()

    import apex as repo_apex

    actual = Path(repo_apex.__file__).resolve()
    if actual != EXPECTED:
        raise RuntimeError(
            "apex still resolves outside this checkout after bootstrap: "
            f"expected {EXPECTED}, got {actual}"
        )
    if removed:
        print(
            "[apex-conftest] bypassed shadow resolver(s) for 'apex': "
            + ", ".join(removed)
            + f"; using {actual}"
        )


_ensure_local_apex()