from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOL_DIR = Path(__file__).resolve().parent.parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

import kickoff  # noqa: E402


def create_temp_space(prefix: str = "kickoff_test_") -> Path:
    """Create a fresh valid workspace copy in a new temp directory without deleting anything."""
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    shutil.copytree(TOOL_DIR / "examples", tmp / "space")
    return tmp / "space"


class KickoffUnitTests(unittest.TestCase):
    def test_example_space_produces_all_seven_sections(self) -> None:
        report = kickoff.build_kickoff_report(
            project="demo",
            space_root=TOOL_DIR / "examples",
            prompt_version="3",
        )
        self.assertEqual(report.passcode, "ORANGE-LANTERN-42")
        self.assertEqual(report.rules_prompt_version, "3")
        self.assertEqual(report.warnings, [])
        self.assertIn("Read the live workspace files", report.iron_rules)
        self.assertIn("rules/writing.md", report.rule_directory)
        self.assertIn("catalog.csv", report.project_rules)
        self.assertIn("Shelf A and Shelf B", report.project_status)

        task_ids = [t["id"] for t in report.open_tasks]
        self.assertEqual(task_ids, ["DEMO-1", "DEMO-2", "GLOBAL-1"])

        next_paths = [item.path for item in report.next_files]
        self.assertEqual(
            next_paths,
            ["projects/demo/notes.md", "rules/ops.md", "rules/writing.md"],
        )
        self.assertTrue(all(item.exists for item in report.next_files))

        text = kickoff.format_report_text(report)
        for header in (
            "[1/7] Verification Code",
            "[2/7] Iron Rules",
            "[3/7] Rule Directory",
            "[4/7] Project Rules",
            "[5/7] Project Status",
            "[6/7] Open Tasks",
            "[7/7] Next Files to Read",
        ):
            self.assertIn(header, text)
        self.assertNotIn("[WARNING]", text)

    def test_prompt_version_mismatch_warns_without_failing(self) -> None:
        report = kickoff.build_kickoff_report(
            project="demo",
            space_root=TOOL_DIR / "examples",
            prompt_version="1",
        )
        self.assertEqual(len(report.warnings), 1)
        self.assertIn("mismatch", report.warnings[0].lower())
        text = kickoff.format_report_text(report)
        self.assertIn("[WARNING]", text)

    def test_prompt_version_with_v_prefix_matches(self) -> None:
        report = kickoff.build_kickoff_report(
            project="demo",
            space_root=TOOL_DIR / "examples",
            prompt_version="v3",
        )
        self.assertEqual(report.warnings, [])

    def test_prompt_version_warns_when_rules_omit_version(self) -> None:
        space = create_temp_space("kickoff_no_ver_")
        (space / "rules" / "iron-rules.md").write_text(
            "# Iron Rules\nCheck-Code: TEST-CODE-9\n\n1. Read files first.\n",
            encoding="utf-8",
        )
        report = kickoff.build_kickoff_report(
            project="demo",
            space_root=space,
            prompt_version="2",
        )
        self.assertEqual(len(report.warnings), 1)
        self.assertIn("does not declare", report.warnings[0])

    def test_missing_required_files_raise_kickoff_error(self) -> None:
        required_targets = [
            "rules/iron-rules.md",
            "rules/index.md",
            "projects/demo/rules.md",
            "projects/demo/README.md",
            "tasks.json",
        ]
        for missing_rel in required_targets:
            with self.subTest(missing=missing_rel):
                tmp = Path(tempfile.mkdtemp(prefix="kickoff_missing_"))
                for rel in required_targets:
                    if rel == missing_rel:
                        continue
                    src = TOOL_DIR / "examples" / rel
                    dst = tmp / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                with self.assertRaises(kickoff.KickoffError) as ctx:
                    kickoff.build_kickoff_report("demo", tmp)
                self.assertTrue(
                    any(missing_rel in msg for msg in ctx.exception.errors),
                    f"Expected {missing_rel} in {ctx.exception.errors}",
                )

    def test_empty_required_file_fails(self) -> None:
        space = create_temp_space("kickoff_empty_")
        (space / "projects" / "demo" / "rules.md").write_text("   \n\t\n", encoding="utf-8")
        with self.assertRaises(kickoff.KickoffError) as ctx:
            kickoff.build_kickoff_report("demo", space)
        self.assertTrue(any("empty" in msg.lower() for msg in ctx.exception.errors))

    def test_missing_passcode_fails(self) -> None:
        space = create_temp_space("kickoff_no_code_")
        (space / "rules" / "iron-rules.md").write_text(
            "# Iron Rules\nPrompt-Version: 3\n\n1. Always read files first.\n",
            encoding="utf-8",
        )
        with self.assertRaises(kickoff.KickoffError) as ctx:
            kickoff.build_kickoff_report("demo", space)
        self.assertTrue(any("verification code" in msg.lower() for msg in ctx.exception.errors))

    def test_missing_status_section_fails(self) -> None:
        space = create_temp_space("kickoff_no_status_")
        (space / "projects" / "demo" / "README.md").write_text(
            "# Demo\n\n## Background\n\nOnly background here.\n",
            encoding="utf-8",
        )
        with self.assertRaises(kickoff.KickoffError) as ctx:
            kickoff.build_kickoff_report("demo", space)
        self.assertTrue(any("current status" in msg.lower() for msg in ctx.exception.errors))

    def test_invalid_tasks_json_fails(self) -> None:
        space = create_temp_space("kickoff_bad_json_")
        (space / "tasks.json").write_text("{not valid json", encoding="utf-8")
        with self.assertRaises(kickoff.KickoffError) as ctx:
            kickoff.build_kickoff_report("demo", space)
        self.assertTrue(any("invalid json" in msg.lower() for msg in ctx.exception.errors))

    def test_all_tasks_done_prints_no_open_tasks(self) -> None:
        space = create_temp_space("kickoff_all_done_")
        (space / "tasks.json").write_text(
            json.dumps([{"id": "T-1", "project": "demo", "title": "Done item", "status": "done"}]),
            encoding="utf-8",
        )
        report = kickoff.build_kickoff_report("demo", space)
        self.assertEqual(report.open_tasks, [])
        self.assertIn("No open tasks.", kickoff.format_report_text(report))

    def test_chinese_headings_and_metadata_supported(self) -> None:
        space = Path(tempfile.mkdtemp(prefix="kickoff_zh_"))
        (space / "rules").mkdir(parents=True, exist_ok=True)
        (space / "projects" / "notes").mkdir(parents=True, exist_ok=True)
        (space / "rules" / "iron-rules.md").write_text(
            "# 铁律\n校验暗号：橘子灯笼-08\n说明版本：5\n\n1. 先读文件再动手。\n",
            encoding="utf-8",
        )
        (space / "rules" / "index.md").write_text("# 规矩目录\n- 通用：`rules/iron-rules.md`\n", encoding="utf-8")
        (space / "projects" / "notes" / "rules.md").write_text("# 本项目规矩\n- 保持纯文本。\n", encoding="utf-8")
        (space / "projects" / "notes" / "plan.md").write_text("# 计划\n", encoding="utf-8")
        (space / "projects" / "notes" / "README.md").write_text(
            "# 笔记整理\n\n## 当前状态\n\n已完成前半部分归档。\n\n## 接下来要读\n\n- `projects/notes/plan.md`：本周清单\n",
            encoding="utf-8",
        )
        (space / "tasks.json").write_text(
            json.dumps(
                [
                    {"id": "N-1", "project": "notes", "title": "整理读书摘录", "status": "待办"},
                    {"id": "N-2", "project": "notes", "title": "归档旧卡片", "status": "已完成"},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        report = kickoff.build_kickoff_report("notes", space, prompt_version="5")
        self.assertEqual(report.passcode, "橘子灯笼-08")
        self.assertEqual(report.warnings, [])
        self.assertIn("已完成前半部分归档", report.project_status)
        self.assertEqual([t["id"] for t in report.open_tasks], ["N-1"])
        self.assertEqual(report.next_files[0].path, "projects/notes/plan.md")
        self.assertTrue(report.next_files[0].exists)

    def test_invalid_project_name_rejected(self) -> None:
        with self.assertRaises(kickoff.KickoffError):
            kickoff.build_kickoff_report("../other", TOOL_DIR / "examples")


class KickoffCLITests(unittest.TestCase):
    def test_cli_json_output_and_exit_code_zero(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                "kickoff.py",
                "demo",
                "--space",
                "examples",
                "--prompt-version",
                "3",
                "--json",
            ],
            cwd=str(TOOL_DIR),
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["passcode"], "ORANGE-LANTERN-42")
        self.assertEqual(payload["warnings"], [])
        self.assertEqual(len(payload["open_tasks"]), 3)
        self.assertEqual(len(payload["next_files"]), 3)

    def test_cli_missing_space_exits_nonzero(self) -> None:
        empty_dir = Path(tempfile.mkdtemp(prefix="kickoff_cli_empty_"))
        proc = subprocess.run(
            [sys.executable, "-B", "kickoff.py", "demo", "--space", str(empty_dir)],
            cwd=str(TOOL_DIR),
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("KICKOFF STOPPED", proc.stderr)
        self.assertIn("iron-rules.md", proc.stderr)

    def test_fresh_copy_runs_demo_and_tests_cleanly(self) -> None:
        if os.environ.get("KICKOFF_SKIP_NESTED_FRESH_COPY") == "1":
            return
        fresh_parent = Path(tempfile.mkdtemp(prefix="kickoff_fresh_copy_"))
        fresh_copy = fresh_parent / "kickoff"
        shutil.copytree(
            TOOL_DIR,
            fresh_copy,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        demo_proc = subprocess.run(
            [sys.executable, "-B", "demo.py"],
            cwd=str(fresh_copy),
            capture_output=True,
            text=True,
        )
        self.assertEqual(demo_proc.returncode, 0, demo_proc.stderr)
        self.assertIn("ORANGE-LANTERN-42", demo_proc.stdout)
        self.assertIn("[WARNING]", demo_proc.stdout)
        self.assertIn("KICKOFF STOPPED", demo_proc.stdout)
        self.assertIn("All 3 demo scenarios behaved as expected.", demo_proc.stdout)

        env = dict(os.environ)
        env["KICKOFF_SKIP_NESTED_FRESH_COPY"] = "1"
        test_proc = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
            cwd=str(fresh_copy),
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(test_proc.returncode, 0, test_proc.stdout + test_proc.stderr)
        self.assertIn("OK", test_proc.stderr)


if __name__ == "__main__":
    unittest.main()
