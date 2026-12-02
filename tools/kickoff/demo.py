#!/usr/bin/env python3
"""Runnable demo for kickoff.py.

Run from tools/kickoff/:
    python3 -B demo.py
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile
from typing import List, Optional


def run_case(
    title: str,
    args: List[str],
    cwd: Path,
    expect_zero: bool,
    display_cmd: Optional[str] = None,
) -> bool:
    print("=" * 68)
    print(f"DEMO: {title}")
    shown = display_cmd if display_cmd is not None else f"python3 -B kickoff.py {' '.join(args)}"
    print(f"CMD : {shown}")
    print("-" * 68)
    proc = subprocess.run(
        [sys.executable, "-B", "kickoff.py", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )
    if proc.stdout:
        print(proc.stdout.rstrip())
    if proc.stderr:
        print(proc.stderr.rstrip())
    print(f"[exit code: {proc.returncode}]")
    print()
    return (proc.returncode == 0) if expect_zero else (proc.returncode != 0)


def make_incomplete_space() -> Path:
    """Create a fresh temporary space missing rules/iron-rules.md (no deletion)."""
    tmp = Path(tempfile.mkdtemp(prefix="kickoff_demo_missing_"))
    (tmp / "rules").mkdir(parents=True, exist_ok=True)
    (tmp / "projects" / "demo").mkdir(parents=True, exist_ok=True)
    (tmp / "rules" / "index.md").write_text("# Rule Directory\n- iron rules\n", encoding="utf-8")
    (tmp / "projects" / "demo" / "rules.md").write_text("# Demo Rules\n1. Stay local.\n", encoding="utf-8")
    (tmp / "projects" / "demo" / "README.md").write_text(
        "# Demo\n\n## Current Status\n\n- Ready for check.\n",
        encoding="utf-8",
    )
    (tmp / "tasks.json").write_text("[]\n", encoding="utf-8")
    return tmp


def main() -> int:
    here = Path(__file__).resolve().parent

    ok1 = run_case(
        "1. Normal session kickoff (matching prompt version)",
        ["demo", "--space", "examples", "--prompt-version", "3"],
        cwd=here,
        expect_zero=True,
    )
    ok2 = run_case(
        "2. Prompt version mismatch warning",
        ["demo", "--space", "examples", "--prompt-version", "1"],
        cwd=here,
        expect_zero=True,
    )

    broken_space = make_incomplete_space()
    ok3 = run_case(
        "3. Missing required file (stops with non-zero exit code)",
        ["demo", "--space", str(broken_space)],
        cwd=here,
        expect_zero=False,
        display_cmd="python3 -B kickoff.py demo --space <fresh-temp-incomplete-space>",
    )

    print("=" * 68)
    print("AI Project Instruction One-Liner:")
    print(
        "  At the start of every session, run `python3 tools/kickoff/kickoff.py <project> "
        "--space ~/your-space --prompt-version 3`, echo the Verification Code, and stop if it exits non-zero."
    )
    print("=" * 68)

    if ok1 and ok2 and ok3:
        print("All 3 demo scenarios behaved as expected.")
        return 0
    print("One or more demo scenarios failed.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
