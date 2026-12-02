"""Tests for data models and atomic JSON storage."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from tools.status_board.models import (
    BoardConfig,
    BoardState,
    DecisionItem,
    QuotaItem,
    TaskItem,
)
from tools.status_board.store import BoardStore, StoreError


class TestModels(unittest.TestCase):
    def test_task_validation(self) -> None:
        task = TaskItem(id="t-1", title="Build release notes", owner="alex", status="running")
        self.assertFalse(task.is_terminal)
        restored = TaskItem.from_dict(task.to_dict())
        self.assertEqual(restored, task)

        with self.assertRaises(ValueError):
            TaskItem(id="  ", title="Missing id")
        with self.assertRaises(ValueError):
            TaskItem(id="t-2", title="Bad status", status="unknown")
        with self.assertRaises(ValueError):
            TaskItem(id="t-3", title="Bad priority", priority="urgent")

    def test_quota_levels_and_validation(self) -> None:
        ok_q = QuotaItem(id="q-1", label="Pool A", used=40, limit=100, unit="req")
        self.assertEqual(ok_q.level, "ok")
        self.assertFalse(ok_q.is_alert)
        self.assertEqual(ok_q.remaining, 60)

        warn_q = QuotaItem(id="q-2", label="Pool A", used=82, limit=100)
        self.assertEqual(warn_q.level, "warn")
        self.assertTrue(warn_q.is_alert)

        crit_q = QuotaItem(id="q-3", label="Pool A", used=96, limit=100)
        self.assertEqual(crit_q.level, "critical")

        full_q = QuotaItem(id="q-4", label="Pool A", used=105, limit=100)
        self.assertEqual(full_q.level, "exhausted")
        self.assertEqual(full_q.remaining, 0.0)

        with self.assertRaises(ValueError):
            QuotaItem(id="q-bad", label="Bad", used=-1, limit=10)
        with self.assertRaises(ValueError):
            QuotaItem(id="q-bad2", label="Bad", used=1, limit=0)
        with self.assertRaises(ValueError):
            QuotaItem(id="q-bad3", label="Bad", used=1, limit=10, warn_threshold=0.95, critical_threshold=0.8)

    def test_decision_validation(self) -> None:
        item = DecisionItem(
            id="d-1",
            title="Approve nightly rollout",
            options=["Approve", "Delay", "  "],
            urgency="urgent",
        )
        self.assertEqual(item.options, ["Approve", "Delay"])
        self.assertFalse(item.is_terminal)
        self.assertEqual(DecisionItem.from_dict(item.to_dict()), item)

        with self.assertRaises(ValueError):
            DecisionItem(id="d-2", title="Bad urgency", urgency="critical")
        with self.assertRaises(ValueError):
            DecisionItem(id="d-3", title="Bad status", status="approved")

    def test_board_config_validation(self) -> None:
        cfg = BoardConfig(language="en", retire_mode="collapse", section_order=["decisions", "tasks", "quotas"])
        self.assertEqual(BoardConfig.from_dict(cfg.to_dict()), cfg)

        with self.assertRaises(ValueError):
            BoardConfig(language="fr")
        with self.assertRaises(ValueError):
            BoardConfig(retire_mode="archive")
        with self.assertRaises(ValueError):
            BoardConfig(section_order=["tasks", "unknown"])
        with self.assertRaises(ValueError):
            BoardConfig(max_chars=50)


class TestBoardStore(unittest.TestCase):
    def test_save_load_roundtrip_and_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "state.json"
            store = BoardStore(state_path)
            self.assertFalse(store.exists())

            fresh = store.load(BoardConfig(board_id="ops", language="en"))
            self.assertEqual(fresh.config.board_id, "ops")

            fresh.tasks["t-1"] = TaskItem(id="t-1", title="Sync logs", owner="maya", status="running")
            fresh.quotas["q-1"] = QuotaItem(id="q-1", label="Daily Calls", used=25, limit=100, unit="req")
            fresh.decisions["d-1"] = DecisionItem(id="d-1", title="Rotate token?")
            store.save(fresh)

            self.assertTrue(store.exists())
            reloaded = store.load()
            self.assertEqual(reloaded.config.board_id, "ops")
            self.assertEqual(reloaded.tasks["t-1"].title, "Sync logs")
            self.assertEqual(reloaded.quotas["q-1"].used, 25)
            self.assertEqual(reloaded.decisions["d-1"].title, "Rotate token?")

            written = store.append_archive([{"kind": "task", "id": "t-0"}, {"kind": "task", "id": "t-1"}])
            self.assertEqual(written, 2)
            self.assertEqual(len(store.read_archive()), 2)
            self.assertEqual(len(store.read_archive(limit=1)), 1)
            self.assertEqual(store.read_archive(limit=1)[0]["id"], "t-1")

    def test_corrupt_state_raises_store_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "broken.json"
            state_path.write_text("{not valid json", encoding="utf-8")
            store = BoardStore(state_path)
            with self.assertRaises(StoreError):
                store.load()

            state_path.write_text("[1, 2, 3]", encoding="utf-8")
            with self.assertRaises(StoreError):
                store.load()


if __name__ == "__main__":
    unittest.main()
