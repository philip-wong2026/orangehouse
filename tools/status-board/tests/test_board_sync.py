"""Tests for single-message in-place refresh and automatic card retirement."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from tools.status_board.adapters import MemoryAdapter
from tools.status_board.board import StatusBoard
from tools.status_board.models import BoardConfig


class TestBoardSync(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_path = Path(self._tmp.name) / "board.json"
        self.t0 = datetime(2026, 6, 1, 9, 0, 0, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_full_single_card_lifecycle_delete_mode(self) -> None:
        board = StatusBoard(self.state_path, default_config=BoardConfig(retire_mode="delete"))
        adapter = MemoryAdapter()

        # 1. Empty board stays idle and posts nothing.
        r0 = board.sync(adapter, now=self.t0)
        self.assertEqual(r0.action, "idle")
        self.assertIsNone(r0.message_id)
        self.assertEqual(len(adapter.messages), 0)

        # 2. First task arrives -> posts one live card.
        board.upsert_task("t-1", title="Build package", owner="alex", status="running", now=self.t0)
        board.set_quota("q-1", label="Pool A", used=40, limit=100, unit="req", now=self.t0)
        r1 = board.sync(adapter, now=self.t0)
        self.assertEqual(r1.action, "posted")
        self.assertEqual(r1.message_id, "msg-1")
        self.assertEqual(len(adapter.messages), 1)

        # 3. Repeated sync with no substantive change -> noop (no extra edit).
        r2 = board.sync(adapter, now=self.t0 + timedelta(seconds=30))
        self.assertEqual(r2.action, "noop")
        self.assertEqual(r2.message_id, "msg-1")
        self.assertEqual(len(adapter.history), 1)

        # 4. Update progress and add decision -> edits same message in place.
        t1 = self.t0 + timedelta(minutes=1)
        board.upsert_task("t-1", progress="80%", now=t1)
        board.add_decision("d-1", title="Enable cache?", options=["Yes", "No"], now=t1)
        r3 = board.sync(adapter, now=t1)
        self.assertEqual(r3.action, "updated")
        self.assertEqual(r3.message_id, "msg-1")
        self.assertEqual(len(adapter.messages), 1)
        self.assertIn("80%", adapter.messages["msg-1"].markdown)
        self.assertIn("Enable cache?", adapter.messages["msg-1"].markdown)

        # 5. If someone manually deletes the message in chat, sync recreates it.
        del adapter.messages["msg-1"]
        t2 = self.t0 + timedelta(minutes=2)
        board.upsert_task("t-1", progress="95%", now=t2)
        r4 = board.sync(adapter, now=t2)
        self.assertEqual(r4.action, "recreated")
        self.assertEqual(r4.message_id, "msg-2")
        self.assertEqual(len(adapter.messages), 1)

        # 6. Complete task and resolve decision -> sweeps items and withdraws the card.
        t3 = self.t0 + timedelta(minutes=3)
        board.complete_task("t-1", note="build green", now=t3)
        board.resolve_decision("d-1", resolution="Yes", now=t3)
        r5 = board.sync(adapter, now=t3)
        self.assertEqual(r5.action, "deleted")
        self.assertIsNone(r5.message_id)
        self.assertEqual(r5.swept_count, 2)
        self.assertEqual(len(adapter.messages), 0)

        archive = board.read_archive()
        kinds = [entry["kind"] for entry in archive]
        self.assertEqual(kinds, ["task", "decision", "card_retired"])

        # 7. Next task starts a fresh card cleanly.
        t4 = self.t0 + timedelta(minutes=4)
        board.upsert_task("t-2", title="Publish docs", owner="maya", status="running", now=t4)
        r6 = board.sync(adapter, now=t4)
        self.assertEqual(r6.action, "posted")
        self.assertEqual(r6.message_id, "msg-3")

    def test_collapse_mode_and_delete_fallback(self) -> None:
        board = StatusBoard(self.state_path, default_config=BoardConfig(retire_mode="delete"))
        # Channel refuses deletes -> must fall back to collapsing in place.
        adapter = MemoryAdapter(allow_delete=False)

        board.upsert_task("t-1", title="Run check", status="running", now=self.t0)
        r1 = board.sync(adapter, now=self.t0)
        self.assertEqual(r1.action, "posted")

        board.complete_task("t-1", now=self.t0 + timedelta(seconds=10))
        r2 = board.sync(adapter, now=self.t0 + timedelta(seconds=10))
        self.assertEqual(r2.action, "collapsed")
        self.assertEqual(r2.message_id, "msg-1")
        self.assertTrue(adapter.messages["msg-1"].collapsed)

        # Repeated sync while collapsed is a noop.
        r3 = board.sync(adapter, now=self.t0 + timedelta(seconds=20))
        self.assertEqual(r3.action, "noop")

        # New task un-collapses the same message in place.
        board.upsert_task("t-2", title="Follow-up job", status="running", now=self.t0 + timedelta(seconds=30))
        r4 = board.sync(adapter, now=self.t0 + timedelta(seconds=30))
        self.assertEqual(r4.action, "updated")
        self.assertEqual(r4.message_id, "msg-1")
        self.assertFalse(adapter.messages["msg-1"].collapsed)

    def test_quota_alert_prevents_card_retirement_until_cleared(self) -> None:
        board = StatusBoard(self.state_path)
        adapter = MemoryAdapter()

        board.upsert_task("t-1", title="Batch sync", status="running", now=self.t0)
        board.set_quota("q-1", label="Daily Pool", used=92, limit=100, now=self.t0)
        board.sync(adapter, now=self.t0)

        # Task finishes, but quota is still in warn state -> card stays live.
        board.complete_task("t-1", now=self.t0 + timedelta(seconds=10))
        r2 = board.sync(adapter, now=self.t0 + timedelta(seconds=10))
        self.assertEqual(r2.action, "updated")
        self.assertEqual(r2.swept_count, 1)
        self.assertIn("msg-1", adapter.messages)

        # Quota resets to healthy -> card auto-retires.
        board.set_quota("q-1", used=0, limit=100, now=self.t0 + timedelta(seconds=20))
        r3 = board.sync(adapter, now=self.t0 + timedelta(seconds=20))
        self.assertEqual(r3.action, "deleted")
        self.assertEqual(len(adapter.messages), 0)

    def test_keep_mode_retains_empty_card(self) -> None:
        board = StatusBoard(self.state_path, default_config=BoardConfig(retire_mode="keep"))
        adapter = MemoryAdapter()

        board.upsert_task("t-1", title="One-off task", status="running", now=self.t0)
        board.sync(adapter, now=self.t0)

        board.complete_task("t-1", now=self.t0 + timedelta(seconds=5))
        r2 = board.sync(adapter, now=self.t0 + timedelta(seconds=5))
        self.assertEqual(r2.action, "updated")
        self.assertEqual(r2.message_id, "msg-1")
        self.assertIn("msg-1", adapter.messages)

    def test_reopen_task_force_sync_and_remove_quota(self) -> None:
        board = StatusBoard(
            self.state_path,
            default_config=BoardConfig(done_retention_seconds=300),
        )
        adapter = MemoryAdapter()

        board.upsert_task("t-1", title="Check build", status="running", now=self.t0)
        board.complete_task("t-1", now=self.t0 + timedelta(seconds=10))
        reopened = board.upsert_task("t-1", status="running", progress="re-running", now=self.t0 + timedelta(seconds=20))
        self.assertIsNone(reopened.completed_at)
        self.assertEqual(reopened.status, "running")

        board.set_quota("q-1", label="Pool A", used=10, limit=100, now=self.t0)
        self.assertTrue(board.remove_quota("q-1", now=self.t0))
        self.assertFalse(board.remove_quota("q-missing", now=self.t0))

        r1 = board.sync(adapter, now=self.t0 + timedelta(seconds=20))
        self.assertEqual(r1.action, "posted")

        # force=True updates even when content_hash has not changed.
        r2 = board.sync(adapter, force=True, now=self.t0 + timedelta(seconds=25))
        self.assertEqual(r2.action, "updated")
        self.assertEqual(len(adapter.history), 2)


if __name__ == "__main__":
    unittest.main()
