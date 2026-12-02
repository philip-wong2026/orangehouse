"""Unit tests for daily brief analysis and Sunday weekly ledger logic."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import unittest

from tools.daily_brief.analyzer import build_briefing
from tools.daily_brief.collector import LedgerEntry, WorkItem, WorkspaceSnapshot
from tools.daily_brief.config import BriefConfig

TZ_CN = timezone(timedelta(hours=8))


class TestAnalyzer(unittest.TestCase):
    def _sample_snapshot(self) -> WorkspaceSnapshot:
        items = (
            WorkItem(
                id="T-1",
                title="Ship backup tool",
                status="done",
                project="Infra",
                owner="Alex",
                completed_at=datetime(2026, 3, 7, 16, 0, tzinfo=TZ_CN),
            ),
            WorkItem(
                id="T-1-dup",
                title="Ship backup tool",
                status="done",
                project="Infra",
                owner="Alex",
                completed_at=datetime(2026, 3, 7, 18, 0, tzinfo=TZ_CN),
            ),
            WorkItem(
                id="T-2",
                title="Midweek cleanup",
                status="done",
                project="HomeOps",
                owner="Sam",
                completed_at=datetime(2026, 3, 4, 11, 0, tzinfo=TZ_CN),
                decision_resolved_at=datetime(2026, 3, 4, 10, 0, tzinfo=TZ_CN),
            ),
            WorkItem(
                id="T-prev",
                title="Previous week task",
                status="done",
                project="Infra",
                owner="Alex",
                completed_at=datetime(2026, 2, 26, 15, 0, tzinfo=TZ_CN),
            ),
            WorkItem(
                id="B-1",
                title="Sensor disconnect",
                status="blocked",
                project="HomeOps",
                owner="Lin",
                blocked_since=datetime(2026, 3, 5, 9, 0, tzinfo=TZ_CN),
                blocker_reason="Cable loose",
            ),
            WorkItem(
                id="B-2",
                title="Fresh build break",
                status="blocked",
                project="Infra",
                owner="Alex",
                blocked_since=datetime(2026, 3, 8, 7, 0, tzinfo=TZ_CN),
                blocker_reason="Missing fixture",
            ),
            WorkItem(
                id="D-1",
                title="Later decision",
                status="needs_decision",
                project="Docs",
                decision_deadline=date(2026, 3, 12),
            ),
            WorkItem(
                id="D-2",
                title="Urgent decision",
                status="needs_decision",
                project="Infra",
                decision_deadline=date(2026, 3, 9),
                decision_options=("A", "B"),
            ),
        )
        ledger = (
            LedgerEntry(
                entry_date=date(2026, 3, 3),
                category="Cloud",
                description="Storage",
                amount=20.0,
                hours=1.5,
                project="Infra",
                kind="expense",
            ),
            LedgerEntry(
                entry_date=date(2026, 3, 6),
                category="API",
                description="Tokens",
                amount=35.0,
                hours=3.0,
                project="Infra",
                kind="expense",
            ),
            LedgerEntry(
                entry_date=date(2026, 3, 7),
                category="Refund",
                description="Credit",
                amount=10.0,
                hours=0.0,
                project="Infra",
                kind="income",
            ),
            LedgerEntry(
                entry_date=date(2026, 2, 27),
                category="API",
                description="Prior week tokens",
                amount=40.0,
                hours=2.0,
                project="Infra",
                kind="expense",
            ),
        )
        return WorkspaceSnapshot(items=items, ledger=ledger)

    def test_saturday_omits_weekly_ledger_and_filters_24h_window(self) -> None:
        cfg = BriefConfig(workspace=Path("."), weekly_budget=100.0)
        saturday = datetime(2026, 3, 7, 20, 0, tzinfo=TZ_CN)
        brief = build_briefing(self._sample_snapshot(), cfg, as_of=saturday)

        self.assertIsNone(brief.weekly_ledger)
        # Deduplicated T-1 and T-1-dup -> 1 output in 24h window
        self.assertEqual(brief.outputs_total, 1)
        self.assertEqual(brief.outputs[0].title, "Ship backup tool")
        # Decisions sorted by earliest deadline first
        self.assertEqual([d.title for d in brief.decisions], ["Urgent decision", "Later decision"])

    def test_sunday_automatically_attaches_weekly_ledger(self) -> None:
        cfg = BriefConfig(workspace=Path("."), weekly_budget=50.0, stale_blocker_days=2)
        sunday = datetime(2026, 3, 8, 8, 30, tzinfo=TZ_CN)
        brief = build_briefing(self._sample_snapshot(), cfg, as_of=sunday)

        # Past 24h window: 2026-03-07 08:30 to 2026-03-08 08:30 -> captures T-1 (deduped)
        self.assertEqual(brief.outputs_total, 1)
        # Blockers sorted by longest stall first; B-1 stalled 3 days (stale), B-2 stalled 0 days
        self.assertEqual(len(brief.blockers), 2)
        self.assertEqual(brief.blockers[0].item.id, "B-1")
        self.assertEqual(brief.blockers[0].days_blocked, 3)
        self.assertTrue(brief.blockers[0].is_stale)
        self.assertFalse(brief.blockers[1].is_stale)

        self.assertIsNotNone(brief.weekly_ledger)
        wl = brief.weekly_ledger
        assert wl is not None
        self.assertEqual(wl.start_date, date(2026, 3, 2))
        self.assertEqual(wl.end_date, date(2026, 3, 8))
        # Completed in week: T-1 (deduped with T-1-dup) and T-2 -> 2 distinct completions
        self.assertEqual(wl.completed_count, 2)
        self.assertEqual(wl.prev_week_completed_count, 1)
        self.assertEqual(wl.decisions_resolved_count, 1)
        self.assertEqual(wl.decisions_pending_count, 2)
        self.assertEqual(wl.total_hours, 4.5)
        self.assertEqual(wl.prev_week_hours, 2.0)
        self.assertEqual(wl.total_expense, 55.0)
        self.assertEqual(wl.total_income, 10.0)
        self.assertEqual(wl.net_amount, -45.0)
        self.assertEqual(wl.budget_remaining, -5.0)
        self.assertEqual(wl.prev_week_expense, 40.0)

    def test_weekly_override_and_section_limit(self) -> None:
        cfg = BriefConfig(workspace=Path("."), max_items_per_section=1)
        sunday = datetime(2026, 3, 8, 8, 30, tzinfo=TZ_CN)
        brief = build_briefing(self._sample_snapshot(), cfg, as_of=sunday, include_weekly=False)
        self.assertIsNone(brief.weekly_ledger)
        self.assertEqual(brief.blockers_total, 2)
        self.assertEqual(len(brief.blockers), 1)
        self.assertEqual(brief.decisions_total, 2)
        self.assertEqual(len(brief.decisions), 1)


if __name__ == "__main__":
    unittest.main()
