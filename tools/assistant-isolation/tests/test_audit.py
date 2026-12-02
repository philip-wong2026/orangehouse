"""Unit tests for OS-level and config-level isolation auditing."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest

from tools.assistant_isolation.audit import audit_claude_settings, audit_isolation
from tools.assistant_isolation.config import config_from_dict, default_config_dict, load_config

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestAudit(unittest.TestCase):
    def test_example_config_and_settings_pass_cleanly(self) -> None:
        cfg = load_config(
            REPO_ROOT / "examples" / "private-assistant" / "isolation-policy.example.json"
        )
        report = audit_isolation(cfg)
        self.assertTrue(report.passed)
        self.assertEqual(len(report.errors), 0)
        self.assertEqual(len(report.warnings), 0)

        settings_report = audit_claude_settings(
            REPO_ROOT / "examples" / "work-assistant" / "claude-settings.example.json"
        )
        self.assertTrue(settings_report.passed)
        self.assertEqual(len(settings_report.errors), 0)

    def test_detects_nested_private_workspace(self) -> None:
        raw = default_config_dict("~/your-space")
        raw["private"]["workspace_dir"] = "~/your-space/work/private"
        cfg = config_from_dict(raw)
        report = audit_isolation(cfg)
        self.assertFalse(report.passed)
        codes = {f.code for f in report.errors}
        self.assertIn("WORKSPACE_OVERLAP", codes)

    def test_detects_shared_config_and_session_dirs(self) -> None:
        raw = default_config_dict("~/your-space")
        raw["private"]["config_dir"] = raw["work"]["config_dir"]
        raw["private"]["session_dir"] = raw["work"]["session_dir"]
        cfg = config_from_dict(raw)
        report = audit_isolation(cfg)
        codes = {f.code for f in report.errors}
        self.assertIn("CONFIG_DIR_OVERLAP", codes)
        self.assertIn("SESSION_DIR_OVERLAP", codes)

    def test_detects_missing_work_deny_rules(self) -> None:
        raw = default_config_dict("~/your-space")
        raw["work"]["denied_paths"] = []
        cfg = config_from_dict(raw)
        report = audit_isolation(cfg)
        codes = {f.code for f in report.errors}
        self.assertIn("WORK_MISSING_PRIVATE_DENY", codes)
        self.assertIn("WORK_MISSING_PRIVATE_CONFIG_DENY", codes)

    def test_detects_shared_chat_channel_and_handoff_overlap(self) -> None:
        raw = default_config_dict("~/your-space")
        raw["private"]["channel_plugin"] = raw["work"]["channel_plugin"]
        raw["handoff_dir"] = "~/your-space/private/handoff"
        cfg = config_from_dict(raw)
        report = audit_isolation(cfg)
        codes = {f.code for f in report.errors}
        self.assertIn("SHARED_CHAT_CHANNEL", codes)
        self.assertIn("HANDOFF_INSIDE_PRIVATE", codes)

    def test_detects_multi_sentence_or_newline_policy(self) -> None:
        raw = default_config_dict("~/your-space")
        raw["conclusion_policy"]["max_sentences"] = 3
        raw["conclusion_policy"]["allow_newlines"] = True
        cfg = config_from_dict(raw)
        report = audit_isolation(cfg)
        codes = {f.code for f in report.errors}
        self.assertIn("MULTI_SENTENCE_POLICY", codes)
        self.assertIn("NEWLINES_ALLOWED", codes)

    @unittest.skipUnless(os.name == "posix", "POSIX file mode checks require POSIX OS")
    def test_check_fs_detects_loose_permissions_and_passes_0700(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "space"
            for sub in ("work", "config/claude-work", "sessions/work", "handoff"):
                (root / sub).mkdir(parents=True, exist_ok=True)
            for sub in ("private", "config/claude-private", "sessions/private"):
                target = root / sub
                target.mkdir(parents=True, exist_ok=True)
                os.chmod(target, 0o755)

            cfg = config_from_dict(default_config_dict(str(root)))
            loose_report = audit_isolation(cfg, check_fs=True)
            self.assertFalse(loose_report.passed)
            self.assertIn("LOOSE_PRIVATE_PERMISSIONS", {f.code for f in loose_report.errors})

            for sub in ("private", "config/claude-private", "sessions/private"):
                os.chmod(root / sub, 0o700)
            tight_report = audit_isolation(cfg, check_fs=True)
            self.assertTrue(tight_report.passed)
            self.assertEqual(len(tight_report.errors), 0)

    def test_claude_settings_missing_deny_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_settings = Path(tmp) / "settings.json"
            bad_settings.write_text(json.dumps({"permissions": {"deny": []}}), encoding="utf-8")
            report = audit_claude_settings(bad_settings)
            self.assertFalse(report.passed)
            self.assertIn("CLAUDE_NO_DENY_RULES", {f.code for f in report.errors})


if __name__ == "__main__":
    unittest.main()
