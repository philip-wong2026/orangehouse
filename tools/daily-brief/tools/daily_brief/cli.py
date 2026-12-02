"""Command-line interface for generating daily morning briefings."""

from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import date, datetime, time
from pathlib import Path
import sys
from typing import Sequence

from .analyzer import build_briefing
from .collector import collect_workspace, parse_timestamp, parse_timezone
from .config import BriefConfig, load_config
from .formatter import render_briefing
from .state import already_generated, record_run, write_archive


def _parse_send_time(send_time_str: str) -> time:
    parts = send_time_str.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid send_time '{send_time_str}'; expected HH:MM.")
    return time(hour=int(parts[0]), minute=int(parts[1]))


def _parse_as_of(raw_value: str | None, config: BriefConfig) -> datetime:
    tz = parse_timezone(config.timezone_offset)
    if not raw_value:
        return datetime.now(tz)
    default_t = _parse_send_time(config.send_time)
    parsed = parse_timestamp(raw_value, tz, default_time=default_t)
    if parsed is None:
        return datetime.now(tz)
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="daily-brief",
        description=(
            "Generate a scheduled daily morning briefing covering past-day output, "
            "active blockers, pending decisions, and a Sunday weekly ledger."
        ),
    )
    parser.add_argument(
        "--workspace",
        default=".",
        help="Path to workspace directory containing tasks.json, logs/, and ledger.json (default: .)",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="Optional path to brief.config.json (defaults to <workspace>/brief.config.json if present)",
    )
    parser.add_argument(
        "--as-of",
        default=None,
        help="Reference date or ISO-8601 timestamp (e.g. 2026-03-08 or 2026-03-08T08:30:00+08:00)",
    )
    parser.add_argument(
        "--lang",
        choices=("en", "zh"),
        default=None,
        help="Override output language ('en' or 'zh')",
    )
    parser.add_argument(
        "--format",
        dest="fmt",
        choices=("markdown", "text", "json"),
        default="markdown",
        help="Output format (default: markdown)",
    )
    parser.add_argument(
        "--window-hours",
        type=int,
        default=None,
        help="Override lookback window in hours for past-day output",
    )

    weekly_group = parser.add_mutually_exclusive_group()
    weekly_group.add_argument(
        "--include-weekly",
        action="store_true",
        help="Always attach the 7-day weekly ledger regardless of weekday",
    )
    weekly_group.add_argument(
        "--no-weekly",
        action="store_true",
        help="Omit the weekly ledger even on Sunday",
    )

    parser.add_argument(
        "--output",
        default=None,
        help="Optional explicit file path to write the rendered briefing",
    )
    parser.add_argument(
        "--no-archive",
        action="store_true",
        help="Do not write a dated copy into the archive directory",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the rendered briefing without writing archive or updating run state",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Generate even if today's briefing is already recorded in state",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress printing the rendered briefing to stdout",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        config = load_config(args.workspace, args.config)
        if args.lang is not None:
            new_title = config.title
            if config.title in ("Daily Brief", "每日早报"):
                new_title = "每日早报" if args.lang == "zh" else "Daily Brief"
            config = replace(config, lang=args.lang, title=new_title)
        if args.window_hours is not None:
            if args.window_hours <= 0:
                raise ValueError("--window-hours must be positive.")
            config = replace(config, window_hours=args.window_hours)

        as_of = _parse_as_of(args.as_of, config)
    except Exception as exc:
        print(f"daily-brief error: {exc}", file=sys.stderr)
        return 1

    run_date_str = as_of.date().isoformat()
    state_path = config.resolve_path(config.state_file)

    if not args.dry_run and not args.force and already_generated(state_path, run_date_str):
        print(
            f"daily-brief: briefing for {run_date_str} already generated (use --force to regenerate).",
            file=sys.stderr,
        )
        return 0

    try:
        snapshot = collect_workspace(config)
        include_weekly: bool | None = None
        if args.include_weekly:
            include_weekly = True
        elif args.no_weekly:
            include_weekly = False

        briefing = build_briefing(
            snapshot=snapshot,
            config=config,
            as_of=as_of,
            include_weekly=include_weekly,
        )
        rendered = render_briefing(briefing, fmt=args.fmt)
    except Exception as exc:
        print(f"daily-brief error: {exc}", file=sys.stderr)
        return 1

    for warning in briefing.warnings:
        print(f"daily-brief warning: {warning}", file=sys.stderr)

    archive_path: Path | None = None
    if not args.dry_run:
        if not args.no_archive:
            ext = {"markdown": "md", "text": "txt", "json": "json"}[args.fmt]
            archive_path = write_archive(config.resolve_path(config.archive_dir), run_date_str, rendered, ext)
        record_run(state_path, run_date_str, as_of, rendered, archive_path)

    if args.output:
        out_path = Path(args.output).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")

    if not args.quiet:
        sys.stdout.write(rendered)

    return 0


if __name__ == "__main__":
    sys.exit(main())
