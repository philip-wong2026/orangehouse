"""Command-line interface for the single-message chat status board."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Sequence

from .adapters import (
    FilePreviewAdapter,
    WebhookAdapter,
    build_feishu_card,
    build_slack_payload,
    build_telegram_payload,
    build_webhook_payload,
)
from .board import StatusBoard
from .models import (
    BoardConfig,
    LANGUAGES,
    PRIORITY_LEVELS,
    RETIRE_MODES,
    TASK_STATUSES,
    URGENCY_LEVELS,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="status-board",
        description="Single-message chat status board with tasks, quotas, decisions, and auto-cleanup.",
    )
    parser.add_argument(
        "--state",
        default="board_state.json",
        help="Path to the local JSON state file (default: board_state.json)",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize a new board state file")
    p_init.add_argument("--board-id", default="default")
    p_init.add_argument("--title", default="")
    p_init.add_argument("--lang", choices=LANGUAGES, default="zh")
    p_init.add_argument("--retire-mode", choices=RETIRE_MODES, default="delete")
    p_init.add_argument("--done-retention", type=int, default=0)
    p_init.add_argument("--decision-retention", type=int, default=0)
    p_init.add_argument("--overwrite", action="store_true")

    p_task = sub.add_parser("task-set", help="Create or update a dispatched task")
    p_task.add_argument("--id", required=True)
    p_task.add_argument("--title")
    p_task.add_argument("--owner")
    p_task.add_argument("--status", choices=TASK_STATUSES)
    p_task.add_argument("--progress")
    p_task.add_argument("--note")
    p_task.add_argument("--priority", choices=PRIORITY_LEVELS)

    p_done = sub.add_parser("task-done", help="Mark a dispatched task as done, failed, or cancelled")
    p_done.add_argument("--id", required=True)
    p_done.add_argument("--status", choices=("done", "failed", "cancelled"), default="done")
    p_done.add_argument("--note")

    p_quota = sub.add_parser("quota-set", help="Create or update a quota gauge")
    p_quota.add_argument("--id", required=True)
    p_quota.add_argument("--label")
    p_quota.add_argument("--used", type=float, required=True)
    p_quota.add_argument("--limit", type=float, required=True)
    p_quota.add_argument("--unit")
    p_quota.add_argument("--reset-at")
    p_quota.add_argument("--warn-threshold", type=float)
    p_quota.add_argument("--critical-threshold", type=float)

    p_dec_add = sub.add_parser("decision-add", help="Add a pending decision waiting for user choice")
    p_dec_add.add_argument("--id", required=True)
    p_dec_add.add_argument("--title", required=True)
    p_dec_add.add_argument("--summary", default="")
    p_dec_add.add_argument("--options", nargs="*", default=[])
    p_dec_add.add_argument("--requester", default="")
    p_dec_add.add_argument("--urgency", choices=URGENCY_LEVELS, default="normal")
    p_dec_add.add_argument("--due-at", default="")

    p_dec_res = sub.add_parser("decision-resolve", help="Resolve or dismiss a pending decision")
    p_dec_res.add_argument("--id", required=True)
    p_dec_res.add_argument("--resolution", default="")
    p_dec_res.add_argument("--status", choices=("resolved", "dismissed"), default="resolved")

    sub.add_parser("sweep", help="Archive completed tasks and resolved decisions immediately")

    p_render = sub.add_parser("render", help="Render the current status card to stdout")
    p_render.add_argument(
        "--format",
        choices=("markdown", "plain", "webhook", "slack", "feishu", "telegram"),
        default="markdown",
    )
    p_render.add_argument("--lang", choices=LANGUAGES)
    p_render.add_argument("--channel", default="")

    p_sync = sub.add_parser("sync", help="Sweep and refresh or retire the single live card")
    p_sync.add_argument("--adapter", choices=("file", "webhook"), default="file")
    p_sync.add_argument("--preview-file", default="board_preview.md")
    p_sync.add_argument("--preview-format", choices=("markdown", "plain", "json"), default="markdown")
    p_sync.add_argument("--endpoint", default="")
    p_sync.add_argument("--force", action="store_true")

    sub.add_parser("status", help="Print JSON summary of the current board state")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    board = StatusBoard(args.state)

    if args.command == "init":
        cfg = BoardConfig(
            board_id=args.board_id,
            title=args.title,
            language=args.lang,
            retire_mode=args.retire_mode,
            done_retention_seconds=args.done_retention,
            decision_retention_seconds=args.decision_retention,
        )
        state = board.init(cfg, overwrite=args.overwrite)
        print(json.dumps({"status": "ok", "board_id": state.config.board_id}, ensure_ascii=False))
        return 0

    if args.command == "task-set":
        item = board.upsert_task(
            args.id,
            title=args.title,
            owner=args.owner,
            status=args.status,
            progress=args.progress,
            note=args.note,
            priority=args.priority,
        )
        print(json.dumps(item.to_dict(), ensure_ascii=False))
        return 0

    if args.command == "task-done":
        item = board.complete_task(args.id, status=args.status, note=args.note)
        print(json.dumps(item.to_dict(), ensure_ascii=False))
        return 0

    if args.command == "quota-set":
        item = board.set_quota(
            args.id,
            label=args.label,
            used=args.used,
            limit=args.limit,
            unit=args.unit,
            reset_at=args.reset_at,
            warn_threshold=args.warn_threshold,
            critical_threshold=args.critical_threshold,
        )
        print(json.dumps(item.to_dict(), ensure_ascii=False))
        return 0

    if args.command == "decision-add":
        item = board.add_decision(
            args.id,
            title=args.title,
            summary=args.summary,
            options=args.options,
            requester=args.requester,
            urgency=args.urgency,
            due_at=args.due_at,
        )
        print(json.dumps(item.to_dict(), ensure_ascii=False))
        return 0

    if args.command == "decision-resolve":
        item = board.resolve_decision(args.id, resolution=args.resolution, status=args.status)
        print(json.dumps(item.to_dict(), ensure_ascii=False))
        return 0

    if args.command == "sweep":
        res = board.sweep()
        print(
            json.dumps(
                {
                    "swept_tasks": list(res.swept_task_ids),
                    "swept_decisions": list(res.swept_decision_ids),
                    "total_swept": res.total_swept,
                },
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "render":
        card = board.render(language=args.lang)
        if args.format == "markdown":
            print(card.markdown)
        elif args.format == "plain":
            print(card.plain_text)
        elif args.format == "webhook":
            print(json.dumps(build_webhook_payload(card), ensure_ascii=False, indent=2))
        elif args.format == "slack":
            print(json.dumps(build_slack_payload(card, channel=args.channel), ensure_ascii=False, indent=2))
        elif args.format == "feishu":
            print(json.dumps(build_feishu_card(card), ensure_ascii=False, indent=2))
        elif args.format == "telegram":
            print(json.dumps(build_telegram_payload(card, chat_id=args.channel), ensure_ascii=False, indent=2))
        return 0

    if args.command == "sync":
        if args.adapter == "file":
            adapter = FilePreviewAdapter(args.preview_file, format_name=args.preview_format)
        else:
            if not args.endpoint:
                parser.error("--endpoint is required when --adapter=webhook")
            adapter = WebhookAdapter(args.endpoint)
        res = board.sync(adapter, force=args.force)
        print(
            json.dumps(
                {
                    "action": res.action,
                    "message_id": res.message_id,
                    "swept_count": res.swept_count,
                    "content_hash": res.card.content_hash if res.card else "",
                },
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "status":
        state = board.load_state()
        print(
            json.dumps(
                {
                    "board_id": state.config.board_id,
                    "tasks": len(state.tasks),
                    "quotas": len(state.quotas),
                    "decisions": len(state.decisions),
                    "archived_count": state.archived_count,
                    "message_id": state.cursor.message_id,
                    "collapsed": state.cursor.collapsed,
                    "revision": state.cursor.revision,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
