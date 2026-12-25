"""Allow `python -m gitpulse` execution."""

from gitpulse.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
