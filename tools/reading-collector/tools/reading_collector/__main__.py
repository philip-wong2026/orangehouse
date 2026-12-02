"""Allow running the package via `python3 -m tools.reading_collector`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
