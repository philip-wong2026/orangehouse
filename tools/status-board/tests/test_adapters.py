"""Tests for channel adapters and platform payload formatters."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from tools.status_board.adapters import (
    AdapterError,
    DeleteNotSupportedError,
    FilePreviewAdapter,
    MessageNotFoundError,
    WebhookAdapter,
    build_feishu_card,
    build_slack_payload,
    build_telegram_payload,
    build_webhook_payload,
)
from tools.status_board.models import BoardConfig, BoardState, DecisionItem, QuotaItem, TaskItem
from tools.status_board.renderer import render_card


class TestPayloadBuilders(unittest.TestCase):
    def setUp(self) -> None:
        state = BoardState(config=BoardConfig(board_id="ops", language="en"))
        state.tasks["t-1"] = TaskItem(id="t-1", title="Check backups", owner="alex", status="running")
        state.quotas["q-1"] = QuotaItem(id="q-1", label="Pool A", used=50, limit=100, unit="req")
        state.decisions["d-1"] = DecisionItem(id="d-1", title="Deploy v2?", options=["Yes", "Wait"])
        self.card = render_card(state)

    def test_generic_webhook_payload(self) -> None:
        payload = build_webhook_payload(self.card)
        self.assertEqual(payload["board_id"], "ops")
        self.assertEqual(len(payload["sections"]), 3)
        self.assertIn("content_hash", payload)

    def test_slack_payload(self) -> None:
        payload = build_slack_payload(self.card, channel="sample-channel")
        self.assertEqual(payload["channel"], "sample-channel")
        self.assertEqual(payload["blocks"][0]["type"], "header")
        section_blocks = [b for b in payload["blocks"] if b["type"] == "section"]
        self.assertEqual(len(section_blocks), 3)

    def test_feishu_card_payload(self) -> None:
        payload = build_feishu_card(self.card)
        self.assertEqual(payload["schema"], "2.0")
        self.assertEqual(payload["header"]["template"], "blue")
        self.assertGreaterEqual(len(payload["body"]["elements"]), 5)

    def test_telegram_payload(self) -> None:
        payload = build_telegram_payload(self.card, chat_id="sample-chat")
        self.assertEqual(payload["chat_id"], "sample-chat")
        self.assertIn("Check backups", payload["text"])


class TestFilePreviewAdapter(unittest.TestCase):
    def test_post_update_missing_and_delete(self) -> None:
        state = BoardState(config=BoardConfig(language="en"))
        state.tasks["t-1"] = TaskItem(id="t-1", title="Initial task", status="running")
        card1 = render_card(state)

        with tempfile.TemporaryDirectory() as tmpdir:
            preview = Path(tmpdir) / "preview.md"
            adapter = FilePreviewAdapter(preview)
            msg_id = adapter.post(card1)
            self.assertTrue(preview.exists())
            self.assertIn("Initial task", preview.read_text(encoding="utf-8"))

            state.tasks["t-1"].progress = "50%"
            card2 = render_card(state)
            adapter.update(msg_id, card2)
            self.assertIn("50%", preview.read_text(encoding="utf-8"))

            adapter.delete(msg_id)
            self.assertFalse(preview.exists())

            with self.assertRaises(MessageNotFoundError):
                adapter.update(msg_id, card2)


class TestWebhookAdapter(unittest.TestCase):
    def test_http_mapping_and_error_handling(self) -> None:
        state = BoardState(config=BoardConfig(language="en"))
        state.tasks["t-1"] = TaskItem(id="t-1", title="Sync state", status="running")
        card = render_card(state)

        calls: list[tuple[str, str]] = []
        responses = [
            (201, {"message_id": "wh-42"}),
            (200, {"ok": True}),
            (404, {"error": "not found"}),
            (405, {"error": "method not allowed"}),
            (404, {"error": "already gone"}),
            (500, {"error": "server error"}),
        ]

        def fake_sender(method, url, body, headers):
            calls.append((method, url))
            return responses.pop(0)

        adapter = WebhookAdapter("https://example.invalid/hooks/board", http_sender=fake_sender)

        msg_id = adapter.post(card)
        self.assertEqual(msg_id, "wh-42")
        adapter.update(msg_id, card)
        with self.assertRaises(MessageNotFoundError):
            adapter.update(msg_id, card)
        with self.assertRaises(DeleteNotSupportedError):
            adapter.delete(msg_id)
        # 404 on delete is treated as already deleted.
        adapter.delete(msg_id)
        with self.assertRaises(AdapterError):
            adapter.post(card)

        self.assertEqual(
            calls,
            [
                ("POST", "https://example.invalid/hooks/board"),
                ("PATCH", "https://example.invalid/hooks/board/wh-42"),
                ("PATCH", "https://example.invalid/hooks/board/wh-42"),
                ("DELETE", "https://example.invalid/hooks/board/wh-42"),
                ("DELETE", "https://example.invalid/hooks/board/wh-42"),
                ("POST", "https://example.invalid/hooks/board"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
