"""Tests for auto-sweep lifecycle and idle-card retirement rules."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest

from tools.status_board.lifecycle import has_active_work, should_retire_card, sweep_state
from tools.status_board.models import (
    BoardConfig,
    BoardState,
    DecisionItem,
    QuotaItem,
    TaskItem,
    format_iso,
)


class TestLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self.t0 = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)

    def test_immediate_sweep_for_terminal_items(self) -> None:
        ts = format_iso(self.t0) or ""
        state = BoardState(config=BoardConfig(done_retention_seconds=0, decision_retention_seconds=0))
        state.tasks["t-run"] = TaskItem(id="t-run", title="Running job", status="running", updated_at=ts)
        state.tasks["t-done"] = TaskItem(
            id="t-done", title="Finished job", status="done", updated_at=ts, completed_at=ts
        )
        state.decisions["d-open"] = DecisionItem(id="d-open", title="Pick target env", created_at=ts)
        state.decisions["d-done"] = DecisionItem(
            id="d-done",
            title="Confirm copy",
            status="resolved",
            resolution="Approved",
            created_at=ts,
            resolved_at=ts,
        )

        result = sweep_state(state, now=self.t0)
        self.assertEqual(result.swept_task_ids, ("t-done",))
        self.assertEqual(result.swept_decision_ids, ("d-done",))
        self.assertEqual(result.total_swept, 2)
        self.assertEqual(state.archived_count, 2)
        self.assertIn("t-run", state.tasks)
        self.assertNotIn("t-done", state.tasks)
        self.assertIn("d-open", state.decisions)
        self.assertNotIn("d-done", state.decisions)

    def test_retention_window_delays_sweep(self) -> None:
        ts = format_iso(self.t0) or ""
        state = BoardState(config=BoardConfig(done_retention_seconds=300, decision_retention_seconds=120))
        state.tasks["t-done"] = TaskItem(
            id="t-done", title="Build docs", status="done", updated_at=ts, completed_at=ts
        )
        state.decisions["d-done"] = DecisionItem(
            id="d-done", title="Ship today?", status="dismissed", created_at=ts, resolved_at=ts
        )

        # 60s later: neither exceeds its grace period.
        early = sweep_state(state, now=self.t0 + timedelta(seconds=60))
        self.assertEqual(early.total_swept, 0)
        self.assertIn("t-done", state.tasks)
        self.assertIn("d-done", state.decisions)

        # 180s later: decision sweeps, task still stays.
        mid = sweep_state(state, now=self.t0 + timedelta(seconds=180))
        self.assertEqual(mid.swept_decision_ids, ("d-done",))
        self.assertEqual(mid.swept_task_ids, ())
        self.assertIn("t-done", state.tasks)

        # 305s later: task sweeps too.
        late = sweep_state(state, now=self.t0 + timedelta(seconds=305))
        self.assertEqual(late.swept_task_ids, ("t-done",))
        self.assertEqual(len(state.tasks), 0)

    def test_keep_failed_tasks_option(self) -> None:
        ts = format_iso(self.t0) or ""
        state = BoardState(config=BoardConfig(keep_failed_tasks=True))
        state.tasks["t-ok"] = TaskItem(id="t-ok", title="Lint", status="done", updated_at=ts, completed_at=ts)
        state.tasks["t-err"] = TaskItem(
            id="t-err", title="Deploy", status="failed", updated_at=ts, completed_at=ts
        )

        res = sweep_state(state, now=self.t0)
        self.assertEqual(res.swept_task_ids, ("t-ok",))
        self.assertIn("t-err", state.tasks)

    def test_should_retire_card_respects_quota_alerts_and_config(self) -> None:
        state = BoardState()
        self.assertTrue(should_retire_card(state))
        self.assertFalse(has_active_work(state))

        # Healthy quota alone still allows retiring the card when no active work remains.
        state.quotas["q-1"] = QuotaItem(id="q-1", label="Pool A", used=30, limit=100)
        self.assertTrue(should_retire_card(state))

        # Warning/critical quota holds the card open if keep_card_on_quota_alert is True.
        state.quotas["q-1"] = QuotaItem(id="q-1", label="Pool A", used=90, limit=100)
        self.assertFalse(should_retire_card(state))

        # Disabling retire_when_no_active_work always keeps the card.
        state.quotas["q-1"] = QuotaItem(id="q-1", label="Pool A", used=10, limit=100)
        state.config.retire_when_no_active_work = False
        self.assertFalse(should_retire_card(state))


if __name__ == "__main__":
    unittest.main()
