"""Data collection from local JSON and Markdown workspace files."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
import json
from pathlib import Path
import re
from typing import Any

from .config import BriefConfig

OFFSET_RE = re.compile(r"^([+-])(\d{2}):(\d{2})$")
DATE_FILE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")
CHECKBOX_RE = re.compile(r"^\s*[-*]\s+\[([xX!? ])\]\s+(.+?)\s*$")
BULLET_RE = re.compile(r"^\s*[-*]\s+(.+?)\s*$")
HEADING_RE = re.compile(r"^\s*#{1,4}\s+(.+?)\s*$")
PROJECT_RE = re.compile(r"^\[([^\]]+)\]\s*")
OWNER_RE = re.compile(r"(?:^|\s)@([A-Za-z0-9_\u4e00-\u9fff-]+)")
TAG_RE = re.compile(r"(?:^|\s)#([A-Za-z0-9_\u4e00-\u9fff-]+)")

VALID_STATUSES = frozenset({"done", "in_progress", "blocked", "needs_decision", "cancelled", "todo"})


@dataclass(frozen=True)
class WorkItem:
    """Normalized work item from tasks.json or daily Markdown logs."""

    id: str
    title: str
    status: str
    project: str = "General"
    owner: str = ""
    updated_at: datetime | None = None
    completed_at: datetime | None = None
    blocked_since: datetime | None = None
    blocker_reason: str = ""
    decision_prompt: str = ""
    decision_options: tuple[str, ...] = field(default_factory=tuple)
    decision_deadline: date | None = None
    decision_resolved_at: datetime | None = None
    summary: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)
    source: str = ""


@dataclass(frozen=True)
class LedgerEntry:
    """A single time or cost record used in the Sunday weekly ledger."""

    entry_date: date
    category: str
    description: str
    amount: float = 0.0
    hours: float = 0.0
    project: str = "General"
    kind: str = "expense"


@dataclass(frozen=True)
class WorkspaceSnapshot:
    """All raw items collected from a workspace."""

    items: tuple[WorkItem, ...]
    ledger: tuple[LedgerEntry, ...]
    warnings: tuple[str, ...] = field(default_factory=tuple)


def parse_timezone(offset_str: str) -> timezone:
    """Parse an offset string like '+08:00', '-05:00', or 'UTC'."""
    text = offset_str.strip().upper()
    if text in ("UTC", "Z"):
        return timezone.utc
    match = OFFSET_RE.match(text)
    if not match:
        raise ValueError(f"Invalid timezone_offset '{offset_str}'; expected '+HH:MM', '-HH:MM', or 'UTC'.")
    sign, hours_s, mins_s = match.groups()
    delta = timedelta(hours=int(hours_s), minutes=int(mins_s))
    if sign == "-":
        delta = -delta
    return timezone(delta)


def parse_timestamp(value: Any, tz: timezone, default_time: time = time(12, 0)) -> datetime | None:
    """Parse ISO-8601 date or datetime string into a timezone-aware datetime."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone(tz) if value.tzinfo else value.replace(tzinfo=tz)
    if isinstance(value, date):
        return datetime.combine(value, default_time, tzinfo=tz)
    text = str(value).strip()
    if not text:
        return None
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        parsed_date = date.fromisoformat(text)
        return datetime.combine(parsed_date, default_time, tzinfo=tz)
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def parse_date(value: Any) -> date | None:
    """Parse ISO-8601 date (or datetime prefix) into a date object."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    return date.fromisoformat(text[:10])


def _normalize_status(raw_status: Any) -> str:
    text = str(raw_status or "todo").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "completed": "done",
        "complete": "done",
        "finished": "done",
        "doing": "in_progress",
        "active": "in_progress",
        "stuck": "blocked",
        "blocker": "blocked",
        "decision": "needs_decision",
        "pending_decision": "needs_decision",
        "open": "todo",
        "canceled": "cancelled",
    }
    normalized = aliases.get(text, text)
    return normalized if normalized in VALID_STATUSES else "todo"


def load_tasks_json(path: Path, tz: timezone) -> tuple[list[WorkItem], list[str]]:
    """Load structured work items from tasks.json."""
    if not path.is_file():
        return [], []
    warnings: list[str] = []
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        records = raw.get("tasks", [])
    elif isinstance(raw, list):
        records = raw
    else:
        raise ValueError(f"Expected JSON list or object with 'tasks' key in {path}")

    items: list[WorkItem] = []
    for idx, rec in enumerate(records, 1):
        if not isinstance(rec, dict):
            warnings.append(f"{path.name}: skipped non-object record at index {idx}")
            continue
        title = str(rec.get("title", "")).strip()
        if not title:
            warnings.append(f"{path.name}: skipped record at index {idx} with empty title")
            continue
        status = _normalize_status(rec.get("status"))
        options_raw = rec.get("decision_options", rec.get("options", []))
        options = tuple(str(o).strip() for o in options_raw if str(o).strip()) if isinstance(options_raw, list) else ()
        tags_raw = rec.get("tags", [])
        tags = tuple(str(t).strip() for t in tags_raw if str(t).strip()) if isinstance(tags_raw, list) else ()

        items.append(
            WorkItem(
                id=str(rec.get("id", f"task-{idx}")),
                title=title,
                status=status,
                project=str(rec.get("project", "General")).strip() or "General",
                owner=str(rec.get("owner", "")).strip(),
                updated_at=parse_timestamp(rec.get("updated_at"), tz),
                completed_at=parse_timestamp(rec.get("completed_at"), tz),
                blocked_since=parse_timestamp(rec.get("blocked_since"), tz),
                blocker_reason=str(rec.get("blocker_reason", rec.get("blocker", ""))).strip(),
                decision_prompt=str(rec.get("decision_prompt", rec.get("decision", ""))).strip(),
                decision_options=options,
                decision_deadline=parse_date(rec.get("decision_deadline", rec.get("deadline"))),
                decision_resolved_at=parse_timestamp(rec.get("decision_resolved_at"), tz),
                summary=str(rec.get("summary", "")).strip(),
                tags=tags,
                source=path.name,
            )
        )
    return items, warnings


def _classify_heading(heading: str) -> str | None:
    lower = heading.lower()
    if any(k in lower for k in ("done", "shipped", "output", "deliverable", "completed", "产出", "完成")):
        return "done"
    if any(k in lower for k in ("blocker", "blocked", "stuck", "issue", "risk", "卡点", "阻塞")):
        return "blocked"
    if any(k in lower for k in ("decision", "approve", "approval", "拍板", "待定", "决策")):
        return "needs_decision"
    return None


def _parse_markdown_line_metadata(text: str) -> tuple[str, str, str, tuple[str, ...]]:
    """Extract optional [Project], @owner, and #tags from a markdown bullet line."""
    project = "General"
    cleaned = text.strip()
    proj_match = PROJECT_RE.match(cleaned)
    if proj_match:
        project = proj_match.group(1).strip() or "General"
        cleaned = cleaned[proj_match.end():].strip()

    owners = OWNER_RE.findall(cleaned)
    owner = owners[0] if owners else ""
    cleaned = OWNER_RE.sub("", cleaned)

    tags = tuple(TAG_RE.findall(cleaned))
    cleaned = TAG_RE.sub("", cleaned)

    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -|")
    return cleaned, project, owner, tags


def load_markdown_logs(logs_dir: Path, tz: timezone) -> tuple[list[WorkItem], list[str]]:
    """Load items from daily Markdown log files named YYYY-MM-DD.md."""
    if not logs_dir.is_dir():
        return [], []

    items: list[WorkItem] = []
    warnings: list[str] = []

    for md_file in sorted(logs_dir.iterdir()):
        if not md_file.is_file():
            continue
        match = DATE_FILE_RE.match(md_file.name)
        if not match:
            continue
        log_date = date.fromisoformat(match.group(1))
        log_dt = datetime.combine(log_date, time(18, 0), tzinfo=tz)
        section_status: str | None = None

        for line_no, raw_line in enumerate(md_file.read_text(encoding="utf-8").splitlines(), 1):
            heading_match = HEADING_RE.match(raw_line)
            if heading_match:
                section_status = _classify_heading(heading_match.group(1))
                continue

            status: str | None = None
            body = ""
            cb_match = CHECKBOX_RE.match(raw_line)
            if cb_match:
                marker, body = cb_match.groups()
                if marker.lower() == "x":
                    status = "done"
                elif marker == "!":
                    status = "blocked"
                elif marker == "?":
                    status = "needs_decision"
                else:
                    status = section_status or "todo"
            else:
                bullet_match = BULLET_RE.match(raw_line)
                if bullet_match and section_status is not None:
                    status = section_status
                    body = bullet_match.group(1)

            if status is None:
                continue

            cleaned, project, owner, tags = _parse_markdown_line_metadata(body)
            if not cleaned:
                continue

            title = cleaned
            blocker_reason = ""
            decision_prompt = ""
            if status == "blocked" and " | " in cleaned:
                title, blocker_reason = [part.strip() for part in cleaned.split(" | ", 1)]
            elif status == "needs_decision" and " | " in cleaned:
                title, decision_prompt = [part.strip() for part in cleaned.split(" | ", 1)]

            items.append(
                WorkItem(
                    id=f"log-{log_date.isoformat()}-{line_no}",
                    title=title,
                    status=status,
                    project=project,
                    owner=owner,
                    updated_at=log_dt,
                    completed_at=log_dt if status == "done" else None,
                    blocked_since=log_dt if status == "blocked" else None,
                    blocker_reason=blocker_reason,
                    decision_prompt=decision_prompt,
                    tags=tags,
                    source=f"{logs_dir.name}/{md_file.name}",
                )
            )
    return items, warnings


def load_ledger_json(path: Path) -> tuple[list[LedgerEntry], list[str]]:
    """Load weekly time/cost ledger records from ledger.json."""
    if not path.is_file():
        return [], []
    warnings: list[str] = []
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        records = raw.get("entries", [])
    elif isinstance(raw, list):
        records = raw
    else:
        raise ValueError(f"Expected JSON list or object with 'entries' key in {path}")

    entries: list[LedgerEntry] = []
    for idx, rec in enumerate(records, 1):
        if not isinstance(rec, dict):
            warnings.append(f"{path.name}: skipped non-object entry at index {idx}")
            continue
        entry_date = parse_date(rec.get("date"))
        if entry_date is None:
            warnings.append(f"{path.name}: skipped entry at index {idx} with missing date")
            continue
        amount = float(rec.get("amount", 0.0) or 0.0)
        hours = float(rec.get("hours", 0.0) or 0.0)
        default_kind = "expense" if amount != 0 else "time"
        kind = str(rec.get("kind", default_kind)).strip().lower()
        entries.append(
            LedgerEntry(
                entry_date=entry_date,
                category=str(rec.get("category", "General")).strip() or "General",
                description=str(rec.get("description", "")).strip(),
                amount=amount,
                hours=hours,
                project=str(rec.get("project", "General")).strip() or "General",
                kind=kind,
            )
        )
    return entries, warnings


def collect_workspace(config: BriefConfig) -> WorkspaceSnapshot:
    """Collect tasks, daily markdown logs, and ledger entries for a workspace."""
    tz = parse_timezone(config.timezone_offset)
    tasks, task_warnings = load_tasks_json(config.resolve_path(config.tasks_file), tz)
    log_items, log_warnings = load_markdown_logs(config.resolve_path(config.logs_dir), tz)
    ledger, ledger_warnings = load_ledger_json(config.resolve_path(config.ledger_file))

    all_items = tasks + log_items
    if config.tags_filter:
        allowed = set(config.tags_filter)
        all_items = [item for item in all_items if allowed.intersection(item.tags)]

    return WorkspaceSnapshot(
        items=tuple(all_items),
        ledger=tuple(ledger),
        warnings=tuple(task_warnings + log_warnings + ledger_warnings),
    )
