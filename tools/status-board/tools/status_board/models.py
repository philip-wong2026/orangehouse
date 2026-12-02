"""Core data models for the single-message chat status board."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

SCHEMA_VERSION = 1

TASK_STATUSES = ("queued", "running", "blocked", "done", "failed", "cancelled")
TERMINAL_TASK_STATUSES = frozenset({"done", "failed", "cancelled"})

DECISION_STATUSES = ("pending", "resolved", "dismissed")
TERMINAL_DECISION_STATUSES = frozenset({"resolved", "dismissed"})

URGENCY_LEVELS = ("normal", "urgent")
PRIORITY_LEVELS = ("normal", "high")
RETIRE_MODES = ("delete", "collapse", "keep")
SECTION_KEYS = ("tasks", "quotas", "decisions")
LANGUAGES = ("zh", "en")


def utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def format_iso(dt: datetime | None) -> str | None:
    """Format a datetime as an ISO-8601 UTC string."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a timezone-aware UTC datetime."""
    if not value:
        return None
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass
class TaskItem:
    """A dispatched task shown in the tasks section."""

    id: str
    title: str
    owner: str = ""
    status: str = "queued"
    progress: str = ""
    note: str = ""
    priority: str = "normal"
    created_at: str = field(default_factory=lambda: format_iso(utc_now()) or "")
    updated_at: str = field(default_factory=lambda: format_iso(utc_now()) or "")
    completed_at: str | None = None

    def __post_init__(self) -> None:
        self.id = self.id.strip()
        self.title = self.title.strip()
        if not self.id:
            raise ValueError("TaskItem.id must not be empty")
        if not self.title:
            raise ValueError("TaskItem.title must not be empty")
        if self.status not in TASK_STATUSES:
            raise ValueError(f"Invalid task status: {self.status!r}")
        if self.priority not in PRIORITY_LEVELS:
            raise ValueError(f"Invalid task priority: {self.priority!r}")

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_TASK_STATUSES

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "owner": self.owner,
            "status": self.status,
            "progress": self.progress,
            "note": self.note,
            "priority": self.priority,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "completed_at": self.completed_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TaskItem:
        return cls(
            id=str(data["id"]),
            title=str(data["title"]),
            owner=str(data.get("owner", "")),
            status=str(data.get("status", "queued")),
            progress=str(data.get("progress", "")),
            note=str(data.get("note", "")),
            priority=str(data.get("priority", "normal")),
            created_at=str(data.get("created_at") or format_iso(utc_now())),
            updated_at=str(data.get("updated_at") or format_iso(utc_now())),
            completed_at=data.get("completed_at"),
        )


@dataclass
class QuotaItem:
    """A resource or model quota meter shown in the quotas section."""

    id: str
    label: str
    used: float
    limit: float
    unit: str = ""
    reset_at: str = ""
    warn_threshold: float = 0.8
    critical_threshold: float = 0.95
    updated_at: str = field(default_factory=lambda: format_iso(utc_now()) or "")

    def __post_init__(self) -> None:
        self.id = self.id.strip()
        self.label = self.label.strip()
        if not self.id:
            raise ValueError("QuotaItem.id must not be empty")
        if not self.label:
            raise ValueError("QuotaItem.label must not be empty")
        if self.used < 0:
            raise ValueError("QuotaItem.used must be >= 0")
        if self.limit <= 0:
            raise ValueError("QuotaItem.limit must be > 0")
        if not (0.0 < self.warn_threshold <= self.critical_threshold <= 1.0):
            raise ValueError("Thresholds must satisfy 0 < warn_threshold <= critical_threshold <= 1")

    @property
    def ratio(self) -> float:
        return self.used / self.limit

    @property
    def percent(self) -> float:
        return min(self.ratio * 100.0, 999.9)

    @property
    def remaining(self) -> float:
        return max(self.limit - self.used, 0.0)

    @property
    def level(self) -> str:
        if self.used >= self.limit:
            return "exhausted"
        if self.ratio >= self.critical_threshold:
            return "critical"
        if self.ratio >= self.warn_threshold:
            return "warn"
        return "ok"

    @property
    def is_alert(self) -> bool:
        return self.level in ("warn", "critical", "exhausted")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "used": self.used,
            "limit": self.limit,
            "unit": self.unit,
            "reset_at": self.reset_at,
            "warn_threshold": self.warn_threshold,
            "critical_threshold": self.critical_threshold,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> QuotaItem:
        return cls(
            id=str(data["id"]),
            label=str(data["label"]),
            used=float(data["used"]),
            limit=float(data["limit"]),
            unit=str(data.get("unit", "")),
            reset_at=str(data.get("reset_at", "")),
            warn_threshold=float(data.get("warn_threshold", 0.8)),
            critical_threshold=float(data.get("critical_threshold", 0.95)),
            updated_at=str(data.get("updated_at") or format_iso(utc_now())),
        )


@dataclass
class DecisionItem:
    """An item waiting for human input shown in the pending decisions section."""

    id: str
    title: str
    summary: str = ""
    options: list[str] = field(default_factory=list)
    requester: str = ""
    urgency: str = "normal"
    status: str = "pending"
    resolution: str = ""
    due_at: str = ""
    created_at: str = field(default_factory=lambda: format_iso(utc_now()) or "")
    resolved_at: str | None = None

    def __post_init__(self) -> None:
        self.id = self.id.strip()
        self.title = self.title.strip()
        if not self.id:
            raise ValueError("DecisionItem.id must not be empty")
        if not self.title:
            raise ValueError("DecisionItem.title must not be empty")
        if self.urgency not in URGENCY_LEVELS:
            raise ValueError(f"Invalid decision urgency: {self.urgency!r}")
        if self.status not in DECISION_STATUSES:
            raise ValueError(f"Invalid decision status: {self.status!r}")
        self.options = [str(opt).strip() for opt in self.options if str(opt).strip()]

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_DECISION_STATUSES

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "summary": self.summary,
            "options": list(self.options),
            "requester": self.requester,
            "urgency": self.urgency,
            "status": self.status,
            "resolution": self.resolution,
            "due_at": self.due_at,
            "created_at": self.created_at,
            "resolved_at": self.resolved_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DecisionItem:
        return cls(
            id=str(data["id"]),
            title=str(data["title"]),
            summary=str(data.get("summary", "")),
            options=list(data.get("options", [])),
            requester=str(data.get("requester", "")),
            urgency=str(data.get("urgency", "normal")),
            status=str(data.get("status", "pending")),
            resolution=str(data.get("resolution", "")),
            due_at=str(data.get("due_at", "")),
            created_at=str(data.get("created_at") or format_iso(utc_now())),
            resolved_at=data.get("resolved_at"),
        )


@dataclass
class BoardConfig:
    """Behavior and formatting settings for a status board."""

    board_id: str = "default"
    title: str = ""
    language: str = "zh"
    section_order: list[str] = field(default_factory=lambda: ["tasks", "quotas", "decisions"])
    done_retention_seconds: int = 0
    decision_retention_seconds: int = 0
    keep_failed_tasks: bool = False
    retire_mode: str = "delete"
    retire_when_no_active_work: bool = True
    keep_card_on_quota_alert: bool = True
    max_tasks_shown: int = 12
    max_decisions_shown: int = 8
    max_chars: int = 3500

    def __post_init__(self) -> None:
        if self.language not in LANGUAGES:
            raise ValueError(f"Unsupported language: {self.language!r}")
        if self.retire_mode not in RETIRE_MODES:
            raise ValueError(f"Unsupported retire_mode: {self.retire_mode!r}")
        if self.done_retention_seconds < 0:
            raise ValueError("done_retention_seconds must be >= 0")
        if self.decision_retention_seconds < 0:
            raise ValueError("decision_retention_seconds must be >= 0")
        for key in self.section_order:
            if key not in SECTION_KEYS:
                raise ValueError(f"Unknown section key: {key!r}")
        if self.max_chars < 200:
            raise ValueError("max_chars must be >= 200")

    def to_dict(self) -> dict[str, Any]:
        return {
            "board_id": self.board_id,
            "title": self.title,
            "language": self.language,
            "section_order": list(self.section_order),
            "done_retention_seconds": self.done_retention_seconds,
            "decision_retention_seconds": self.decision_retention_seconds,
            "keep_failed_tasks": self.keep_failed_tasks,
            "retire_mode": self.retire_mode,
            "retire_when_no_active_work": self.retire_when_no_active_work,
            "keep_card_on_quota_alert": self.keep_card_on_quota_alert,
            "max_tasks_shown": self.max_tasks_shown,
            "max_decisions_shown": self.max_decisions_shown,
            "max_chars": self.max_chars,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> BoardConfig:
        if not data:
            return cls()
        return cls(
            board_id=str(data.get("board_id", "default")),
            title=str(data.get("title", "")),
            language=str(data.get("language", "zh")),
            section_order=list(data.get("section_order", ["tasks", "quotas", "decisions"])),
            done_retention_seconds=int(data.get("done_retention_seconds", 0)),
            decision_retention_seconds=int(data.get("decision_retention_seconds", 0)),
            keep_failed_tasks=bool(data.get("keep_failed_tasks", False)),
            retire_mode=str(data.get("retire_mode", "delete")),
            retire_when_no_active_work=bool(data.get("retire_when_no_active_work", True)),
            keep_card_on_quota_alert=bool(data.get("keep_card_on_quota_alert", True)),
            max_tasks_shown=int(data.get("max_tasks_shown", 12)),
            max_decisions_shown=int(data.get("max_decisions_shown", 8)),
            max_chars=int(data.get("max_chars", 3500)),
        )


@dataclass
class ChannelCursor:
    """Tracks the single live message in the target chat channel."""

    message_id: str | None = None
    content_hash: str = ""
    revision: int = 0
    collapsed: bool = False
    last_synced_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "content_hash": self.content_hash,
            "revision": self.revision,
            "collapsed": self.collapsed,
            "last_synced_at": self.last_synced_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ChannelCursor:
        if not data:
            return cls()
        return cls(
            message_id=data.get("message_id"),
            content_hash=str(data.get("content_hash", "")),
            revision=int(data.get("revision", 0)),
            collapsed=bool(data.get("collapsed", False)),
            last_synced_at=data.get("last_synced_at"),
        )


@dataclass
class BoardState:
    """Persistent state for one single-message status board."""

    schema_version: int = SCHEMA_VERSION
    config: BoardConfig = field(default_factory=BoardConfig)
    cursor: ChannelCursor = field(default_factory=ChannelCursor)
    tasks: dict[str, TaskItem] = field(default_factory=dict)
    quotas: dict[str, QuotaItem] = field(default_factory=dict)
    decisions: dict[str, DecisionItem] = field(default_factory=dict)
    archived_count: int = 0
    updated_at: str = field(default_factory=lambda: format_iso(utc_now()) or "")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "config": self.config.to_dict(),
            "cursor": self.cursor.to_dict(),
            "tasks": [item.to_dict() for item in self.tasks.values()],
            "quotas": [item.to_dict() for item in self.quotas.values()],
            "decisions": [item.to_dict() for item in self.decisions.values()],
            "archived_count": self.archived_count,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BoardState:
        tasks: dict[str, TaskItem] = {}
        for raw in data.get("tasks", []):
            item = TaskItem.from_dict(raw)
            tasks[item.id] = item
        quotas: dict[str, QuotaItem] = {}
        for raw in data.get("quotas", []):
            item = QuotaItem.from_dict(raw)
            quotas[item.id] = item
        decisions: dict[str, DecisionItem] = {}
        for raw in data.get("decisions", []):
            item = DecisionItem.from_dict(raw)
            decisions[item.id] = item
        return cls(
            schema_version=int(data.get("schema_version", SCHEMA_VERSION)),
            config=BoardConfig.from_dict(data.get("config")),
            cursor=ChannelCursor.from_dict(data.get("cursor")),
            tasks=tasks,
            quotas=quotas,
            decisions=decisions,
            archived_count=int(data.get("archived_count", 0)),
            updated_at=str(data.get("updated_at") or format_iso(utc_now())),
        )


@dataclass(frozen=True)
class RenderedSection:
    """One structured block of the rendered status card."""

    key: str
    heading: str
    lines: tuple[str, ...]
    count: int


@dataclass(frozen=True)
class RenderedCard:
    """Platform-neutral representation of the single status card."""

    board_id: str
    title: str
    language: str
    sections: tuple[RenderedSection, ...]
    markdown: str
    plain_text: str
    content_hash: str
    collapsed: bool = False
    updated_at: str = ""
    footer: str = ""
