"""Unit tests for configuration loading and path expansion."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from tools.assistant_isolation.config import (
    config_from_dict,
    default_config_dict,
    expand_path,
    load_config,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestConfig(unittest.TestCase):
    def test_load_example_isolation_policy(self) -> None:
        policy_path = REPO_ROOT / "examples" / "private-assistant" / "isolation-policy.example.json"
        cfg = load_config(policy_path)
        self.assertEqual(cfg.work.name, "alex")
        self.assertEqual(cfg.work.role, "work")
        self.assertEqual(cfg.private.name, "maya")
        self.assertEqual(cfg.private.role, "private")
        self.assertEqual(cfg.conclusion_policy.max_sentences, 1)
        self.assertFalse(cfg.conclusion_policy.allow_newlines)

    def test_default_config_roundtrip(self) -> None:
        raw = default_config_dict("~/your-space")
        cfg = config_from_dict(raw)
        self.assertEqual(cfg.handoff_dir, "~/your-space/handoff")
        self.assertIn("~/your-space/private", cfg.work.denied_paths)

    def test_expand_path_with_home_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            expanded = expand_path("~/your-space/private", home_dir=fake_home)
            self.assertEqual(expanded, (fake_home / "your-space" / "private").resolve(strict=False))

    def test_missing_required_key_raises(self) -> None:
        raw = default_config_dict()
        del raw["private"]
        with self.assertRaises(ValueError):
            config_from_dict(raw)

    def test_wrong_role_raises(self) -> None:
        raw = default_config_dict()
        raw["private"]["role"] = "work"
        with self.assertRaises(ValueError):
            config_from_dict(raw)

    def test_invalid_conclusion_limits_raise(self) -> None:
        raw = default_config_dict()
        raw["conclusion_policy"]["max_chars"] = 5
        with self.assertRaises(ValueError):
            config_from_dict(raw)

    def test_example_json_files_are_valid_json(self) -> None:
        json_files = [
            REPO_ROOT / "examples" / "work-assistant" / "channel-config.example.json",
            REPO_ROOT / "examples" / "work-assistant" / "claude-settings.example.json",
            REPO_ROOT / "examples" / "private-assistant" / "isolation-policy.example.json",
        ]
        for path in json_files:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertIsInstance(data, dict)


if __name__ == "__main__":
    unittest.main()
