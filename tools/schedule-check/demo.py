#!/usr/bin/env python3
"""Runnable demo for schedule_check.py using fictional files in examples/."""

from __future__ import annotations

from pathlib import Path
import sys

import schedule_check


def run_demo() -> int:
    here = Path(__file__).resolve().parent
    examples_dir = here / "examples"

    args = [
        "--launchd-dir",
        str(examples_dir / "launchd"),
        "--crontab",
        str(examples_dir / "crontab.txt"),
        "--status-file",
        str(examples_dir / "status.json"),
        "--log-dir",
        str(examples_dir / "logs"),
        "--base-dir",
        str(examples_dir),
        "--now",
        "2026-12-01T12:00:00Z",
    ]
    if "--lang" in sys.argv:
        idx = sys.argv.index("--lang")
        if idx + 1 < len(sys.argv):
            args.extend(["--lang", sys.argv[idx + 1]])

    exit_code = schedule_check.main(args)
    print(f"[demo] schedule_check.py exit code: {exit_code}")
    return 0


if __name__ == "__main__":
    sys.exit(run_demo())
