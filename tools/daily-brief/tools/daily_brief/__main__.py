"""Allow running via `python3 -m tools.daily_brief`."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
