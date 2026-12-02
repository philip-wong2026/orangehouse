"""End-to-end tests for the status_board CLI."""

from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools.status_board.cli import main


def _run_cli(args: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main(args)
    return code, buf.getvalue()


class TestCLI(unittest.TestCase):
    def test_end_to_end_file_preview_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = str(Path(tmpdir) / "board_state.json")
            preview_file = Path(tmpdir) / "live_card.md"

            code, out = _run_cli(["--state", state_file, "init", "--board-id", "team-a", "--lang", "zh"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["board_id"], "team-a")

            code, _ = _run_cli(
                [
                    "--state",
                    state_file,
                    "task-set",
                    "--id",
                    "t-1",
                    "--title",
                    "整理本周发布清单",
                    "--owner",
                    "小陈",
                    "--status",
                    "running",
                    "--progress",
                    "40%",
                ]
            )
            self.assertEqual(code, 0)

            code, _ = _run_cli(
                [
                    "--state",
                    state_file,
                    "quota-set",
                    "--id",
                    "q-1",
                    "--label",
                    "模型额度 A",
                    "--used",
                    "45",
                    "--limit",
                    "100",
                    "--unit",
                    "次",
                ]
            )
            self.assertEqual(code, 0)

            code, _ = _run_cli(
                [
                    "--state",
                    state_file,
                    "decision-add",
                    "--id",
                    "d-1",
                    "--title",
                    "今晚是否切到新配置",
                    "--options",
                    "切换",
                    "延后",
                    "--urgency",
                    "urgent",
                ]
            )
            self.assertEqual(code, 0)

            # Render in multiple formats.
            for fmt in ("markdown", "plain", "webhook", "slack", "feishu", "telegram"):
                code, rendered = _run_cli(["--state", state_file, "render", "--format", fmt])
                self.assertEqual(code, 0)
                self.assertTrue(len(rendered.strip()) > 0)

            # First sync creates preview file.
            code, out = _run_cli(
                [
                    "--state",
                    state_file,
                    "sync",
                    "--adapter",
                    "file",
                    "--preview-file",
                    str(preview_file),
                ]
            )
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["action"], "posted")
            self.assertTrue(preview_file.exists())
            self.assertIn("整理本周发布清单", preview_file.read_text(encoding="utf-8"))

            # Finish task and resolve decision -> sync sweeps and removes preview file.
            self.assertEqual(_run_cli(["--state", state_file, "task-done", "--id", "t-1"])[0], 0)
            self.assertEqual(
                _run_cli(
                    [
                        "--state",
                        state_file,
                        "decision-resolve",
                        "--id",
                        "d-1",
                        "--resolution",
                        "切换",
                    ]
                )[0],
                0,
            )

            code, out = _run_cli(
                [
                    "--state",
                    state_file,
                    "sync",
                    "--adapter",
                    "file",
                    "--preview-file",
                    str(preview_file),
                ]
            )
            self.assertEqual(code, 0)
            payload = json.loads(out)
            self.assertEqual(payload["action"], "deleted")
            self.assertEqual(payload["swept_count"], 2)
            self.assertFalse(preview_file.exists())

            # Status shows empty active board and 2 archived items.
            code, status_out = _run_cli(["--state", state_file, "status"])
            self.assertEqual(code, 0)
            status_data = json.loads(status_out)
            self.assertEqual(status_data["tasks"], 0)
            self.assertEqual(status_data["decisions"], 0)
            self.assertEqual(status_data["archived_count"], 2)
            self.assertIsNone(status_data["message_id"])


if __name__ == "__main__":
    unittest.main()
