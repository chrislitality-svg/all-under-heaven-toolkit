"""Allow ``python -m twkit``."""

from twkit.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
