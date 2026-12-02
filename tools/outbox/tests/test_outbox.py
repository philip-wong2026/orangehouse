"""Unit tests for outbox.py and adapters.py."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List

OUTBOX_DIR = Path(__file__).resolve().parent.parent
if str(OUTBOX_DIR) not in sys.path:
    sys.path.insert(0, str(OUTBOX_DIR))

from adapters import ChannelAdapter, ConsoleAdapter, DeliveryError, FileAdapter, OutboxMessage
from outbox import Outbox, OutboxConfig, QuietHours, main as outbox_main


class MemoryAdapter(ChannelAdapter):
    """In-memory adapter for deterministic testing."""

    name = "memory"

    def __init__(self, fail_times: int = 0) -> None:
        self.fail_times = fail_times
        self.sent: List[OutboxMessage] = []
        self.attempts = 0

    def send(self, message: OutboxMessage) -> None:
        self.attempts += 1
        if self.fail_times > 0:
            self.fail_times -= 1
            raise DeliveryError("simulated failure")
        self.sent.append(message)


class KeyedFlakyAdapter(ChannelAdapter):
    """Adapter that fails a configured number of times per message key."""

    name = "keyed_flaky"

    def __init__(self, plan: Dict[str, int]) -> None:
        self._plan = dict(plan)
        self.sent: List[OutboxMessage] = []

    def send(self, message: OutboxMessage) -> None:
        tag = message.key or message.message_id
        left = self._plan.get(tag, 0)
        if left > 0:
            self._plan[tag] = left - 1
            raise DeliveryError(f"failed for {tag}")
        self.sent.append(message)


class OutboxTests(unittest.TestCase):
    def _new_dir(self, tag: str) -> Path:
        return Path(tempfile.mkdtemp(prefix=f"outbox-test-{tag}-"))

    def setUp(self) -> None:
        self.tz = timezone(timedelta(hours=8))
        self.t0 = datetime(2026, 12, 1, 10, 0, 0, tzinfo=self.tz)

    def test_four_tiers_and_ledger(self) -> None:
        state_dir = self._new_dir("tiers")
        adapter = MemoryAdapter()
        box = Outbox(config=OutboxConfig(state_dir=state_dir), adapter=adapter)

        d_now = box.send("now", "Urgent alert", key="k-now", now=self.t0)
        d_single = box.send("single", "Normal notice", key="k-single", now=self.t0)
        d_digest = box.send("digest", "Morning item", key="k-digest", now=self.t0)
        d_log = box.send("log", "Audit only", key="k-log", now=self.t0)

        self.assertEqual(d_now.action, "sent")
        self.assertEqual(d_single.action, "sent")
        self.assertEqual(d_digest.action, "queued_digest")
        self.assertEqual(d_log.action, "logged")

        self.assertEqual([m.text for m in adapter.sent], ["Urgent alert", "Normal notice"])
        self.assertEqual(len(box.pending_digest()), 1)

        ledger = box.read_ledger()
        self.assertEqual(len(ledger), 4)
        self.assertEqual([r["action"] for r in ledger], ["sent", "sent", "queued_digest", "logged"])

    def test_invalid_level_raises(self) -> None:
        box = Outbox(config=OutboxConfig(state_dir=self._new_dir("bad-level")), adapter=MemoryAdapter())
        with self.assertRaises(ValueError):
            box.send("urgent", "Invalid tier", now=self.t0)

    def test_dedup_within_and_after_window(self) -> None:
        state_dir = self._new_dir("dedup")
        adapter = MemoryAdapter()
        box = Outbox(
            config=OutboxConfig(state_dir=state_dir, dedup_window_seconds=600),
            adapter=adapter,
        )

        d1 = box.send("single", "Backup done", key="backup", now=self.t0)
        d2 = box.send("single", "Backup done again", key="backup", now=self.t0 + timedelta(seconds=599))
        d3 = box.send("single", "Backup done later", key="backup", now=self.t0 + timedelta(seconds=600))
        d4 = box.send("single", "No key #1", now=self.t0)
        d5 = box.send("single", "No key #2", now=self.t0)

        self.assertEqual(d1.action, "sent")
        self.assertEqual(d2.action, "deduped")
        self.assertEqual(d2.reason, "duplicate_key")
        self.assertEqual(d3.action, "sent")
        self.assertEqual(d4.action, "sent")
        self.assertEqual(d5.action, "sent")
        self.assertEqual(len(adapter.sent), 4)
        self.assertEqual(len(box.read_ledger()), 5)

    def test_daily_limit_routes_overflow_to_digest_and_resets_next_day(self) -> None:
        state_dir = self._new_dir("daily-cap")
        adapter = MemoryAdapter()
        box = Outbox(
            config=OutboxConfig(state_dir=state_dir, daily_limit=2),
            adapter=adapter,
        )

        d1 = box.send("single", "Item 1", key="s1", now=self.t0)
        d2 = box.send("single", "Item 2", key="s2", now=self.t0 + timedelta(minutes=1))
        d3 = box.send("single", "Item 3 overflow", key="s3", now=self.t0 + timedelta(minutes=2))
        d_now = box.send("now", "Critical bypasses daily cap", key="n1", now=self.t0 + timedelta(minutes=3))
        d_next_day = box.send("single", "Next day item", key="s4", now=self.t0 + timedelta(days=1))

        self.assertEqual(d1.action, "sent")
        self.assertEqual(d2.action, "sent")
        self.assertEqual(d3.action, "queued_digest")
        self.assertEqual(d3.reason, "daily_limit_exceeded")
        self.assertEqual(d_now.action, "sent")
        self.assertEqual(d_next_day.action, "sent")
        self.assertEqual(len(box.pending_digest()), 1)
        self.assertEqual(len(adapter.sent), 4)

    def test_quiet_hours_default_off(self) -> None:
        state_dir = self._new_dir("quiet-default")
        adapter = MemoryAdapter()
        box = Outbox(config=OutboxConfig(state_dir=state_dir), adapter=adapter)
        self.assertFalse(box.config.quiet_hours.enabled)

        midnight = datetime(2026, 12, 1, 2, 0, 0, tzinfo=self.tz)
        d = box.send("single", "Sent at 02:00 because quiet hours off", now=midnight)
        self.assertEqual(d.action, "sent")
        self.assertEqual(len(adapter.sent), 1)

    def test_quiet_hours_cross_midnight_and_same_day(self) -> None:
        state_dir = self._new_dir("quiet-cross")
        adapter = MemoryAdapter()
        box = Outbox(
            config=OutboxConfig(
                state_dir=state_dir,
                quiet_hours=QuietHours(enabled=True, start="22:00", end="08:00"),
            ),
            adapter=adapter,
        )

        at_2330 = datetime(2026, 12, 1, 23, 30, 0, tzinfo=self.tz)
        at_0759 = datetime(2026, 12, 2, 7, 59, 0, tzinfo=self.tz)
        at_0800 = datetime(2026, 12, 2, 8, 0, 0, tzinfo=self.tz)

        d_quiet_single = box.send("single", "Quiet single", now=at_2330)
        d_quiet_now = box.send("now", "Quiet urgent", now=at_2330)
        d_quiet_log = box.send("log", "Quiet log", now=at_2330)
        d_early_single = box.send("single", "Still quiet", now=at_0759)
        d_morning_single = box.send("single", "Morning awake", now=at_0800)

        self.assertEqual(d_quiet_single.action, "queued_digest")
        self.assertEqual(d_quiet_single.reason, "quiet_hours")
        self.assertEqual(d_quiet_now.action, "sent")
        self.assertEqual(d_quiet_log.action, "logged")
        self.assertEqual(d_early_single.action, "queued_digest")
        self.assertEqual(d_morning_single.action, "sent")
        self.assertEqual(len(box.pending_digest()), 2)

        # Same-day quiet window: 13:00-15:00
        nap_box = Outbox(
            config=OutboxConfig(
                state_dir=self._new_dir("quiet-sameday"),
                quiet_hours=QuietHours(enabled=True, start="13:00", end="15:00"),
            ),
            adapter=MemoryAdapter(),
        )
        d_in = nap_box.send("single", "During nap", now=datetime(2026, 12, 1, 14, 0, tzinfo=self.tz))
        d_out = nap_box.send("single", "After nap", now=datetime(2026, 12, 1, 15, 0, tzinfo=self.tz))
        self.assertEqual(d_in.action, "queued_digest")
        self.assertEqual(d_in.reason, "quiet_hours")
        self.assertEqual(d_out.action, "sent")

    def test_retry_queue_flush_and_max_retries(self) -> None:
        state_dir = self._new_dir("retry")
        adapter = KeyedFlakyAdapter({"m-recover": 2, "m-dead": 10})
        box = Outbox(
            config=OutboxConfig(state_dir=state_dir, max_retries=2),
            adapter=adapter,
        )

        d1 = box.send("now", "Will recover on 2nd flush", key="m-recover", now=self.t0)
        d2 = box.send("now", "Always fails", key="m-dead", now=self.t0)
        self.assertEqual(d1.action, "queued_retry")
        self.assertEqual(d2.action, "queued_retry")
        self.assertEqual(len(box.pending_retries()), 2)

        # Dry-run flush should not send or mutate queue
        dry_report = box.flush(dry_run=True, now=self.t0 + timedelta(minutes=1))
        self.assertTrue(dry_report.dry_run)
        self.assertEqual(dry_report.attempted, 2)
        self.assertEqual(len(box.pending_retries()), 2)

        # Flush #1: both fail (retries -> 1, still under max_retries=2)
        r1 = box.flush(now=self.t0 + timedelta(minutes=2))
        self.assertEqual(r1.attempted, 2)
        self.assertEqual(r1.sent, 0)
        self.assertEqual(r1.still_pending, 2)
        self.assertEqual(r1.exhausted, 0)

        # Flush #2: m-recover succeeds, m-dead hits max_retries=2 and drops out
        r2 = box.flush(now=self.t0 + timedelta(minutes=3))
        self.assertEqual(r2.attempted, 2)
        self.assertEqual(r2.sent, 1)
        self.assertEqual(r2.still_pending, 0)
        self.assertEqual(r2.exhausted, 1)
        self.assertEqual(len(box.pending_retries()), 0)
        self.assertEqual([m.key for m in adapter.sent], ["m-recover"])

        actions = [row["action"] for row in box.read_ledger()]
        self.assertIn("flushed_sent", actions)
        self.assertIn("retry_exhausted", actions)

    def test_zero_max_retries_exhausts_immediately(self) -> None:
        state_dir = self._new_dir("zero-retry")
        adapter = MemoryAdapter(fail_times=1)
        box = Outbox(config=OutboxConfig(state_dir=state_dir, max_retries=0), adapter=adapter)

        d = box.send("now", "No retries configured", now=self.t0)
        self.assertEqual(d.action, "retry_exhausted")
        self.assertEqual(d.reason, "max_retries_reached")
        self.assertEqual(len(box.pending_retries()), 0)

    def test_dry_run_has_no_side_effects(self) -> None:
        state_dir = self._new_dir("dry-run")
        adapter = MemoryAdapter()
        box = Outbox(config=OutboxConfig(state_dir=state_dir, daily_limit=1), adapter=adapter)

        d = box.send("single", "Preview only", key="k-preview", dry_run=True, now=self.t0)
        self.assertTrue(d.dry_run)
        self.assertEqual(d.action, "sent")
        self.assertEqual(len(adapter.sent), 0)
        self.assertFalse(box.ledger_path.exists())
        self.assertFalse(box.state_path.exists())
        self.assertFalse(box.digest_path.exists())

        # Sending the same key for real right after dry-run must succeed
        d_real = box.send("single", "Real send", key="k-preview", now=self.t0)
        self.assertEqual(d_real.action, "sent")
        self.assertEqual(len(adapter.sent), 1)

    def test_console_and_file_adapters(self) -> None:
        buf = io.StringIO()
        console = ConsoleAdapter(stream=buf)
        msg = OutboxMessage(
            message_id="abc123",
            level="single",
            text="Hello owner",
            created_at=self.t0.isoformat(),
            title="Reminder",
            source="clock",
        )
        console.send(msg)
        self.assertIn("[OUTBOX][single]", buf.getvalue())
        self.assertIn("Reminder: Hello owner", buf.getvalue())

        out_dir = self._new_dir("file-adapter")
        out_file = out_dir / "delivered.jsonl"
        file_adapter = FileAdapter(out_file)
        file_adapter.send(msg)
        rows = [json.loads(line) for line in out_file.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["channel"], "file")
        self.assertEqual(rows[0]["message"]["text"], "Hello owner")

    def test_flush_digest_and_failure_preserves_queue(self) -> None:
        state_dir = self._new_dir("digest-flush")
        flaky = MemoryAdapter(fail_times=1)
        box = Outbox(config=OutboxConfig(state_dir=state_dir), adapter=flaky)
        box.send("digest", "First digest item", now=self.t0)
        box.send("digest", "Second digest item", now=self.t0)

        d_fail = box.flush_digest(now=self.t0 + timedelta(hours=1))
        self.assertIsNotNone(d_fail)
        assert d_fail is not None
        self.assertEqual(d_fail.action, "digest_failed")
        self.assertEqual(len(box.pending_digest()), 2)

        d_ok = box.flush_digest(now=self.t0 + timedelta(hours=2))
        self.assertIsNotNone(d_ok)
        assert d_ok is not None
        self.assertEqual(d_ok.action, "digest_sent")
        self.assertEqual(len(box.pending_digest()), 0)
        self.assertEqual(len(flaky.sent), 1)
        self.assertIn("First digest item", flaky.sent[0].text)
        self.assertIn("Second digest item", flaky.sent[0].text)

    def test_cli_end_to_end(self) -> None:
        work = self._new_dir("cli")
        state_dir = work / "state"
        delivered = work / "out.jsonl"
        cfg_file = work / "config.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "state_dir": str(state_dir),
                    "dedup_window_seconds": 3600,
                    "daily_limit": 1,
                    "max_retries": 2,
                    "quiet_hours": {"enabled": False, "start": "22:00", "end": "08:00"},
                }
            ),
            encoding="utf-8",
        )

        # Dry-run send
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = outbox_main(
                [
                    "--config",
                    str(cfg_file),
                    "--adapter",
                    "file",
                    "--output-file",
                    str(delivered),
                    "--json",
                    "send",
                    "--level",
                    "single",
                    "--text",
                    "CLI test",
                    "--key",
                    "cli-1",
                    "--dry-run",
                    "--now",
                    "2026-12-01T10:00:00+08:00",
                ]
            )
        self.assertEqual(rc, 0)
        res = json.loads(buf.getvalue())
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["action"], "sent")
        self.assertFalse(delivered.exists())

        # Real send + overflow to digest + digest flush + status
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc1 = outbox_main(
                [
                    "--config",
                    str(cfg_file),
                    "--adapter",
                    "file",
                    "--output-file",
                    str(delivered),
                    "--json",
                    "send",
                    "--level",
                    "single",
                    "--text",
                    "CLI message 1",
                    "--key",
                    "cli-1",
                    "--now",
                    "2026-12-01T10:00:00+08:00",
                ]
            )
            rc2 = outbox_main(
                [
                    "--config",
                    str(cfg_file),
                    "--adapter",
                    "file",
                    "--output-file",
                    str(delivered),
                    "--json",
                    "send",
                    "--level",
                    "single",
                    "--text",
                    "CLI message 2 over limit",
                    "--key",
                    "cli-2",
                    "--now",
                    "2026-12-01T10:05:00+08:00",
                ]
            )
        self.assertEqual(rc1, 0)
        self.assertEqual(rc2, 0)
        lines = buf.getvalue().strip().splitlines()
        self.assertEqual(json.loads(lines[0])["action"], "sent")
        self.assertEqual(json.loads(lines[1])["action"], "queued_digest")

        buf_status = io.StringIO()
        with redirect_stdout(buf_status):
            rc_st = outbox_main(["--config", str(cfg_file), "--json", "status"])
        self.assertEqual(rc_st, 0)
        status = json.loads(buf_status.getvalue())
        self.assertEqual(status["pending_digest"], 1)
        self.assertEqual(status["ledger_entries"], 2)

        buf_dig = io.StringIO()
        with redirect_stdout(buf_dig):
            rc_dig = outbox_main(
                [
                    "--config",
                    str(cfg_file),
                    "--adapter",
                    "file",
                    "--output-file",
                    str(delivered),
                    "--json",
                    "digest",
                    "--now",
                    "2026-12-02T08:00:00+08:00",
                ]
            )
        self.assertEqual(rc_dig, 0)
        self.assertEqual(json.loads(buf_dig.getvalue())["action"], "digest_sent")
        self.assertEqual(len(delivered.read_text(encoding="utf-8").splitlines()), 2)

    def test_cli_quiet_hours_and_flush(self) -> None:
        work = self._new_dir("cli-quiet")
        state_dir = work / "state"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = outbox_main(
                [
                    "--state-dir",
                    str(state_dir),
                    "--quiet-hours",
                    "22:00-08:00",
                    "--json",
                    "send",
                    "--level",
                    "single",
                    "--text",
                    "Late night update",
                    "--now",
                    "2026-12-01T23:15:00+08:00",
                ]
            )
        self.assertEqual(rc, 0)
        res = json.loads(buf.getvalue())
        self.assertEqual(res["action"], "queued_digest")
        self.assertEqual(res["reason"], "quiet_hours")

        buf_flush = io.StringIO()
        with redirect_stdout(buf_flush):
            rc_fl = outbox_main(["--state-dir", str(state_dir), "--json", "flush"])
        self.assertEqual(rc_fl, 0)
        self.assertEqual(json.loads(buf_flush.getvalue())["attempted"], 0)

    def test_fresh_copy_runs_demo_and_full_unittest(self) -> None:
        if os.environ.get("OUTBOX_IN_FRESH_COPY") == "1":
            return
        fresh_root = self._new_dir("fresh-copy")
        fresh_outbox = fresh_root / "outbox"
        shutil.copytree(
            OUTBOX_DIR,
            fresh_outbox,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        child_env = dict(os.environ)
        child_env["OUTBOX_IN_FRESH_COPY"] = "1"

        demo_proc = subprocess.run(
            [sys.executable, "-B", "demo.py"],
            cwd=str(fresh_outbox),
            env=child_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(demo_proc.returncode, 0, msg=demo_proc.stderr)
        self.assertIn("JSONL ledger sample", demo_proc.stdout)

        test_proc = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
            cwd=str(fresh_outbox),
            env=child_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(test_proc.returncode, 0, msg=test_proc.stderr)
        self.assertIn("OK", test_proc.stderr)


if __name__ == "__main__":
    unittest.main()
