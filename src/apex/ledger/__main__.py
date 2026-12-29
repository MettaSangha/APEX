"""Module entry point: python -m apex.ledger <command> [...]."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())