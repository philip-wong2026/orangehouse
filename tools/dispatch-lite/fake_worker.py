#!/usr/bin/env python3
"""Deterministic fake worker adapter for local demos and tests.

Writes a fixed deliverable file and a fixed raw output log to --out-dir,
then prints a JSON summary to stdout. Makes no network calls and reads no secrets.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Optional, Sequence


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Fixed-output fake worker adapter.")
    parser.add_argument("--pool", required=True, help="Worker pool ID.")
    parser.add_argument("--task-id", required=True, help="Task ID.")
    parser.add_argument("--title", required=True, help="Task title.")
    parser.add_argument("--attempt", required=True, help="Attempt number.")
    parser.add_argument("--out-dir", required=True, help="Output directory.")
    args = parser.parse_args(argv)

    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    artifact_path = out_dir / f"{args.task_id}-attempt-{args.attempt}-artifact.md"
    raw_output_path = out_dir / f"{args.task_id}-attempt-{args.attempt}-raw-output.txt"

    artifact_content = (
        f"# Deliverable for {args.task_id} (attempt {args.attempt})\n\n"
        f"- Title: {args.title}\n"
        f"- Worker pool: {args.pool}\n"
        "- Result: deterministic mock deliverable generated locally.\n"
    )
    raw_content = (
        f"[fake_worker] pool={args.pool} task={args.task_id} attempt={args.attempt}\n"
        f"[fake_worker] wrote artifact: {artifact_path.name}\n"
        "[fake_worker] exit_code=0\n"
    )

    artifact_path.write_text(artifact_content, encoding="utf-8")
    raw_output_path.write_text(raw_content, encoding="utf-8")

    payload = {
        "adapter": "fake_worker",
        "pool": args.pool,
        "task_id": args.task_id,
        "attempt": args.attempt,
        "artifact_path": str(artifact_path),
        "raw_output_path": str(raw_output_path),
        "summary": f"fake_worker produced fixed deliverable for attempt {args.attempt}",
    }
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
