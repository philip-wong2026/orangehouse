"""End-to-end CLI tests including idempotency, dry-run, and sample workspace."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from tools.daily_brief.cli import main

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_WORKSPACE = REPO_ROOT / "examples" / "sample_workspace"


class TestCLI(unittest.TestCase):
    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            code = main(argv)
        return code, stdout_buf.getvalue(), stderr_buf.getvalue()

    def test_sample_workspace_sunday_dry_run_en_and_zh(self) -> None:
        code, out, err = self._run_cli(
            [
                "--workspace",
                str(SAMPLE_WORKSPACE),
                "--as-of",
                "2026-03-08",
                "--dry-run",
            ]
        )
        self.assertEqual(code, 0, msg=err)
        self.assertIn("Daily Brief | 2026-03-08 (Sun) 08:30", out)
        self.assertIn("Publish v0.2 backup script", out)
        self.assertIn("Update local setup notes", out)
        self.assertIn("Sync sensor data from living room node", out)
        self.assertIn("Choose backup retention window", out)
        self.assertIn("## Weekly Ledger (2026-03-02 ~ 2026-03-08)", out)
        # Ensure dry-run did not touch the sample workspace
        self.assertFalse((SAMPLE_WORKSPACE / ".daily_brief_state.json").exists())
        self.assertFalse((SAMPLE_WORKSPACE / "briefs").exists())

        code_zh, out_zh, err_zh = self._run_cli(
            [
                "--workspace",
                str(SAMPLE_WORKSPACE),
                "--as-of",
                "2026-03-08",
                "--lang",
                "zh",
                "--format",
                "text",
                "--dry-run",
            ]
        )
        self.assertEqual(code_zh, 0, msg=err_zh)
        self.assertIn("每日早报 | 2026-03-08 (周日) 08:30", out_zh)
        self.assertIn("[周账 2026-03-02 ~ 2026-03-08]", out_zh)

    def test_sample_workspace_saturday_omits_weekly_unless_forced(self) -> None:
        code, out, err = self._run_cli(
            [
                "--workspace",
                str(SAMPLE_WORKSPACE),
                "--as-of",
                "2026-03-07T20:00:00+08:00",
                "--dry-run",
            ]
        )
        self.assertEqual(code, 0, msg=err)
        self.assertNotIn("Weekly Ledger", out)

        code2, out2, err2 = self._run_cli(
            [
                "--workspace",
                str(SAMPLE_WORKSPACE),
                "--as-of",
                "2026-03-07T20:00:00+08:00",
                "--include-weekly",
                "--dry-run",
            ]
        )
        self.assertEqual(code2, 0, msg=err2)
        self.assertIn("Weekly Ledger", out2)

    def test_idempotency_archive_and_force_regenerate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "workspace"
            shutil.copytree(SAMPLE_WORKSPACE, ws)

            # First scheduled run writes archive and state
            code1, out1, err1 = self._run_cli(
                ["--workspace", str(ws), "--as-of", "2026-03-08"]
            )
            self.assertEqual(code1, 0, msg=err1)
            self.assertIn("Weekly Ledger", out1)
            archive_file = ws / "briefs" / "2026-03-08.md"
            state_file = ws / ".daily_brief_state.json"
            self.assertTrue(archive_file.is_file())
            self.assertTrue(state_file.is_file())

            # Second run for the same date skips cleanly
            code2, out2, err2 = self._run_cli(
                ["--workspace", str(ws), "--as-of", "2026-03-08"]
            )
            self.assertEqual(code2, 0)
            self.assertEqual(out2, "")
            self.assertIn("already generated", err2)

            # Running with --force regenerates and writes explicit --output JSON
            custom_out = Path(tmp) / "out.json"
            code3, out3, err3 = self._run_cli(
                [
                    "--workspace",
                    str(ws),
                    "--as-of",
                    "2026-03-08",
                    "--format",
                    "json",
                    "--force",
                    "--quiet",
                    "--output",
                    str(custom_out),
                ]
            )
            self.assertEqual(code3, 0, msg=err3)
            self.assertEqual(out3, "")
            payload = json.loads(custom_out.read_text(encoding="utf-8"))
            self.assertEqual(payload["outputs_total"], 2)
            self.assertIsNotNone(payload["weekly_ledger"])

    def test_invalid_arguments_return_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = self._run_cli(
                ["--workspace", tmp, "--config", "missing.json"]
            )
            self.assertEqual(code, 1)
            self.assertIn("Config file not found", err)

            code2, _, err2 = self._run_cli(
                ["--workspace", tmp, "--window-hours", "0", "--dry-run"]
            )
            self.assertEqual(code2, 1)
            self.assertIn("--window-hours must be positive", err2)


if __name__ == "__main__":
    unittest.main()
