"""High-level StatusBoard controller managing state mutations and single-card sync."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .adapters import ChatAdapter, DeleteNotSupportedError, MessageNotFoundError
from .lifecycle import SweepResult, should_retire_card, sweep_state
from .models import (
    BoardConfig,
    BoardState,
    DecisionItem,
    QuotaItem,
    RenderedCard,
    TaskItem,
    format_iso,
    utc_now,
)
from .renderer import render_card, render_collapsed_card
from .store import BoardStore


@dataclass(frozen=True)
class SyncResult:
    """Outcome of a single sync() pass against a chat channel."""

    action: str  # "posted" | "updated" | "recreated" | "deleted" | "collapsed" | "noop" | "idle"
    message_id: str | None
    swept_count: int
    card: RenderedCard | None


class StatusBoard:
    """Manage one single-message status board backed by a local JSON state file."""

    def __init__(
        self,
        state_path: str | Path,
        *,
        archive_path: str | Path | None = None,
        default_config: BoardConfig | None = None,
    ) -> None:
        self.store = BoardStore(state_path, archive_path=archive_path)
        self._default_config = default_config or BoardConfig()

    def init(self, config: BoardConfig | None = None, overwrite: bool = False) -> BoardState:
        """Create a new state file with the given configuration."""
        with self.store.locked():
            if self.store.exists() and not overwrite:
                return self.store.load(self._default_config)
            state = BoardState(config=config or self._default_config)
            self.store.save(state)
            return state

    def load_state(self) -> BoardState:
        with self.store.locked():
            return self.store.load(self._default_config)

    def upsert_task(
        self,
        task_id: str,
        *,
        title: str | None = None,
        owner: str | None = None,
        status: str | None = None,
        progress: str | None = None,
        note: str | None = None,
        priority: str | None = None,
        now: datetime | None = None,
    ) -> TaskItem:
        """Insert a new dispatched task or update an existing one."""
        ts = format_iso(now or utc_now()) or ""
        with self.store.locked():
            state = self.store.load(self._default_config)
            existing = state.tasks.get(task_id)
            if existing is None:
                if not title:
                    raise ValueError(f"title is required when creating new task {task_id!r}")
                task = TaskItem(
                    id=task_id,
                    title=title,
                    owner=owner or "",
                    status=status or "queued",
                    progress=progress or "",
                    note=note or "",
                    priority=priority or "normal",
                    created_at=ts,
                    updated_at=ts,
                    completed_at=ts if (status in ("done", "failed", "cancelled")) else None,
                )
            else:
                new_status = status if status is not None else existing.status
                completed_at = existing.completed_at
                if new_status in ("done", "failed", "cancelled") and completed_at is None:
                    completed_at = ts
                elif new_status not in ("done", "failed", "cancelled"):
                    completed_at = None
                task = TaskItem(
                    id=existing.id,
                    title=title if title is not None else existing.title,
                    owner=owner if owner is not None else existing.owner,
                    status=new_status,
                    progress=progress if progress is not None else existing.progress,
                    note=note if note is not None else existing.note,
                    priority=priority if priority is not None else existing.priority,
                    created_at=existing.created_at,
                    updated_at=ts,
                    completed_at=completed_at,
                )
            state.tasks[task.id] = task
            state.updated_at = ts
            self.store.save(state)
            return task

    def complete_task(
        self,
        task_id: str,
        *,
        status: str = "done",
        note: str | None = None,
        now: datetime | None = None,
    ) -> TaskItem:
        """Mark an existing task as done, failed, or cancelled."""
        if status not in ("done", "failed", "cancelled"):
            raise ValueError(f"complete_task requires terminal status, got {status!r}")
        ts = format_iso(now or utc_now()) or ""
        with self.store.locked():
            state = self.store.load(self._default_config)
            if task_id not in state.tasks:
                raise KeyError(f"Task {task_id!r} not found")
            existing = state.tasks[task_id]
            updated = TaskItem(
                id=existing.id,
                title=existing.title,
                owner=existing.owner,
                status=status,
                progress="100%" if status == "done" and not existing.progress else existing.progress,
                note=note if note is not None else existing.note,
                priority=existing.priority,
                created_at=existing.created_at,
                updated_at=ts,
                completed_at=ts,
            )
            state.tasks[task_id] = updated
            state.updated_at = ts
            self.store.save(state)
            return updated

    def set_quota(
        self,
        quota_id: str,
        *,
        label: str | None = None,
        used: float,
        limit: float,
        unit: str | None = None,
        reset_at: str | None = None,
        warn_threshold: float | None = None,
        critical_threshold: float | None = None,
        now: datetime | None = None,
    ) -> QuotaItem:
        """Create or update a quota meter."""
        ts = format_iso(now or utc_now()) or ""
        with self.store.locked():
            state = self.store.load(self._default_config)
            existing = state.quotas.get(quota_id)
            resolved_label = label if label is not None else (existing.label if existing else quota_id)
            item = QuotaItem(
                id=quota_id,
                label=resolved_label,
                used=used,
                limit=limit,
                unit=unit if unit is not None else (existing.unit if existing else ""),
                reset_at=reset_at if reset_at is not None else (existing.reset_at if existing else ""),
                warn_threshold=(
                    warn_threshold
                    if warn_threshold is not None
                    else (existing.warn_threshold if existing else 0.8)
                ),
                critical_threshold=(
                    critical_threshold
                    if critical_threshold is not None
                    else (existing.critical_threshold if existing else 0.95)
                ),
                updated_at=ts,
            )
            state.quotas[item.id] = item
            state.updated_at = ts
            self.store.save(state)
            return item

    def remove_quota(self, quota_id: str, now: datetime | None = None) -> bool:
        """Delete a quota entry from the board."""
        ts = format_iso(now or utc_now()) or ""
        with self.store.locked():
            state = self.store.load(self._default_config)
            if quota_id not in state.quotas:
                return False
            del state.quotas[quota_id]
            state.updated_at = ts
            self.store.save(state)
            return True

    def add_decision(
        self,
        decision_id: str,
        *,
        title: str,
        summary: str = "",
        options: list[str] | None = None,
        requester: str = "",
        urgency: str = "normal",
        due_at: str = "",
        now: datetime | None = None,
    ) -> DecisionItem:
        """Add or replace a pending decision item."""
        ts = format_iso(now or utc_now()) or ""
        with self.store.locked():
            state = self.store.load(self._default_config)
            item = DecisionItem(
                id=decision_id,
                title=title,
                summary=summary,
                options=list(options or []),
                requester=requester,
                urgency=urgency,
                status="pending",
                due_at=due_at,
                created_at=ts,
                resolved_at=None,
            )
            state.decisions[item.id] = item
            state.updated_at = ts
            self.store.save(state)
            return item

    def resolve_decision(
        self,
        decision_id: str,
        *,
        resolution: str = "",
        status: str = "resolved",
        now: datetime | None = None,
    ) -> DecisionItem:
        """Mark a pending decision as resolved or dismissed."""
        if status not in ("resolved", "dismissed"):
            raise ValueError(f"resolve_decision requires 'resolved' or 'dismissed', got {status!r}")
        ts = format_iso(now or utc_now()) or ""
        with self.store.locked():
            state = self.store.load(self._default_config)
            if decision_id not in state.decisions:
                raise KeyError(f"Decision {decision_id!r} not found")
            existing = state.decisions[decision_id]
            updated = DecisionItem(
                id=existing.id,
                title=existing.title,
                summary=existing.summary,
                options=existing.options,
                requester=existing.requester,
                urgency=existing.urgency,
                status=status,
                resolution=resolution,
                due_at=existing.due_at,
                created_at=existing.created_at,
                resolved_at=ts,
            )
            state.decisions[decision_id] = updated
            state.updated_at = ts
            self.store.save(state)
            return updated

    def sweep(self, now: datetime | None = None) -> SweepResult:
        """Archive completed tasks and resolved decisions past their retention window."""
        with self.store.locked():
            state = self.store.load(self._default_config)
            result = sweep_state(state, now=now)
            if result.archive_records:
                self.store.append_archive(result.archive_records)
                self.store.save(state)
            return result

    def render(self, language: str | None = None) -> RenderedCard:
        """Render the current board state without modifying the channel."""
        state = self.load_state()
        return render_card(state, language=language)

    def read_archive(self, limit: int | None = None) -> list[dict[str, Any]]:
        """Read archived items and card retirement records."""
        return self.store.read_archive(limit=limit)

    def sync(
        self,
        adapter: ChatAdapter,
        *,
        force: bool = False,
        now: datetime | None = None,
    ) -> SyncResult:
        """Sweep finished items, then post, refresh in place, or retire the single card."""
        current = now or utc_now()
        ts = format_iso(current) or ""
        with self.store.locked():
            state = self.store.load(self._default_config)
            sweep_res = sweep_state(state, now=current)
            if sweep_res.archive_records:
                self.store.append_archive(sweep_res.archive_records)

            if should_retire_card(state):
                return self._retire_live_card(state, adapter, ts, sweep_res.total_swept, force=force)

            card = render_card(state)
            cursor = state.cursor

            if cursor.message_id is None:
                message_id = adapter.post(card)
                cursor.message_id = message_id
                cursor.content_hash = card.content_hash
                cursor.revision += 1
                cursor.collapsed = False
                cursor.last_synced_at = ts
                self.store.save(state)
                return SyncResult("posted", message_id, sweep_res.total_swept, card)

            if not force and not cursor.collapsed and cursor.content_hash == card.content_hash:
                if sweep_res.archive_records:
                    self.store.save(state)
                return SyncResult("noop", cursor.message_id, sweep_res.total_swept, card)

            try:
                adapter.update(cursor.message_id, card)
                action = "updated"
            except MessageNotFoundError:
                cursor.message_id = adapter.post(card)
                action = "recreated"

            cursor.content_hash = card.content_hash
            cursor.revision += 1
            cursor.collapsed = False
            cursor.last_synced_at = ts
            self.store.save(state)
            return SyncResult(action, cursor.message_id, sweep_res.total_swept, card)

    def _retire_live_card(
        self,
        state: BoardState,
        adapter: ChatAdapter,
        ts: str,
        swept_count: int,
        *,
        force: bool,
    ) -> SyncResult:
        cursor = state.cursor
        mode = state.config.retire_mode

        if cursor.message_id is None:
            if swept_count:
                self.store.save(state)
            return SyncResult("idle", None, swept_count, None)

        if mode == "keep":
            card = render_card(state)
            if not force and cursor.content_hash == card.content_hash:
                if swept_count:
                    self.store.save(state)
                return SyncResult("noop", cursor.message_id, swept_count, card)
            try:
                adapter.update(cursor.message_id, card)
                action = "updated"
            except MessageNotFoundError:
                cursor.message_id = adapter.post(card)
                action = "recreated"
            cursor.content_hash = card.content_hash
            cursor.revision += 1
            cursor.collapsed = False
            cursor.last_synced_at = ts
            self.store.save(state)
            return SyncResult(action, cursor.message_id, swept_count, card)

        if mode == "delete":
            old_id = cursor.message_id
            try:
                adapter.delete(old_id)
                cursor.message_id = None
                cursor.content_hash = ""
                cursor.collapsed = False
                cursor.last_synced_at = ts
                self.store.append_archive(
                    [
                        {
                            "kind": "card_retired",
                            "board_id": state.config.board_id,
                            "mode": "delete",
                            "message_id": old_id,
                            "archived_at": ts,
                        }
                    ]
                )
                self.store.save(state)
                return SyncResult("deleted", None, swept_count, None)
            except MessageNotFoundError:
                cursor.message_id = None
                cursor.content_hash = ""
                cursor.collapsed = False
                cursor.last_synced_at = ts
                self.store.save(state)
                return SyncResult("deleted", None, swept_count, None)
            except DeleteNotSupportedError:
                # Fall back gracefully to collapsing the single card in place.
                pass

        # Collapse mode (or fallback when channel forbids deletion)
        collapsed_card = render_collapsed_card(state)
        if not force and cursor.collapsed and cursor.content_hash == collapsed_card.content_hash:
            if swept_count:
                self.store.save(state)
            return SyncResult("noop", cursor.message_id, swept_count, collapsed_card)

        try:
            adapter.update(cursor.message_id, collapsed_card)
        except MessageNotFoundError:
            cursor.message_id = None
            cursor.content_hash = ""
            cursor.collapsed = False
            cursor.last_synced_at = ts
            self.store.save(state)
            return SyncResult("deleted", None, swept_count, None)

        cursor.content_hash = collapsed_card.content_hash
        cursor.revision += 1
        cursor.collapsed = True
        cursor.last_synced_at = ts
        self.store.append_archive(
            [
                {
                    "kind": "card_retired",
                    "board_id": state.config.board_id,
                    "mode": "collapse",
                    "message_id": cursor.message_id,
                    "archived_at": ts,
                }
            ]
        )
        self.store.save(state)
        return SyncResult("collapsed", cursor.message_id, swept_count, collapsed_card)
