"""Lifecycle rules: auto-sweeping finished items and retiring idle cards."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .models import BoardState, format_iso, parse_iso, utc_now


@dataclass(frozen=True)
class SweepResult:
    """Summary of items moved out of the active board during a sweep."""

    swept_task_ids: tuple[str, ...] = ()
    swept_decision_ids: tuple[str, ...] = ()
    archive_records: list[dict[str, Any]] = field(default_factory=list)

    @property
    def total_swept(self) -> int:
        return len(self.swept_task_ids) + len(self.swept_decision_ids)


def _elapsed_seconds(timestamp_iso: str | None, now: datetime) -> float:
    parsed = parse_iso(timestamp_iso)
    if parsed is None:
        return float("inf")
    return max((now - parsed).total_seconds(), 0.0)


def sweep_state(state: BoardState, now: datetime | None = None) -> SweepResult:
    """Remove completed tasks and resolved decisions past their retention window.

    Returns a SweepResult containing archive records ready to be appended.
    """
    current = now or utc_now()
    swept_at = format_iso(current) or ""
    archive_records: list[dict[str, Any]] = []
    swept_tasks: list[str] = []
    swept_decisions: list[str] = []

    cfg = state.config
    for task_id, task in list(state.tasks.items()):
        if not task.is_terminal:
            continue
        if task.status == "failed" and cfg.keep_failed_tasks:
            continue
        anchor = task.completed_at or task.updated_at
        if _elapsed_seconds(anchor, current) >= cfg.done_retention_seconds:
            del state.tasks[task_id]
            swept_tasks.append(task_id)
            archive_records.append(
                {
                    "kind": "task",
                    "board_id": cfg.board_id,
                    "archived_at": swept_at,
                    "item": task.to_dict(),
                }
            )

    for decision_id, decision in list(state.decisions.items()):
        if not decision.is_terminal:
            continue
        anchor = decision.resolved_at or decision.created_at
        if _elapsed_seconds(anchor, current) >= cfg.decision_retention_seconds:
            del state.decisions[decision_id]
            swept_decisions.append(decision_id)
            archive_records.append(
                {
                    "kind": "decision",
                    "board_id": cfg.board_id,
                    "archived_at": swept_at,
                    "item": decision.to_dict(),
                }
            )

    if archive_records:
        state.archived_count += len(archive_records)
        state.updated_at = swept_at

    return SweepResult(
        swept_task_ids=tuple(swept_tasks),
        swept_decision_ids=tuple(swept_decisions),
        archive_records=archive_records,
    )


def has_active_work(state: BoardState) -> bool:
    """Return True if the board still has items that warrant keeping the card live."""
    if state.tasks:
        return True
    if state.decisions:
        return True
    if state.quotas:
        if not state.config.retire_when_no_active_work:
            return True
        if state.config.keep_card_on_quota_alert and any(q.is_alert for q in state.quotas.values()):
            return True
    return False


def should_retire_card(state: BoardState) -> bool:
    """Return True when the live single card should be withdrawn or collapsed."""
    if not state.config.retire_when_no_active_work:
        return False
    return not has_active_work(state)
