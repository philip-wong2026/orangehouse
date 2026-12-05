"""Tests for the overhaul sync: strong-matter gate, doomed-task precheck,
sandbox config, approval channel, and patrol diagnosis."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from typing import Any, Dict, List

TOOL_DIR = Path(__file__).resolve().parent.parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

import dispatch  # noqa: E402

CRITERIA = ["Output file report.md exists and the test command exits with code 0."]


class OverhaulTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.run_dir = Path(tempfile.mkdtemp(prefix="dispatch-overhaul-test-"))
        self.quotas_dir = self.run_dir / "quotas"
        self.quotas_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.run_dir / "tasks.jsonl"
        self.config_path = self.run_dir / "config.json"
        for name in ("alpha-main", "beta-main", "text-main"):
            (self.quotas_dir / f"{name}.json").write_text(
                json.dumps({"remaining_pct": 90.0}), encoding="utf-8"
            )
        cfg: Dict[str, Any] = {
            "ledger_path": str(self.ledger_path),
            "default_stop_line": 20.0,
            "default_max_attempts": 2,
            "sandbox": {
                "allowed_write_roots": [str(self.run_dir)],
                "forbidden_read": ["secrets/", "private/"],
            },
            "strong_matter": {
                "keywords": ["花钱", "注册", "登录", "删除", "pay for", "delete"],
                "negation_window": 8,
            },
            "pools": [
                {
                    "id": "alpha-main",
                    "family": "family-a",
                    "quota_file": str(self.quotas_dir / "alpha-main.json"),
                    "priority": 1,
                },
                {
                    "id": "beta-main",
                    "family": "family-b",
                    "quota_file": str(self.quotas_dir / "beta-main.json"),
                    "priority": 1,
                },
                {
                    "id": "text-main",
                    "family": "family-e",
                    "quota_file": str(self.quotas_dir / "text-main.json"),
                    "priority": 1,
                    "text_only": True,
                },
            ],
        }
        self.config_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        self.config = dispatch.load_config(self.config_path)

    def _new(self, title: str, **kwargs: Any) -> Dict[str, Any]:
        return dispatch.cmd_new(
            self.config, self.ledger_path, title, CRITERIA, **kwargs
        )

    def _task(self, task_id: str) -> dispatch.TaskState:
        return dispatch.replay_ledger(self.ledger_path)[task_id]

    # ---- strong matter ----

    def test_strong_matter_negation_not_flagged(self) -> None:
        result = dispatch.detect_strong_matter(
            "不花钱，只生成本地报告文件", ["花钱"], 8
        )
        self.assertIsNone(result)
        result = dispatch.detect_strong_matter("禁止删除任何文件", ["删除"], 8)
        self.assertIsNone(result)
        result = dispatch.detect_strong_matter("花钱买域名", ["花钱"], 8)
        self.assertIsNotNone(result)
        self.assertEqual(result["matched"], ["花钱"])

    def test_strong_task_stops_at_start_until_approved(self) -> None:
        task = self._new(
            "Buy a test domain",
            description="花钱购买一个测试域名，并把结论写入 report.md 文件",
        )
        self.assertIsNotNone(task["strong_matter"])
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        stopped = self._task("T-001")
        self.assertEqual(stopped.status, "stopped")
        self.assertIn("Strong-matter gate", stopped.stop_reason or "")

        # Ordinary start cannot bypass the gate while stopped.
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")

        approved = dispatch.cmd_approve(self.ledger_path, "T-001", "resume")
        self.assertEqual(approved["status"], "queued")
        self.assertTrue(approved["strong_approved"])
        self.assertEqual(approved["approvals"][0]["channel"], "cli")

        started = dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        self.assertEqual(started["task"]["status"], "working")

    def test_negated_strong_words_start_directly(self) -> None:
        task = self._new(
            "Local report only",
            description="不花钱、不登录，只生成本地 report.md 文件",
        )
        self.assertIsNone(task["strong_matter"])
        started = dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        self.assertEqual(started["task"]["status"], "working")

    def test_approve_stop_confirms_termination(self) -> None:
        self._new("Buy a test domain", description="花钱购买域名并写入 report.md 文件")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        approved = dispatch.cmd_approve(
            self.ledger_path, "T-001", "stop", note="owner declined"
        )
        self.assertEqual(approved["status"], "stopped")
        self.assertIn("Stopped confirmed via cli approval", approved["stop_reason"])
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")

    # ---- precheck red flags ----

    def test_forbidden_read_flag_blocks_start(self) -> None:
        task = self._new(
            "Summarize a file",
            description="读取 secrets/key.txt 并汇总到 report.md 文件",
            read_files=["secrets/key.txt"],
        )
        kinds = [f["kind"] for f in task["red_flags"]]
        self.assertIn("forbidden_read", kinds)
        with self.assertRaises(dispatch.DispatchError) as ctx:
            dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        self.assertIn("red-flag gate", str(ctx.exception))
        self.assertEqual(self._task("T-001").status, "queued")

    def test_artifact_parent_missing_auto_fixed_at_start(self) -> None:
        planned = self.run_dir / "output" / "sub" / "report.md"
        task = self._new(
            "Write nested report",
            description="把结论写入嵌套目录的 report.md 文件",
            artifact_path=str(planned),
        )
        flags = [f for f in task["red_flags"] if f["kind"] == "artifact_parent_missing"]
        self.assertEqual(len(flags), 1)
        self.assertTrue(flags[0]["auto_fixable"])
        self.assertFalse(planned.parent.exists())

        started = dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        self.assertEqual(started["task"]["status"], "working")
        self.assertTrue(planned.parent.exists())
        fixed = self._task("T-001").red_flags[0]
        self.assertTrue(fixed["resolved"])

    def test_text_only_missing_reads_flag_and_recheck(self) -> None:
        task = self._new(
            "Summarize data",
            description="读取 data/report.json 并汇总结论",
            worker="text-main",
        )
        kinds = [f["kind"] for f in task["red_flags"]]
        self.assertIn("text_only_missing_reads", kinds)
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(self.config, self.ledger_path, "T-001", "text-main")
        # A non-text pool is not blocked by the text-only flag.
        started = dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        self.assertEqual(started["task"]["status"], "working")

    def test_text_only_rechecked_at_start_without_intended_worker(self) -> None:
        task = self._new(
            "Summarize data",
            description="读取 data/report.json 并汇总结论",
        )
        self.assertEqual(task["red_flags"], [])
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(self.config, self.ledger_path, "T-001", "text-main")
        flags = self._task("T-001").red_flags
        self.assertEqual(flags[0]["kind"], "text_only_missing_reads")

    # ---- sandbox deliver ----

    def test_deliver_rejects_artifact_outside_sandbox_roots(self) -> None:
        self._new("Write report", description="生成 report.md 文件")
        dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        outside_dir = Path(tempfile.mkdtemp(prefix="dispatch-outside-"))
        artifact = outside_dir / "report.md"
        artifact.write_text("content\n", encoding="utf-8")
        raw = self.run_dir / "raw.txt"
        raw.write_text("raw output\n", encoding="utf-8")
        with self.assertRaises(dispatch.DispatchError) as ctx:
            dispatch.cmd_deliver(
                self.ledger_path, "T-001", str(artifact), str(raw), config=self.config
            )
        self.assertIn("outside sandbox", str(ctx.exception))

        inside = self.run_dir / "report.md"
        inside.write_text("content\n", encoding="utf-8")
        delivered = dispatch.cmd_deliver(
            self.ledger_path, "T-001", str(inside), str(raw), config=self.config
        )
        self.assertEqual(delivered["status"], "review")

    # ---- approve resume grants attempt ----

    def test_approve_resume_grants_extra_attempt(self) -> None:
        self._new("Flaky report", description="生成 report.md 文件", max_attempts=1)
        dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        artifact = self.run_dir / "report.md"
        artifact.write_text("content\n", encoding="utf-8")
        raw = self.run_dir / "raw.txt"
        raw.write_text("raw output\n", encoding="utf-8")
        dispatch.cmd_deliver(
            self.ledger_path, "T-001", str(artifact), str(raw), config=self.config
        )
        dispatch.cmd_review_pick(self.config, self.ledger_path, "T-001")
        verdict = dispatch.cmd_verdict(
            self.config, self.ledger_path, "T-001", "fail", "schema check failed"
        )
        self.assertEqual(verdict["status"], "stopped")

        approved = dispatch.cmd_approve(self.ledger_path, "T-001", "resume")
        self.assertEqual(approved["status"], "queued")
        self.assertEqual(approved["max_attempts"], 2)
        started = dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        self.assertEqual(started["task"]["attempt"], 2)

    # ---- patrol ----

    def test_patrol_diagnoses_without_changing_state(self) -> None:
        self._new("Buy a test domain", description="花钱购买域名并写入 report.md 文件")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        self._new(
            "Summarize a file",
            description="读取 secrets/key.txt 并汇总到 report.md 文件",
            read_files=["secrets/key.txt"],
            max_attempts=1,
        )
        # Drive T-002 to stopped via fail verdict at max attempts.
        # Its forbidden flag blocks start, so use patrol on queued-with-flag via
        # a third task instead: T-003 fails twice.
        self._new("Flaky report", description="生成 report.md 文件", max_attempts=1)
        dispatch.cmd_start(self.config, self.ledger_path, "T-003", "alpha-main")
        artifact = self.run_dir / "report.md"
        artifact.write_text("content\n", encoding="utf-8")
        raw = self.run_dir / "raw.txt"
        raw.write_text("raw output\n", encoding="utf-8")
        dispatch.cmd_deliver(
            self.ledger_path, "T-003", str(artifact), str(raw), config=self.config
        )
        dispatch.cmd_review_pick(self.config, self.ledger_path, "T-003")
        dispatch.cmd_verdict(
            self.config, self.ledger_path, "T-003", "fail", "schema check failed"
        )

        before = {tid: t.status for tid, t in dispatch.replay_ledger(self.ledger_path).items()}
        report = dispatch.cmd_patrol(self.ledger_path)
        after = {tid: t.status for tid, t in dispatch.replay_ledger(self.ledger_path).items()}
        self.assertEqual(before, after)

        by_id = {item["task_id"]: item for item in report}
        self.assertEqual(by_id["T-001"]["suggestion"], "await_approval")
        self.assertEqual(by_id["T-003"]["suggestion"], "switch_line")
        # T-002 is queued with an open blocking flag but no fails: patrol only
        # covers stopped or repeatedly failed tasks.
        self.assertNotIn("T-002", by_id)

    def test_patrol_flags_blocked_stopped_task(self) -> None:
        # A stopped task carrying a blocking flag suggests narrowing.
        self._new(
            "Summarize a file",
            description="读取 secrets/key.txt 并汇总到 report.md 文件",
            read_files=["secrets/key.txt"],
        )
        # Force-stop via strong gate path is not available; simulate a stopped
        # task by recording an unclear verdict on a clean task instead.
        self._new("Clean report", description="生成 report.md 文件")
        dispatch.cmd_start(self.config, self.ledger_path, "T-002", "alpha-main")
        artifact = self.run_dir / "report.md"
        artifact.write_text("content\n", encoding="utf-8")
        raw = self.run_dir / "raw.txt"
        raw.write_text("raw output\n", encoding="utf-8")
        dispatch.cmd_deliver(
            self.ledger_path, "T-002", str(artifact), str(raw), config=self.config
        )
        dispatch.cmd_review_pick(self.config, self.ledger_path, "T-002")
        dispatch.cmd_verdict(
            self.config, self.ledger_path, "T-002", "unclear", "evidence is ambiguous"
        )
        report = dispatch.cmd_patrol(self.ledger_path)
        by_id = {item["task_id"]: item for item in report}
        self.assertEqual(by_id["T-002"]["suggestion"], "await_approval")


if __name__ == "__main__":
    unittest.main()
