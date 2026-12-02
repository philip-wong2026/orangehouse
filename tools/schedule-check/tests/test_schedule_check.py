"""Unit tests for schedule_check.py and demo.py.

Uses static fictional fixtures under examples/ and tests/fixtures/.
Never touches real system launchd directories, never calls launchctl,
and never recursively deletes any directories.
"""

from __future__ import annotations

from datetime import datetime, timezone
import io
import json
from pathlib import Path
import plistlib
import sys
import unittest
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parent.parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

import demo
import schedule_check as sc


class PlistParserTests(unittest.TestCase):
    def test_valid_interval_plist(self) -> None:
        raw = plistlib.dumps(
            {
                "Label": "com.example.hourly",
                "ProgramArguments": ["python3", "scripts/run.py"],
                "StartInterval": 3600,
            }
        )
        job = sc.parse_plist_bytes(raw, "launchd/hourly.plist", "hourly")
        self.assertEqual(job.job_id, "com.example.hourly")
        self.assertEqual(job.parse_errors, [])
        self.assertIsNotNone(job.schedule)
        assert job.schedule is not None
        self.assertEqual(job.schedule.kind, "interval")
        self.assertEqual(job.schedule.interval_seconds, 3600)

    def test_valid_multi_calendar_plist(self) -> None:
        raw = plistlib.dumps(
            {
                "Label": "com.example.twice-daily",
                "Program": "scripts/run.sh",
                "StartCalendarInterval": [
                    {"Hour": 8, "Minute": 30},
                    {"Hour": 20, "Minute": 30},
                ],
            }
        )
        job = sc.parse_plist_bytes(raw, "launchd/twice.plist", "twice")
        self.assertEqual(job.parse_errors, [])
        assert job.schedule is not None
        self.assertEqual(job.schedule.kind, "calendar")
        self.assertEqual(len(job.schedule.calendar_entries), 2)
        self.assertIn("08:30", job.schedule.description)
        self.assertIn("20:30", job.schedule.description)

    def test_invalid_xml_reports_parse_error(self) -> None:
        job = sc.parse_plist_bytes(b"<plist><dict><key>Label</key>", "broken.plist", "broken")
        self.assertEqual(job.job_id, "broken")
        self.assertTrue(job.parse_errors)
        self.assertIn("Cannot parse plist", job.parse_errors[0])

    def test_missing_fields_and_bad_schedule_values(self) -> None:
        raw = plistlib.dumps(
            {
                "StartCalendarInterval": {"Hour": 25, "Minute": 0},
            }
        )
        job = sc.parse_plist_bytes(raw, "bad.plist", "bad")
        joined = " | ".join(job.parse_errors)
        self.assertIn("Label", joined)
        self.assertIn("Program", joined)
        self.assertIn("out of range", joined)

    def test_event_schedule_run_at_load(self) -> None:
        raw = plistlib.dumps(
            {
                "Label": "com.example.boot",
                "ProgramArguments": ["python3", "scripts/boot.py"],
                "RunAtLoad": True,
            }
        )
        job = sc.parse_plist_bytes(raw, "boot.plist", "boot")
        self.assertEqual(job.parse_errors, [])
        assert job.schedule is not None
        self.assertEqual(job.schedule.kind, "event")


class CrontabParserTests(unittest.TestCase):
    def test_standard_macros_and_named_jobs(self) -> None:
        text = """
        # Comment ignored
        PATH=/usr/bin:/bin

        # job: cron:backup
        15 2 * * 1-5 python3 scripts/backup.py

        @daily python3 scripts/daily.py
        @reboot python3 scripts/boot.py
        """
        jobs = sc.parse_crontab_text(text, "crontab.txt")
        self.assertEqual(len(jobs), 3)
        self.assertEqual(jobs[0].job_id, "cron:backup")
        self.assertEqual(jobs[0].parse_errors, [])
        assert jobs[0].schedule is not None
        self.assertEqual(jobs[0].schedule.kind, "cron")

        self.assertEqual(jobs[1].job_id, "cron:daily")
        self.assertEqual(jobs[1].parse_errors, [])
        assert jobs[1].schedule is not None
        self.assertEqual(jobs[1].schedule.description, "@daily")

        self.assertEqual(jobs[2].job_id, "cron:boot")
        assert jobs[2].schedule is not None
        self.assertEqual(jobs[2].schedule.kind, "event")

    def test_malformed_crontab_lines_capture_errors(self) -> None:
        text = """
        99 25 * * * python3 scripts/a.py
        @unknown python3 scripts/b.py
        * * *
        0 9 * * * python3 "unclosed.py
        """
        jobs = sc.parse_crontab_text(text, "bad_cron.txt")
        self.assertEqual(len(jobs), 4)
        for job in jobs:
            self.assertTrue(job.parse_errors, f"expected parse error for {job.source_file}")

    def test_weekday_seven_and_names(self) -> None:
        expr = sc.parse_cron_expression("0 9 * jan,dec sun,7")
        self.assertEqual(expr.months, {1, 12})
        self.assertEqual(expr.weekdays, {0})


class TargetExistenceTests(unittest.TestCase):
    def test_existing_and_missing_targets(self) -> None:
        examples = TOOL_DIR / "examples"
        ok, detail = sc.check_target_exists(["python3", "-B", "scripts/daily_backup.py"], examples)
        self.assertTrue(ok)
        self.assertEqual(detail, "scripts/daily_backup.py")

        ok_missing, detail_missing = sc.check_target_exists(
            ["python3", "scripts/missing_sync.py"], examples
        )
        self.assertFalse(ok_missing)
        self.assertIn("not found", detail_missing)

    def test_directory_is_rejected_as_target(self) -> None:
        examples = TOOL_DIR / "examples"
        ok, detail = sc.check_target_exists(["scripts"], examples)
        self.assertFalse(ok)

        ok_dir, detail_dir = sc.check_target_exists(["./scripts"], examples)
        self.assertFalse(ok_dir)
        self.assertIn("directory", detail_dir)

    def test_shell_redirection_ignored(self) -> None:
        healthy_dir = TOOL_DIR / "tests" / "fixtures" / "healthy"
        ok, detail = sc.check_target_exists(
            ["python3", "scripts/sync.py", ">", "logs/sync.log", "2>&1"], healthy_dir
        )
        self.assertTrue(ok)
        self.assertEqual(detail, "scripts/sync.py")

    def test_unknown_command_not_on_path(self) -> None:
        ok, detail = sc.check_target_exists(["definitely_not_a_real_binary_xyz987"], TOOL_DIR)
        self.assertFalse(ok)
        self.assertIn("not found", detail)


class LogAndStatusTests(unittest.TestCase):
    def test_log_with_no_outcome_stays_unknown(self) -> None:
        rec = sc.parse_log_text("2026-12-01T08:00:00Z started task\nsome info line\n", "a.log")
        assert rec is not None
        self.assertEqual(rec.status, "unknown")
        self.assertIsNotNone(rec.last_run)

    def test_log_with_traceback_marks_failed(self) -> None:
        log_text = (
            "2026-12-01T08:00:00Z starting\n"
            "Traceback (most recent call last):\n"
            "RuntimeError: boom\n"
        )
        rec = sc.parse_log_text(log_text, "err.log")
        assert rec is not None
        self.assertEqual(rec.status, "failed")

    def test_log_with_exit_code_zero_marks_ok(self) -> None:
        rec = sc.parse_log_text("2026-12-01T08:02:11Z [OK] exit_code=0 done\n", "ok.log")
        assert rec is not None
        self.assertEqual(rec.status, "ok")
        self.assertEqual(rec.exit_code, 0)

    def test_bad_status_file_reports_global_error(self) -> None:
        bad = TOOL_DIR / "tests" / "fixtures" / "bad_status.json"
        records, errors = sc.load_status_files([bad], base_dir=TOOL_DIR)
        self.assertEqual(records, {})
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].code, "config_error")


class OverdueTests(unittest.TestCase):
    def test_interval_schedule_grace_and_overdue(self) -> None:
        spec = sc.ScheduleSpec(kind="interval", description="every 1h", interval_seconds=3600)
        now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

        # Ran 1h 20m ago with 30m grace -> not overdue
        _, overdue_ok, _ = sc.check_overdue(
            spec, datetime(2026, 12, 1, 10, 40, tzinfo=timezone.utc), now, grace_minutes=30
        )
        self.assertFalse(overdue_ok)

        # Ran 2h ago with 30m grace -> overdue
        _, overdue_late, detail = sc.check_overdue(
            spec, datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc), now, grace_minutes=30
        )
        self.assertTrue(overdue_late)
        self.assertIn("2h", detail)

    def test_calendar_weekly_overdue(self) -> None:
        spec = sc.ScheduleSpec(
            kind="calendar",
            description="Mon 09:00",
            calendar_entries=[{"Weekday": 1, "Hour": 9, "Minute": 0}],
        )
        # Tuesday Dec 1 2026 12:00 UTC -> previous Monday was Nov 30 09:00 UTC
        now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

        expected, overdue_ok, _ = sc.check_overdue(
            spec, datetime(2026, 11, 30, 9, 1, tzinfo=timezone.utc), now, grace_minutes=30
        )
        self.assertEqual(expected, datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc))
        self.assertFalse(overdue_ok)

        expected2, overdue_late, _ = sc.check_overdue(
            spec, datetime(2026, 11, 16, 9, 1, tzinfo=timezone.utc), now, grace_minutes=30
        )
        self.assertEqual(expected2, datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc))
        self.assertTrue(overdue_late)

    def test_cron_within_grace_not_overdue(self) -> None:
        expr = sc.parse_cron_expression("0 12 * * *")
        spec = sc.ScheduleSpec(kind="cron", description="cron: 0 12 * * *", cron_expr=expr)
        # 12:15 UTC with 30m grace -> cutoff is 11:45, so previous expected is yesterday 12:00
        now = datetime(2026, 12, 1, 12, 15, tzinfo=timezone.utc)
        last_run = datetime(2026, 11, 30, 12, 1, tzinfo=timezone.utc)
        _, overdue, _ = sc.check_overdue(spec, last_run, now, grace_minutes=30)
        self.assertFalse(overdue)

    def test_event_schedule_never_overdue(self) -> None:
        spec = sc.ScheduleSpec(kind="event", description="@reboot")
        now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        _, overdue, _ = sc.check_overdue(
            spec, datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc), now
        )
        self.assertFalse(overdue)


class EndToEndCLITests(unittest.TestCase):
    def test_examples_audit_detects_all_issue_types_and_exits_nonzero(self) -> None:
        examples = TOOL_DIR / "examples"
        out = io.StringIO()
        err = io.StringIO()
        code = sc.main(
            [
                "--launchd-dir",
                str(examples / "launchd"),
                "--crontab",
                str(examples / "crontab.txt"),
                "--status-file",
                str(examples / "status.json"),
                "--log-dir",
                str(examples / "logs"),
                "--base-dir",
                str(examples),
                "--now",
                "2026-12-01T12:00:00Z",
            ],
            stdout=out,
            stderr=err,
        )
        report = out.getvalue()
        self.assertEqual(code, 1)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("## Problems to Fix (6)", report)
        self.assertIn("## All Registered Jobs (9)", report)
        self.assertLess(
            report.index("## Problems to Fix"), report.index("## All Registered Jobs")
        )
        self.assertIn("com.example.broken-config", report)
        self.assertIn("com.example.missing-sync", report)
        self.assertIn("com.example.weekly-digest", report)
        self.assertIn("cron:export-notes", report)
        self.assertIn("cron:archive-photos", report)
        self.assertIn("unknown", report)
        self.assertNotIn(str(TOOL_DIR), report)

    def test_chinese_report_uses_unknown_label(self) -> None:
        examples = TOOL_DIR / "examples"
        out = io.StringIO()
        code = sc.main(
            [
                "--launchd-dir",
                str(examples / "launchd"),
                "--crontab",
                str(examples / "crontab.txt"),
                "--status-file",
                str(examples / "status.json"),
                "--log-dir",
                str(examples / "logs"),
                "--base-dir",
                str(examples),
                "--now",
                "2026-12-01T12:00:00Z",
                "--lang",
                "zh",
            ],
            stdout=out,
        )
        report = out.getvalue()
        self.assertEqual(code, 1)
        self.assertIn("## 需要处理的问题（6）", report)
        self.assertIn("不知道", report)
        self.assertLess(
            report.index("## 需要处理的问题"), report.index("## 全部已登记定时程序")
        )

    def test_healthy_fixture_exits_zero(self) -> None:
        healthy = TOOL_DIR / "tests" / "fixtures" / "healthy"
        out = io.StringIO()
        err = io.StringIO()
        code = sc.main(
            [
                "--launchd-dir",
                str(healthy / "launchd"),
                "--crontab",
                str(healthy / "crontab.txt"),
                "--status-file",
                str(healthy / "status.json"),
                "--base-dir",
                str(healthy),
                "--now",
                "2026-12-01T12:00:00Z",
            ],
            stdout=out,
            stderr=err,
        )
        report = out.getvalue()
        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("## Problems to Fix (0)", report)
        self.assertIn("ALL CLEAR (exit code 0)", report)

    def test_json_format_output(self) -> None:
        healthy = TOOL_DIR / "tests" / "fixtures" / "healthy"
        out = io.StringIO()
        code = sc.main(
            [
                "--launchd-dir",
                str(healthy / "launchd"),
                "--status-file",
                str(healthy / "status.json"),
                "--base-dir",
                str(healthy),
                "--now",
                "2026-12-01T12:00:00Z",
                "--format",
                "json",
            ],
            stdout=out,
        )
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertFalse(data["has_problems"])
        self.assertEqual(data["issue_count"], 0)
        self.assertEqual(len(data["jobs"]), 1)

    def test_output_option_writes_report(self) -> None:
        healthy = TOOL_DIR / "tests" / "fixtures" / "healthy"
        written: dict = {}

        def fake_write_text(self_path: Path, content: str, encoding: str = "utf-8") -> int:
            written["path"] = str(self_path)
            written["content"] = content
            return len(content)

        with mock.patch.object(Path, "write_text", fake_write_text):
            code = sc.main(
                [
                    "--launchd-dir",
                    str(healthy / "launchd"),
                    "--status-file",
                    str(healthy / "status.json"),
                    "--base-dir",
                    str(healthy),
                    "--now",
                    "2026-12-01T12:00:00Z",
                    "--output",
                    "weekly-report.md",
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(written["path"], "weekly-report.md")
        self.assertIn("# Scheduled Jobs Weekly Review", written["content"])

    def test_invalid_cli_arguments_return_two(self) -> None:
        err = io.StringIO()
        self.assertEqual(sc.main([], stderr=err), 2)
        self.assertEqual(
            sc.main(["--launchd-dir", "does-not-exist-dir"], stderr=err), 2
        )
        self.assertEqual(
            sc.main(
                [
                    "--launchd-dir",
                    str(TOOL_DIR / "examples" / "launchd"),
                    "--now",
                    "not-a-timestamp",
                ],
                stderr=err,
            ),
            2,
        )
        self.assertEqual(
            sc.main(
                [
                    "--launchd-dir",
                    str(TOOL_DIR / "examples" / "launchd"),
                    "--grace-minutes",
                    "-5",
                ],
                stderr=err,
            ),
            2,
        )

    def test_demo_runs_cleanly(self) -> None:
        buf = io.StringIO()
        with mock.patch.object(sys, "stdout", buf):
            rc = demo.run_demo()
        self.assertEqual(rc, 0)
        output = buf.getvalue()
        self.assertIn("# Scheduled Jobs Weekly Review", output)
        self.assertIn("[demo] schedule_check.py exit code: 1", output)


if __name__ == "__main__":
    unittest.main()
