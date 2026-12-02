"""Unit tests for guard.py."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

OUTBOX_DIR = Path(__file__).resolve().parent.parent
if str(OUTBOX_DIR) not in sys.path:
    sys.path.insert(0, str(OUTBOX_DIR))

from guard import load_patterns, main as guard_main, scan_directory


class GuardTests(unittest.TestCase):
    def _new_dir(self, tag: str) -> Path:
        return Path(tempfile.mkdtemp(prefix=f"outbox-guard-test-{tag}-"))

    def test_detects_direct_chat_endpoint_with_file_and_line(self) -> None:
        root = self._new_dir("detect")
        (root / "clean.py").write_text(
            'from outbox import Outbox\nOutbox().send("single", "All good")\n',
            encoding="utf-8",
        )
        sub = root / "workers"
        sub.mkdir()
        (sub / "alert.py").write_text(
            "# line 1\n"
            "import urllib.request\n"
            'ENDPOINT = "https://api.telegram.org/botDEMO/sendMessage"\n'
            'BACKUP = "https://hooks.slack.com/services/T0/B0/X"\n',
            encoding="utf-8",
        )

        findings = scan_directory(root)
        self.assertEqual(len(findings), 2)
        self.assertEqual(findings[0].file, "workers/alert.py")
        self.assertEqual(findings[0].line, 3)
        self.assertEqual(findings[0].pattern, "api.telegram.org")
        self.assertEqual(findings[1].file, "workers/alert.py")
        self.assertEqual(findings[1].line, 4)
        self.assertEqual(findings[1].pattern, "hooks.slack.com")

    def test_ignore_comment_and_excludes_and_binary_files(self) -> None:
        root = self._new_dir("ignore")
        (root / "allowed_adapter.py").write_text(
            'URL = "https://hooks.slack.com/services/T0/B0/OK"  # outbox-guard: ignore\n',
            encoding="utf-8",
        )
        ignored_dir = root / "adapters"
        ignored_dir.mkdir()
        (ignored_dir / "chat.py").write_text(
            'URL = "https://discord.com/api/webhooks/000/abc"\n',
            encoding="utf-8",
        )
        (root / "blob.py").write_bytes(b"\x00\x01https://api.telegram.org/bot\x00")

        findings = scan_directory(root, excludes=("adapters",))
        self.assertEqual(findings, [])

    def test_custom_patterns_files_text_and_json(self) -> None:
        root = self._new_dir("custom")
        txt_file = root / "patterns.txt"
        txt_file.write_text(
            "# internal chat gateway\n"
            "chat.example.invalid/send\n"
            "\n"
            "notify.example.invalid/push\n",
            encoding="utf-8",
        )
        json_file = root / "patterns.json"
        json_file.write_text(
            json.dumps({"patterns": ["messenger.example.invalid/api"]}),
            encoding="utf-8",
        )

        pats_txt = load_patterns(patterns_file=txt_file, include_defaults=False)
        self.assertEqual(pats_txt, ["chat.example.invalid/send", "notify.example.invalid/push"])

        pats_json = load_patterns(
            patterns_file=json_file,
            extra_patterns=["extra.example.invalid/hook"],
            include_defaults=False,
        )
        self.assertEqual(
            pats_json,
            ["messenger.example.invalid/api", "extra.example.invalid/hook"],
        )

        src = root / "src"
        src.mkdir()
        (src / "worker.py").write_text(
            'URL = "https://chat.example.invalid/send"\n',
            encoding="utf-8",
        )
        findings = scan_directory(src, patterns=pats_txt)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].file, "worker.py")
        self.assertEqual(findings[0].line, 1)

    def test_cli_exit_codes_and_json_output(self) -> None:
        root = self._new_dir("cli")
        clean = root / "clean_dir"
        clean.mkdir()
        (clean / "ok.py").write_text('print("hello")\n', encoding="utf-8")

        buf_ok = io.StringIO()
        with redirect_stdout(buf_ok):
            rc_ok = guard_main([str(clean)])
        self.assertEqual(rc_ok, 0)
        self.assertIn("OK:", buf_ok.getvalue())

        dirty = root / "dirty_dir"
        dirty.mkdir()
        (dirty / "bad.py").write_text(
            'POST = "https://open.feishu.cn/open-apis/im/v1/messages"\n',
            encoding="utf-8",
        )

        buf_hit = io.StringIO()
        with redirect_stdout(buf_hit):
            rc_hit = guard_main(["--json", str(dirty)])
        self.assertEqual(rc_hit, 1)
        parsed = json.loads(buf_hit.getvalue())
        self.assertEqual(len(parsed["findings"]), 1)
        self.assertEqual(parsed["findings"][0]["file"], "bad.py")
        self.assertEqual(parsed["findings"][0]["line"], 1)

        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            rc_missing = guard_main([str(root / "does_not_exist")])
        self.assertEqual(rc_missing, 2)
        self.assertIn("Scan error:", err_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
