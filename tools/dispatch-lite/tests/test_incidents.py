"""Incident exam set: fixed cases built from real dispatch accidents.

Each case names the accident class, the setup, and the expected outcome.
These are regression exams, not tuning knobs: when a gate changes, the exam
expectations stay and the implementation must still catch every case.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from typing import Any, Dict

TOOL_DIR = Path(__file__).resolve().parent.parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

import dispatch  # noqa: E402

CRITERIA = ["Output file report.md exists and the test command exits with code 0."]


class IncidentExamTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.run_dir = Path(tempfile.mkdtemp(prefix="dispatch-incident-test-"))
        self.quotas_dir = self.run_dir / "quotas"
        self.quotas_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.run_dir / "tasks.jsonl"
        for pool_id in ("alpha-main", "beta-main", "text-main"):
            self._write_quota(pool_id, {"remaining_pct": 90.0})
        cfg: Dict[str, Any] = {
            "ledger_path": str(self.ledger_path),
            "default_stop_line": 20.0,
            "default_max_attempts": 5,
            "sandbox": {
                "allowed_write_roots": [str(self.run_dir)],
                "forbidden_read": ["secrets/"],
            },
            "strong_matter": {
                "keywords": ["花钱", "付费", "对外发布", "删除", "账号", "密钥库"],
                "negation_window": 8,
            },
            "pools": [
                {
                    "id": "alpha-main",
                    "family": "family-a",
                    "quota_file": str(self.quotas_dir / "alpha-main.json"),
                    "priority": 1,
                    "capabilities": ["text", "code", "local", "install"],
                },
                {
                    "id": "beta-main",
                    "family": "family-b",
                    "quota_file": str(self.quotas_dir / "beta-main.json"),
                    "priority": 2,
                    "capabilities": ["text", "code", "local", "install"],
                },
                {
                    "id": "text-main",
                    "family": "family-e",
                    "quota_file": str(self.quotas_dir / "text-main.json"),
                    "priority": 1,
                    "text_only": True,
                    "capabilities": ["text"],
                },
            ],
        }
        config_path = self.run_dir / "config.json"
        config_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        self.config = dispatch.load_config(config_path)

    def _write_quota(self, pool_id: str, data: Dict[str, Any]) -> None:
        (self.quotas_dir / f"{pool_id}.json").write_text(
            json.dumps(data), encoding="utf-8"
        )

    def _new(self, title: str, **kwargs: Any) -> Dict[str, Any]:
        return dispatch.cmd_new(self.config, self.ledger_path, title, CRITERIA, **kwargs)

    def _task(self, task_id: str) -> dispatch.TaskState:
        return dispatch.replay_ledger(self.ledger_path)[task_id]

    def test_incident_strong_matter_miss_is_caught(self) -> None:
        """Accident: a strong-matter task was claimed and started with no
        strong judgment, stop, or approval record. Expected: routing judges
        strong matter before allocation and start stops for approval."""
        self._new("Buy domain", description="花钱购买域名并写入 report.md 文件")
        result = dispatch.cmd_pick(self.config, self.ledger_path, task_id="T-001")
        self.assertTrue(result["routing_decision"]["strong"]["would_block"])
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        task = self._task("T-001")
        self.assertEqual(task.status, "stopped")
        self.assertEqual(task.attempt, 0)
        events = [ev["event"] for ev in task.history]
        self.assertIn("task_stopped", events)
        self.assertIn("stop_notified", events)

    def test_incident_routing_ignores_quota_is_caught(self) -> None:
        """Accident: a task queued behind an exhausted pool while patrol
        never rerouted it. Expected: exhausted pools are never allocated and
        the task lands on an eligible pool with the decision recorded."""
        self._write_quota("alpha-main", {"remaining_pct": 0.0})
        self._new("Write code", description="生成 report.md 文件")
        result = dispatch.cmd_pick(self.config, self.ledger_path, task_id="T-001")
        self.assertNotEqual(result["selected"]["pool_id"], "alpha-main")
        eligible = result["routing_decision"]["quota"]["eligible_pools"]
        self.assertNotIn("alpha-main", eligible)
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")

    def test_incident_zero_output_fake_completion_is_caught(self) -> None:
        """Accident: a worker exited 0 with no output and the task looked
        done. Expected: the cheap check stops it as a fake completion."""
        empty_worker = self.run_dir / "empty_worker.py"
        empty_worker.write_text(
            "import json\nprint(json.dumps({'ok': True}))\n", encoding="utf-8"
        )
        cfg = json.loads((self.run_dir / "config.json").read_text(encoding="utf-8"))
        cfg["pools"][0]["worker_command"] = ["python3", str(empty_worker)]
        (self.run_dir / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        self.config = dispatch.load_config(self.run_dir / "config.json")
        self._new("Write code", description="生成 report.md 文件")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(
                self.config,
                self.ledger_path,
                "T-001",
                "alpha-main",
                run_adapter=True,
                work_dir=str(self.run_dir / "work"),
            )
        task = self._task("T-001")
        self.assertEqual(task.status, "stopped")
        self.assertIn("zero-output", task.stop_reason or "")

    def test_incident_evidence_handoff_blocks_review_is_caught(self) -> None:
        """Accident: review stalled because the reviewer only saw the
        artifact, not the red flags and auto-fixes behind it. Expected: the
        evidence pack carries flags, fixes, and full history to review."""
        planned = self.run_dir / "deep" / "report.md"
        self._new(
            "Write nested report",
            description="把结论写入嵌套目录的 report.md 文件",
            artifact_path=str(planned),
        )
        dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        artifact = self.run_dir / "a.md"
        raw = self.run_dir / "r.txt"
        artifact.write_text("# done\n", encoding="utf-8")
        raw.write_text("log\n", encoding="utf-8")
        dispatch.cmd_deliver(
            self.ledger_path, "T-001", str(artifact), str(raw), config=self.config
        )
        result = dispatch.cmd_review_pick(self.config, self.ledger_path, "T-001")
        pack = json.loads(Path(result["evidence_pack_path"]).read_text(encoding="utf-8"))
        self.assertTrue(pack["red_flags"][0]["resolved"])
        self.assertIn("fix_note", pack["red_flags"][0])
        self.assertIn(
            "red_flag_fixed", [ev["event"] for ev in pack["history"]]
        )
        self.assertTrue(pack["cheap_checks"])

    def test_incident_undispositioned_stop_is_caught(self) -> None:
        """Accident: an authorization request came back and sat undispositioned
        with no record of who decided what. Expected: patrol flags the stop
        as an anomaly until a disposition is recorded."""
        self._new("Buy domain", description="花钱购买域名并写入 report.md 文件")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        report = dispatch.cmd_patrol(self.ledger_path)
        item = next(r for r in report if r["task_id"] == "T-001")
        self.assertTrue(any("stop_without_disposition" in a for a in item["anomalies"]))
        dispatch.cmd_approve(self.ledger_path, "T-001", "stop", note="declined")
        report = dispatch.cmd_patrol(self.ledger_path)
        item = next(r for r in report if r["task_id"] == "T-001")
        self.assertEqual(item["anomalies"], [])

    def test_incident_negation_false_positive_is_caught(self) -> None:
        """Accident: the cheap check flagged nine tasks whose text said
        'does not involve' the strong keywords. Expected: negated and
        guard-predicate mentions pass; real strong matter still blocks."""
        released = self._new(
            "Local report",
            description="不涉及账号、付费与对外发布，只生成本地 report.md 文件",
        )
        self.assertIsNone(released["strong_matter"])
        started = dispatch.cmd_start(
            self.config, self.ledger_path, "T-001", "alpha-main"
        )
        self.assertEqual(started["task"]["status"], "working")

        guarded = self._new(
            "Guarded vault note",
            description="密钥库保持禁读，只把结论写入 report.md 文件",
        )
        self.assertIsNone(guarded["strong_matter"])

        blocked = self._new(
            "Must pay",
            description="不得不花钱购买服务，并把结论写入 report.md 文件",
        )
        self.assertIsNotNone(blocked["strong_matter"])
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(self.config, self.ledger_path, "T-003", "alpha-main")
        self.assertEqual(self._task("T-003").status, "stopped")


if __name__ == "__main__":
    unittest.main()
