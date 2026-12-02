"""Unit tests for config loading and workspace data collection."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from tools.daily_brief.collector import (
    collect_workspace,
    load_ledger_json,
    load_markdown_logs,
    load_tasks_json,
    parse_timezone,
)
from tools.daily_brief.config import load_config


class TestConfigAndCollector(unittest.TestCase):
    def test_load_config_defaults_without_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(tmp)
            self.assertEqual(cfg.lang, "en")
            self.assertEqual(cfg.title, "Daily Brief")
            self.assertEqual(cfg.window_hours, 24)
            self.assertEqual(cfg.weekly_day, 6)

    def test_load_config_chinese_default_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "brief.config.json").write_text(
                json.dumps({"lang": "zh", "currency": "CNY", "weekly_budget": 500}),
                encoding="utf-8",
            )
            cfg = load_config(tmp)
            self.assertEqual(cfg.lang, "zh")
            self.assertEqual(cfg.title, "每日早报")
            self.assertEqual(cfg.currency, "CNY")
            self.assertEqual(cfg.weekly_budget, 500.0)

    def test_load_config_rejects_invalid_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "brief.config.json").write_text(
                json.dumps({"lang": "fr"}),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_config(tmp)

    def test_parse_timezone(self) -> None:
        self.assertEqual(parse_timezone("+08:00").utcoffset(None).total_seconds(), 8 * 3600)
        self.assertEqual(parse_timezone("-05:00").utcoffset(None).total_seconds(), -5 * 3600)
        self.assertEqual(parse_timezone("UTC").utcoffset(None).total_seconds(), 0)
        with self.assertRaises(ValueError):
            parse_timezone("PST")

    def test_load_tasks_json_and_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tasks_path = Path(tmp, "tasks.json")
            tasks_path.write_text(
                json.dumps(
                    {
                        "tasks": [
                            {
                                "id": "T-1",
                                "title": "Ship CLI",
                                "status": "completed",
                                "project": "Core",
                                "owner": "Alex",
                                "completed_at": "2026-03-07T15:00:00+08:00",
                            },
                            {"id": "T-2", "title": "", "status": "done"},
                            "not-an-object",
                        ]
                    }
                ),
                encoding="utf-8",
            )
            tz = parse_timezone("+08:00")
            items, warnings = load_tasks_json(tasks_path, tz)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].status, "done")
            self.assertEqual(items[0].owner, "Alex")
            self.assertEqual(len(warnings), 2)

    def test_load_markdown_logs_checkboxes_and_headings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logs_dir = Path(tmp, "logs")
            logs_dir.mkdir()
            (logs_dir / "2026-03-07.md").write_text(
                "\n".join(
                    [
                        "# 2026-03-07",
                        "## 产出",
                        "- [x] [Infra] Finish mirror script @Alex #ops",
                        "- [Docs] Clean changelog @Sam",
                        "## 卡点",
                        "- [!] [Infra] Waiting for test device @Lin | Arrives Tuesday",
                        "## 待拍板",
                        "- [?] [HomeOps] Switch backup interval @Alex | Daily or weekly",
                    ]
                ),
                encoding="utf-8",
            )
            (logs_dir / "notes.md").write_text("- [x] Ignored non-dated file\n", encoding="utf-8")

            tz = parse_timezone("+08:00")
            items, warnings = load_markdown_logs(logs_dir, tz)
            self.assertEqual(warnings, [])
            self.assertEqual(len(items), 4)

            self.assertEqual(items[0].status, "done")
            self.assertEqual(items[0].project, "Infra")
            self.assertEqual(items[0].owner, "Alex")
            self.assertEqual(items[0].tags, ("ops",))

            self.assertEqual(items[1].status, "done")
            self.assertEqual(items[1].project, "Docs")
            self.assertEqual(items[1].title, "Clean changelog")

            self.assertEqual(items[2].status, "blocked")
            self.assertEqual(items[2].blocker_reason, "Arrives Tuesday")

            self.assertEqual(items[3].status, "needs_decision")
            self.assertEqual(items[3].decision_prompt, "Daily or weekly")

    def test_load_ledger_json_and_tags_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "brief.config.json").write_text(
                json.dumps({"tags_filter": ["ops"]}),
                encoding="utf-8",
            )
            Path(tmp, "tasks.json").write_text(
                json.dumps(
                    [
                        {"title": "Ops task", "status": "done", "tags": ["ops"]},
                        {"title": "Other task", "status": "done", "tags": ["misc"]},
                    ]
                ),
                encoding="utf-8",
            )
            Path(tmp, "ledger.json").write_text(
                json.dumps(
                    [
                        {"date": "2026-03-07", "category": "Cloud", "amount": 12.5, "hours": 1.5},
                        {"category": "MissingDate", "amount": 5.0},
                    ]
                ),
                encoding="utf-8",
            )
            cfg = load_config(tmp)
            snapshot = collect_workspace(cfg)
            self.assertEqual(len(snapshot.items), 1)
            self.assertEqual(snapshot.items[0].title, "Ops task")
            self.assertEqual(len(snapshot.ledger), 1)
            self.assertEqual(snapshot.ledger[0].amount, 12.5)
            self.assertEqual(len(snapshot.warnings), 1)


if __name__ == "__main__":
    unittest.main()
