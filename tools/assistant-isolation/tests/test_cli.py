"""End-to-end tests for the assistant_isolation CLI."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools.assistant_isolation.cli import main

REPO_ROOT = Path(__file__).resolve().parents[1]


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


class TestCLI(unittest.TestCase):
    def test_init_layout_then_audit_check_fs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "demo-space"
            code, out, _ = _run_cli(["init-layout", "--root", str(root)])
            self.assertEqual(code, 0)
            self.assertIn("Initialized isolated layout", out)

            code, out, _ = _run_cli(
                [
                    "audit",
                    "--config",
                    str(root / "isolation-policy.json"),
                    "--check-fs",
                    "--json",
                ]
            )
            self.assertEqual(code, 0)
            payload = json.loads(out)
            self.assertTrue(payload["passed"])
            self.assertEqual(payload["error_count"], 0)

    def test_audit_example_files(self) -> None:
        code, out, _ = _run_cli(
            [
                "audit",
                "--config",
                str(REPO_ROOT / "examples" / "private-assistant" / "isolation-policy.example.json"),
                "--claude-settings",
                str(REPO_ROOT / "examples" / "work-assistant" / "claude-settings.example.json"),
            ]
        )
        self.assertEqual(code, 0)
        self.assertIn("Audit result: PASS", out)

    def test_check_conclusion_exit_codes(self) -> None:
        code_ok, out_ok, _ = _run_cli(
            ["check-conclusion", "--text", "Yes: Thursday evening is open."]
        )
        self.assertEqual(code_ok, 0)
        self.assertIn("OK:", out_ok)

        code_bad, out_bad, _ = _run_cli(
            ["check-conclusion", "--text", "Balance is $800. Go ahead."]
        )
        self.assertEqual(code_bad, 2)
        self.assertIn("REJECTED:", out_bad)

    def test_handoff_cli_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            handoff_dir = str(Path(tmp) / "handoff")
            c1, _, _ = _run_cli(
                [
                    "handoff-request",
                    "--dir",
                    handoff_dir,
                    "--id",
                    "req-100",
                    "--topic",
                    "budget",
                    "--question",
                    "Can we buy the desk lamp this month?",
                ]
            )
            self.assertEqual(c1, 0)

            c2_bad, _, err = _run_cli(
                [
                    "handoff-respond",
                    "--dir",
                    handoff_dir,
                    "--id",
                    "req-100",
                    "--conclusion",
                    "Yes, we have $450 left. Buy it.",
                ]
            )
            self.assertEqual(c2_bad, 2)
            self.assertIn("REJECTED:", err)

            c2_ok, _, _ = _run_cli(
                [
                    "handoff-respond",
                    "--dir",
                    handoff_dir,
                    "--id",
                    "req-100",
                    "--conclusion",
                    "Yes: this month's household budget covers that purchase.",
                ]
            )
            self.assertEqual(c2_ok, 0)

            c3, out3, _ = _run_cli(
                ["handoff-read", "--dir", handoff_dir, "--id", "req-100"]
            )
            self.assertEqual(c3, 0)
            self.assertIn("covers that purchase", out3)


if __name__ == "__main__":
    unittest.main()
