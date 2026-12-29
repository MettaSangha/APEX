"""Guards against silently testing a different source tree.

A stale editable install (e.g. one pointing at a sibling worktree) installs a
meta-path finder ahead of ``sys.path``.  Without this guard, collection errors
or passes can come from code that is not in this checkout.
"""

from __future__ import annotations

from pathlib import Path

import apex


def test_apex_resolves_to_this_checkout() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    expected = (repo_root / "src" / "apex" / "__init__.py").resolve()
    assert Path(apex.__file__).resolve() == expected, (
        f"apex imported from {apex.__file__}, expected {expected}; "
        "a stale editable install is shadowing this checkout"
    )


def test_resume_identity_error_exported() -> None:
    # WS-3: the public contract tests import this name.  A missing symbol is a
    # collection error, so pin it here with a readable message.
    from apex.tournament.pipeline import ResumeIdentityError  # noqa: F401


def test_research_cost_backtest_importable() -> None:
    # Recent work added this module; it must be part of the checkout, not a
    # sibling tree.
    from apex.research.backtest import evaluate_long_only  # noqa: F401