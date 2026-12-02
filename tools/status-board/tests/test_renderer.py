"""Tests for single-card rendering, section sorting, i18n, and content hashing."""

from __future__ import annotations

import unittest

from tools.status_board.models import (
    BoardConfig,
    BoardState,
    DecisionItem,
    QuotaItem,
    TaskItem,
)
from tools.status_board.renderer import render_card, render_collapsed_card


class TestRenderer(unittest.TestCase):
    def _sample_state(self, language: str = "zh") -> BoardState:
        state = BoardState(config=BoardConfig(board_id="demo", language=language))
        state.tasks["t-queued"] = TaskItem(
            id="t-queued", title="Prepare weekly backup", owner="sam", status="queued"
        )
        state.tasks["t-blocked"] = TaskItem(
            id="t-blocked",
            title="Verify staging config",
            owner="alex",
            status="blocked",
            priority="high",
            note="waiting on env key",
        )
        state.tasks["t-run"] = TaskItem(
            id="t-run",
            title="Generate changelog",
            owner="maya",
            status="running",
            progress="60%",
        )
        state.quotas["q-ok"] = QuotaItem(
            id="q-ok", label="Pool B", used=20, limit=100, unit="req"
        )
        state.quotas["q-crit"] = QuotaItem(
            id="q-crit", label="Pool A", used=96, limit=100, unit="req", reset_at="00:00 UTC"
        )
        state.decisions["d-norm"] = DecisionItem(
            id="d-norm",
            title="Archive old logs?",
            options=["Yes", "Keep 7d"],
            requester="sam",
        )
        state.decisions["d-urg"] = DecisionItem(
            id="d-urg",
            title="Pause batch 3?",
            summary="Rate limit close to cap",
            options=["Pause", "Continue"],
            requester="alex",
            urgency="urgent",
            due_at="20:00",
        )
        state.updated_at = "2026-06-01T10:00:00Z"
        return state

    def test_chinese_sections_and_ordering(self) -> None:
        state = self._sample_state(language="zh")
        card = render_card(state)

        self.assertEqual([s.key for s in card.sections], ["tasks", "quotas", "decisions"])
        self.assertIn("派活 (3)", card.markdown)
        self.assertIn("额度 (2)", card.markdown)
        self.assertIn("等你定的事 (2)", card.markdown)

        # Blocked task must appear before running and queued.
        tasks_lines = card.sections[0].lines
        self.assertIn("Verify staging config", tasks_lines[0])
        self.assertIn("Generate changelog", tasks_lines[1])
        self.assertIn("Prepare weekly backup", tasks_lines[2])

        # Critical quota appears before healthy quota.
        quota_lines = card.sections[1].lines
        self.assertIn("Pool A", quota_lines[0])
        self.assertIn("告急", quota_lines[0])
        self.assertIn("Pool B", quota_lines[1])

        # Urgent decision appears first.
        decision_lines = card.sections[2].lines
        self.assertIn("Pause batch 3?", decision_lines[0])
        self.assertIn("急", decision_lines[0])

    def test_english_rendering_and_collapsed_card(self) -> None:
        state = self._sample_state(language="en")
        card = render_card(state)
        self.assertIn("Dispatched Tasks (3)", card.markdown)
        self.assertIn("Quotas (2)", card.markdown)
        self.assertIn("Pending Decisions (2)", card.markdown)

        collapsed = render_collapsed_card(state)
        self.assertTrue(collapsed.collapsed)
        self.assertIn("All Clear", collapsed.markdown)

    def test_content_hash_ignores_updated_at_only_changes(self) -> None:
        state = self._sample_state(language="zh")
        card1 = render_card(state)
        state.updated_at = "2026-06-01T10:05:00Z"
        card2 = render_card(state)
        self.assertEqual(card1.content_hash, card2.content_hash)

        # Changing actual content must change the content_hash.
        state.tasks["t-run"].progress = "85%"
        card3 = render_card(state)
        self.assertNotEqual(card1.content_hash, card3.content_hash)

    def test_overflow_and_max_chars_clamping(self) -> None:
        state = BoardState(config=BoardConfig(language="en", max_tasks_shown=2, max_chars=260))
        for idx in range(5):
            state.tasks[f"t-{idx}"] = TaskItem(
                id=f"t-{idx}",
                title=f"Long task description number {idx} with extra words",
                owner="worker-a",
                status="running",
            )
        card = render_card(state)
        self.assertIn("... and 3 more", card.sections[0].lines[-1])
        self.assertLessEqual(len(card.markdown), 260)
        self.assertLessEqual(len(card.plain_text), 260)


if __name__ == "__main__":
    unittest.main()
