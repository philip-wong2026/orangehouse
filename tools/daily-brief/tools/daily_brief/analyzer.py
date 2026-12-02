"""Analyze collected workspace items into a daily brief and Sunday weekly ledger."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from .collector import LedgerEntry, WorkItem, WorkspaceSnapshot, parse_timezone
from .config import BriefConfig


@dataclass(frozen=True)
class BlockerItem:
    """A blocked item enriched with how many days it has been stalled."""

    item: WorkItem
    days_blocked: int
    is_stale: bool


@dataclass(frozen=True)
class WeeklyLedger:
    """7-day rollup attached automatically on Sundays (or when requested)."""

    start_date: date
    end_date: date
    completed_count: int
    completed_by_project: tuple[tuple[str, int], ...]
    open_blockers_count: int
    stale_blockers_count: int
    decisions_resolved_count: int
    decisions_pending_count: int
    total_hours: float
    total_expense: float
    total_income: float
    net_amount: float
    currency: str
    budget: float | None
    budget_remaining: float | None
    expense_by_category: tuple[tuple[str, float], ...]
    hours_by_project: tuple[tuple[str, float], ...]
    prev_week_completed_count: int
    prev_week_expense: float
    prev_week_hours: float


@dataclass(frozen=True)
class BriefingData:
    """Structured result ready for rendering in Markdown, plain text, or JSON."""

    title: str
    lang: str
    generated_at: datetime
    window_start: datetime
    window_end: datetime
    outputs: tuple[WorkItem, ...]
    outputs_total: int
    blockers: tuple[BlockerItem, ...]
    blockers_total: int
    decisions: tuple[WorkItem, ...]
    decisions_total: int
    weekly_ledger: WeeklyLedger | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)


def _in_window(ts: datetime | None, start: datetime, end: datetime) -> bool:
    if ts is None:
        return False
    return start <= ts <= end


def _date_in_range(target: date, start: date, end: date) -> bool:
    return start <= target <= end


def _build_weekly_ledger(
    snapshot: WorkspaceSnapshot,
    as_of: datetime,
    config: BriefConfig,
    blockers: list[BlockerItem],
    decisions: list[WorkItem],
) -> WeeklyLedger:
    end_date = as_of.date()
    start_date = end_date - timedelta(days=config.weekly_window_days - 1)
    prev_end_date = start_date - timedelta(days=1)
    prev_start_date = prev_end_date - timedelta(days=config.weekly_window_days - 1)

    tz = as_of.tzinfo
    week_start_dt = datetime.combine(start_date, time(0, 0), tzinfo=tz)
    prev_start_dt = datetime.combine(prev_start_date, time(0, 0), tzinfo=tz)
    prev_end_dt = datetime.combine(prev_end_date, time(23, 59, 59), tzinfo=tz)

    completed_by_proj: Counter[str] = Counter()
    completed_count = 0
    prev_completed_count = 0
    decisions_resolved = 0
    seen_week_done: set[tuple[str, str, date]] = set()
    seen_prev_done: set[tuple[str, str, date]] = set()

    for item in snapshot.items:
        done_ts = item.completed_at or (item.updated_at if item.status == "done" else None)
        if item.status == "done" and done_ts is not None:
            dedup_key = (item.project.lower(), item.title.lower(), done_ts.date())
            if week_start_dt <= done_ts <= as_of:
                if dedup_key not in seen_week_done:
                    seen_week_done.add(dedup_key)
                    completed_count += 1
                    completed_by_proj[item.project] += 1
            elif prev_start_dt <= done_ts <= prev_end_dt:
                if dedup_key not in seen_prev_done:
                    seen_prev_done.add(dedup_key)
                    prev_completed_count += 1
        if item.decision_resolved_at is not None and week_start_dt <= item.decision_resolved_at <= as_of:
            decisions_resolved += 1

    expense_by_cat: dict[str, float] = defaultdict(float)
    hours_by_proj: dict[str, float] = defaultdict(float)
    total_expense = 0.0
    total_income = 0.0
    total_hours = 0.0
    prev_expense = 0.0
    prev_hours = 0.0

    for entry in snapshot.ledger:
        if _date_in_range(entry.entry_date, start_date, end_date):
            total_hours += entry.hours
            if entry.hours > 0:
                hours_by_proj[entry.project] += entry.hours
            if entry.kind == "income":
                total_income += entry.amount
            elif entry.amount > 0:
                total_expense += entry.amount
                expense_by_cat[entry.category] += entry.amount
        elif _date_in_range(entry.entry_date, prev_start_date, prev_end_date):
            prev_hours += entry.hours
            if entry.kind != "income" and entry.amount > 0:
                prev_expense += entry.amount

    budget_remaining = (
        round(config.weekly_budget - total_expense, 2) if config.weekly_budget is not None else None
    )

    return WeeklyLedger(
        start_date=start_date,
        end_date=end_date,
        completed_count=completed_count,
        completed_by_project=tuple(sorted(completed_by_proj.items(), key=lambda kv: (-kv[1], kv[0]))),
        open_blockers_count=len(blockers),
        stale_blockers_count=sum(1 for b in blockers if b.is_stale),
        decisions_resolved_count=decisions_resolved,
        decisions_pending_count=len(decisions),
        total_hours=round(total_hours, 2),
        total_expense=round(total_expense, 2),
        total_income=round(total_income, 2),
        net_amount=round(total_income - total_expense, 2),
        currency=config.currency,
        budget=config.weekly_budget,
        budget_remaining=budget_remaining,
        expense_by_category=tuple(
            sorted(((k, round(v, 2)) for k, v in expense_by_cat.items()), key=lambda kv: (-kv[1], kv[0]))
        ),
        hours_by_project=tuple(
            sorted(((k, round(v, 2)) for k, v in hours_by_proj.items()), key=lambda kv: (-kv[1], kv[0]))
        ),
        prev_week_completed_count=prev_completed_count,
        prev_week_expense=round(prev_expense, 2),
        prev_week_hours=round(prev_hours, 2),
    )


def build_briefing(
    snapshot: WorkspaceSnapshot,
    config: BriefConfig,
    as_of: datetime | None = None,
    include_weekly: bool | None = None,
) -> BriefingData:
    """Build structured daily brief data for `as_of` (defaults to current time in configured tz)."""
    tz = parse_timezone(config.timezone_offset)
    if as_of is None:
        now = datetime.now(tz)
    elif as_of.tzinfo is None:
        now = as_of.replace(tzinfo=tz)
    else:
        now = as_of.astimezone(tz)

    window_start = now - timedelta(hours=config.window_hours)

    # 1. Outputs completed in the lookback window
    outputs: list[WorkItem] = []
    seen_output_keys: set[tuple[str, str]] = set()
    for item in snapshot.items:
        if item.status != "done":
            continue
        ts = item.completed_at or item.updated_at
        if _in_window(ts, window_start, now):
            dedup_key = (item.project.lower(), item.title.lower())
            if dedup_key not in seen_output_keys:
                seen_output_keys.add(dedup_key)
                outputs.append(item)

    outputs.sort(
        key=lambda i: (i.completed_at or i.updated_at or window_start, i.title),
        reverse=True,
    )

    # 2. Active blockers sorted by longest stall first
    blockers: list[BlockerItem] = []
    for item in snapshot.items:
        if item.status != "blocked":
            continue
        since = item.blocked_since or item.updated_at or now
        days_blocked = max(0, (now.date() - since.date()).days)
        blockers.append(
            BlockerItem(
                item=item,
                days_blocked=days_blocked,
                is_stale=days_blocked >= config.stale_blocker_days,
            )
        )
    blockers.sort(key=lambda b: (-b.days_blocked, b.item.title))

    # 3. Pending decisions sorted by earliest deadline first
    decisions: list[WorkItem] = [item for item in snapshot.items if item.status == "needs_decision"]
    decisions.sort(
        key=lambda d: (
            d.decision_deadline is None,
            d.decision_deadline or date.max,
            d.title,
        )
    )

    # 4. Weekly ledger on Sundays (or explicit override)
    attach_weekly = (now.weekday() == config.weekly_day) if include_weekly is None else include_weekly
    weekly_ledger = (
        _build_weekly_ledger(snapshot, now, config, blockers, decisions) if attach_weekly else None
    )

    limit = config.max_items_per_section
    return BriefingData(
        title=config.title,
        lang=config.lang,
        generated_at=now,
        window_start=window_start,
        window_end=now,
        outputs=tuple(outputs[:limit]),
        outputs_total=len(outputs),
        blockers=tuple(blockers[:limit]),
        blockers_total=len(blockers),
        decisions=tuple(decisions[:limit]),
        decisions_total=len(decisions),
        weekly_ledger=weekly_ledger,
        warnings=snapshot.warnings,
    )
