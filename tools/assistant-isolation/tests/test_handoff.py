"""Unit tests for the cross-boundary file handoff queue."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from tools.assistant_isolation.conclusion import ConclusionViolationError
from tools.assistant_isolation.handoff import read_response, submit_request, write_response


class TestHandoff(unittest.TestCase):
    def test_submit_respond_and_read_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            handoff_dir = Path(tmp) / "handoff"
            req_path = submit_request(
                handoff_dir,
                request_id="req-001",
                topic="schedule",
                question="Is Thursday evening free?",
            )
            self.assertTrue(req_path.exists())

            resp_path = write_response(
                handoff_dir,
                request_id="req-001",
                conclusion="Conflict: Thursday evening already has a personal appointment.",
            )
            self.assertTrue(resp_path.exists())

            resp = read_response(handoff_dir, "req-001")
            self.assertEqual(resp.request_id, "req-001")
            self.assertEqual(resp.status, "answered")
            self.assertEqual(
                resp.conclusion,
                "Conflict: Thursday evening already has a personal appointment.",
            )

    def test_write_response_blocks_leaks_and_supports_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            handoff_dir = Path(tmp) / "handoff"
            with self.assertRaises(ConclusionViolationError):
                write_response(
                    handoff_dir,
                    request_id="req-002",
                    conclusion="You have $3,200 left in checking. Safe to spend.",
                )

            resp_path = write_response(
                handoff_dir,
                request_id="req-002",
                conclusion="You have $3,200 left in checking. Safe to spend.",
                fail_closed=True,
            )
            resp = read_response(handoff_dir, "req-002")
            self.assertTrue(resp_path.exists())
            self.assertEqual(resp.status, "redacted")
            self.assertNotIn("3,200", resp.conclusion)

    def test_read_response_rejects_tampered_extra_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            handoff_dir = Path(tmp) / "handoff"
            resp_dir = handoff_dir / "responses"
            resp_dir.mkdir(parents=True)
            tampered = resp_dir / "req-003.json"
            tampered.write_text(
                json.dumps(
                    {
                        "id": "req-003",
                        "status": "answered",
                        "conclusion": "Yes: Thursday evening is free.",
                        "responded_at": "2026-12-01T12:00:00Z",
                        "raw_private_notes": "leaked dump",
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ConclusionViolationError):
                read_response(handoff_dir, "req-003")

    def test_rejects_path_traversal_request_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            handoff_dir = Path(tmp) / "handoff"
            with self.assertRaises(ValueError):
                submit_request(
                    handoff_dir,
                    request_id="../escape",
                    topic="test",
                    question="blocked?",
                )


if __name__ == "__main__":
    unittest.main()
