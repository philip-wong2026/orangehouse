#!/usr/bin/env python3
"""Deterministic fake reviewer adapter for local demos and tests.

Checks that the deliverable and raw output files exist and are non-empty,
then returns a fixed JSON verdict on stdout. Makes no network calls and reads no secrets.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Optional, Sequence


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Fixed-output fake reviewer adapter.")
    parser.add_argument("--pool", required=True, help="Reviewer pool ID.")
    parser.add_argument("--task-id", required=True, help="Task ID.")
    parser.add_argument("--artifact", required=True, help="Artifact path to inspect.")
    parser.add_argument("--raw-output", required=True, help="Raw output path to inspect.")
    parser.add_argument("--attempt", required=True, help="Attempt number.")
    parser.add_argument(
        "--fixed-verdict",
        default="pass",
        choices=("pass", "fail", "unclear"),
        help="Deterministic verdict to emit (default: pass).",
    )
    parser.add_argument(
        "--evidence-pack",
        default=None,
        help="Optional evidence pack JSON (artifact + full task history).",
    )
    args = parser.parse_args(argv)

    artifact = Path(args.artifact)
    raw_output = Path(args.raw_output)
    if not artifact.exists() or not raw_output.is_file() or raw_output.stat().st_size == 0:
        verdict = "fail"
        note = "Missing artifact or empty raw output file."
    else:
        verdict = args.fixed_verdict
        if verdict == "pass":
            note = (
                f"fake_reviewer ({args.pool}) verified artifact {artifact.name} "
                f"and non-empty raw output {raw_output.name} on attempt {args.attempt}."
            )
        elif verdict == "fail":
            note = (
                f"fake_reviewer ({args.pool}) returned fixed fail verdict "
                f"for attempt {args.attempt} to exercise retry/stop flow."
            )
        else:
            note = (
                f"fake_reviewer ({args.pool}) returned fixed unclear verdict "
                f"for attempt {args.attempt}; human check required."
            )

    evidence_note = ""
    if args.evidence_pack:
        pack_path = Path(args.evidence_pack)
        if pack_path.is_file():
            try:
                pack = json.loads(pack_path.read_text(encoding="utf-8"))
                evidence_note = (
                    f" Evidence pack reviewed: {len(pack.get('history', []))} history "
                    f"events, {len(pack.get('prior_verdicts', []))} prior verdicts, "
                    f"{len(pack.get('red_flags', []))} red flags."
                )
            except (OSError, json.JSONDecodeError):
                evidence_note = " Evidence pack unreadable."
        else:
            evidence_note = " Evidence pack path given but file missing."
    note = note + evidence_note

    payload = {
        "adapter": "fake_reviewer",
        "pool": args.pool,
        "task_id": args.task_id,
        "attempt": args.attempt,
        "verdict": verdict,
        "note": note,
    }
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
