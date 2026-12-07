"""Tests for the 2026-12-07 sync: four-step routing, evidence packs, cheap
checks, same-cause stop, stop dispositions, installer queue, verification
stamps, gate observation mode, and negation-interval strong-matter scans."""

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


class Sync1207TestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.run_dir = Path(tempfile.mkdtemp(prefix="dispatch-sync1207-test-"))
        self.quotas_dir = self.run_dir / "quotas"
        self.quotas_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.run_dir / "tasks.jsonl"
        self.config_path = self.run_dir / "config.json"
        self._write_quota("alpha-main", {"remaining_pct": 90.0})
        self._write_quota("beta-main", {"remaining_pct": 90.0})
        self._write_quota("text-main", {"remaining_pct": 50.0})
        self.config = self._load_config({})

    def _write_quota(self, pool_id: str, data: Dict[str, Any]) -> None:
        (self.quotas_dir / f"{pool_id}.json").write_text(
            json.dumps(data), encoding="utf-8"
        )

    def _load_config(self, extra: Dict[str, Any]) -> dispatch.AppConfig:
        cfg: Dict[str, Any] = {
            "ledger_path": str(self.ledger_path),
            "default_stop_line": 20.0,
            "default_max_attempts": 5,
            "sandbox": {
                "allowed_write_roots": [str(self.run_dir)],
                "forbidden_read": ["secrets/", "private/"],
            },
            "strong_matter": {
                "keywords": [
                    "花钱",
                    "付费",
                    "注册",
                    "登录",
                    "对外发布",
                    "删除",
                    "账号",
                    "密钥库",
                    "pay for",
                    "delete",
                ],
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
        cfg.update(extra)
        self.config_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        return dispatch.load_config(self.config_path)

    def _new(self, title: str, **kwargs: Any) -> Dict[str, Any]:
        return dispatch.cmd_new(self.config, self.ledger_path, title, CRITERIA, **kwargs)

    def _task(self, task_id: str) -> dispatch.TaskState:
        return dispatch.replay_ledger(self.ledger_path)[task_id]

    def _deliverables(self, name: str) -> tuple[Path, Path]:
        artifact = self.run_dir / f"{name}-artifact.md"
        raw = self.run_dir / f"{name}-raw.txt"
        artifact.write_text("# deliverable\n", encoding="utf-8")
        raw.write_text("raw output line\n", encoding="utf-8")
        return artifact, raw

    def _to_review(self, task_id: str, name: str) -> None:
        dispatch.cmd_start(self.config, self.ledger_path, task_id, "alpha-main")
        art, raw = self._deliverables(name)
        dispatch.cmd_deliver(
            self.ledger_path, task_id, str(art), str(raw), config=self.config
        )

    # ---- negation intervals ----

    def test_negation_parallel_list_and_double_negation(self) -> None:
        kw = ["账号", "付费", "对外发布", "花钱", "登录", "删除"]
        self.assertIsNone(
            dispatch.detect_strong_matter("不涉及账号、付费与对外发布", kw, 8)
        )
        self.assertIsNone(
            dispatch.detect_strong_matter("不涉及四类大事：付费、对外发布", kw, 8)
        )
        hit = dispatch.detect_strong_matter("不得不花钱", kw, 8)
        self.assertEqual(hit["matched"], ["花钱"])
        hit = dispatch.detect_strong_matter("不许登录后删除文件", kw, 8)
        self.assertEqual(hit["matched"], ["删除"])
        hit = dispatch.detect_strong_matter("未来要花钱", kw, 8)
        self.assertEqual(hit["matched"], ["花钱"])

    def test_negation_post_guard_predicates(self) -> None:
        kw = ["密钥库", "购买"]
        self.assertIsNone(dispatch.detect_strong_matter("密钥库保持禁读禁写", kw, 8))
        self.assertIsNone(
            dispatch.detect_strong_matter("读密钥库内容（拒收并写明）", kw, 8)
        )
        hit = dispatch.detect_strong_matter("购买服务不用担心", kw, 8)
        self.assertEqual(hit["matched"], ["购买"])

    def test_local_capability_need_is_negation_aware(self) -> None:
        self.assertIsNone(dispatch.detect_local_capability_need("文字调研，不需要模拟器"))
        self.assertEqual(
            dispatch.detect_local_capability_need("不需要模拟器，但要录屏"), "录屏"
        )

    # ---- four-step routing ----

    def test_routing_decision_records_four_steps(self) -> None:
        self._new("Write code", description="实现 report.md 生成脚本并跑测试")
        result = dispatch.cmd_pick(self.config, self.ledger_path, task_id="T-001")
        decision = result["routing_decision"]
        self.assertIn("quota", decision)
        self.assertIn("strong", decision)
        self.assertIn("capability", decision)
        self.assertIn("daily_cap", decision)
        self.assertEqual(decision["allocation"]["chosen"], result["selected"]["pool_id"])
        stored = self._task("T-001").routing_decision
        self.assertIsNotNone(stored)
        self.assertEqual(stored["allocation"]["chosen"], result["selected"]["pool_id"])

    def test_capability_gate_reroutes_local_work_off_text_pool(self) -> None:
        self._new(
            "Record simulator",
            description="跑模拟器录屏并把结论写入 report.md 文件",
            worker="text-main",
        )
        result = dispatch.cmd_pick(self.config, self.ledger_path, task_id="T-001")
        self.assertNotEqual(result["selected"]["pool_id"], "text-main")
        reroute = result["routing_decision"]["allocation"]["reroute"]
        self.assertIsNotNone(reroute)
        self.assertEqual(reroute["from"], "text-main")
        self.assertIn("local", reroute["missing"])

    def test_text_task_prefers_text_pool(self) -> None:
        self._write_quota("alpha-main", {"remaining_pct": 95.0})
        self._new(
            "Summarize research",
            description="纯文字整理调研摘要，写入 report.md 文件",
            task_kind="text",
        )
        result = dispatch.cmd_pick(self.config, self.ledger_path, task_id="T-001")
        self.assertEqual(result["selected"]["pool_id"], "text-main")

    def test_capability_gate_refuses_start_on_incapable_pool(self) -> None:
        self._new("Write code", description="实现生成脚本并跑单元测试，退出码为零")
        with self.assertRaises(dispatch.DispatchError) as ctx:
            dispatch.cmd_start(self.config, self.ledger_path, "T-001", "text-main")
        self.assertIn("Capability gate", str(ctx.exception))

    def test_weekly_tier_daily_cap(self) -> None:
        self.config = self._load_config(
            {
                "routing": {
                    "weekly_daily_tiers": [
                        {"min_weekly_used_pct": 60, "daily_cap": 2}
                    ]
                }
            }
        )
        for pool_id in ("alpha-main", "beta-main", "text-main"):
            self._write_quota(
                pool_id, {"remaining_pct": 90.0, "weekly_remaining_pct": 30.0}
            )
        self._new("Task one", description="生成 report.md 文件")
        result = dispatch.cmd_pick(self.config, self.ledger_path, task_id="T-001")
        self.assertEqual(result["routing_decision"]["daily_cap"]["daily_cap"], 2)
        self._new("Task two", description="生成 report.md 文件")
        with self.assertRaises(dispatch.DispatchError) as ctx:
            dispatch.cmd_pick(self.config, self.ledger_path, task_id="T-002")
        self.assertIn("Daily cap", str(ctx.exception))

    def test_five_hour_guard_lines(self) -> None:
        self._write_quota(
            "alpha-main", {"remaining_pct": 90.0, "five_hour_remaining_pct": 30.0}
        )
        self._write_quota(
            "beta-main", {"remaining_pct": 90.0, "five_hour_remaining_pct": 30.0}
        )
        self._write_quota(
            "text-main", {"remaining_pct": 90.0, "five_hour_remaining_pct": 30.0}
        )
        self._new("Write code", description="生成 report.md 文件")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_pick(self.config, self.ledger_path, task_id="T-001")
        # Reviewers may still be picked under the background guard line.
        chosen, _diag = dispatch.select_pool(self.config, exclude_family="family-a")
        self.assertIsNotNone(chosen)

    def test_stale_quota_reading_not_eligible(self) -> None:
        self.config = self._load_config({"routing": {"quota_stale_minutes": 15}})
        for pool_id in ("alpha-main", "beta-main", "text-main"):
            self._write_quota(
                pool_id,
                {"remaining_pct": 90.0, "updated_at": "2020-01-01T00:00:00Z"},
            )
        reading = dispatch.read_quota(self.config.pools["alpha-main"], self.config)
        self.assertEqual(reading.status, "stale")
        self._new("Write code", description="生成 report.md 文件")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_pick(self.config, self.ledger_path, task_id="T-001")

    # ---- evidence pack + stamps ----

    def test_evidence_pack_carries_history_and_red_flags(self) -> None:
        planned = self.run_dir / "out" / "report.md"
        self._new(
            "Write nested report",
            description="把结论写入嵌套目录的 report.md 文件",
            artifact_path=str(planned),
        )
        self._to_review("T-001", "pack")
        result = dispatch.cmd_review_pick(self.config, self.ledger_path, "T-001")
        pack_path = Path(result["evidence_pack_path"])
        self.assertTrue(pack_path.is_file())
        pack = json.loads(pack_path.read_text(encoding="utf-8"))
        self.assertTrue(pack["red_flags"][0]["resolved"])
        event_types = [ev["event"] for ev in pack["history"]]
        self.assertIn("red_flag_fixed", event_types)
        self.assertIn("task_delivered", event_types)
        self.assertEqual(pack["prior_verdicts"], [])

        dispatch.cmd_verdict(
            self.config, self.ledger_path, "T-001", "fail", "missing section"
        )
        self._to_review("T-001", "pack2")
        result = dispatch.cmd_review_pick(self.config, self.ledger_path, "T-001")
        pack = json.loads(Path(result["evidence_pack_path"]).read_text(encoding="utf-8"))
        self.assertEqual(len(pack["prior_verdicts"]), 1)
        self.assertEqual(pack["prior_verdicts"][0]["result"], "fail")

    def test_pass_verdict_writes_verification_stamp(self) -> None:
        self._new("Write code", description="生成 report.md 文件")
        self._to_review("T-001", "stamp")
        dispatch.cmd_review_pick(self.config, self.ledger_path, "T-001")
        done = dispatch.cmd_verdict(
            self.config, self.ledger_path, "T-001", "pass", "all checks green"
        )
        stamp = done["verification_stamp"]
        self.assertEqual(stamp["tier"], "independent_review")
        self.assertEqual(stamp["verified_by"], done["reviewer_id"])
        self.assertTrue(stamp["verified"])
        self.assertTrue(stamp["not_verified"])
        self.assertEqual(stamp["evidence_pack_sha256"], done["evidence_pack_sha256"])

    def test_human_stop_stamp_marks_everything_not_verified(self) -> None:
        self._new("Buy domain", description="花钱购买域名并写入 report.md 文件")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        approved = dispatch.cmd_approve(self.ledger_path, "T-001", "stop")
        stamp = approved["verification_stamp"]
        self.assertEqual(stamp["tier"], "not_verified")
        self.assertEqual(stamp["verified"], [])
        self.assertTrue(stamp["not_verified"])

    def test_backfill_stamp_for_terminal_task_without_stamp(self) -> None:
        task = dispatch.TaskState(
            task_id="T-900",
            title="legacy",
            criteria=CRITERIA,
            status="done",
            max_attempts=2,
            reviewer_id="beta-main",
            last_verdict="pass",
        )
        stamp = dispatch.backfill_stamp(task)
        self.assertTrue(stamp["backfilled"])
        self.assertEqual(stamp["verified_by"], "beta-main")

    # ---- cheap checks ----

    def test_deliver_records_cheap_checks(self) -> None:
        self._new("Write code", description="生成 report.md 文件")
        self._to_review("T-001", "cheap")
        checks = self._task("T-001").cheap_checks
        deliver_checks = [c for c in checks if c["phase"] == "deliver"]
        self.assertTrue(deliver_checks)
        self.assertTrue(all(c["ok"] for c in deliver_checks[0]["checks"]))

    def test_zero_output_adapter_stops_task(self) -> None:
        empty_worker = self.run_dir / "empty_worker.py"
        empty_worker.write_text(
            "import json\nprint(json.dumps({'ok': True}))\n", encoding="utf-8"
        )
        cfg_extra = {
            "pools": [
                {
                    "id": "alpha-main",
                    "family": "family-a",
                    "quota_file": str(self.quotas_dir / "alpha-main.json"),
                    "priority": 1,
                    "capabilities": ["text", "code", "local", "install"],
                    "worker_command": ["python3", str(empty_worker)],
                },
                {
                    "id": "beta-main",
                    "family": "family-b",
                    "quota_file": str(self.quotas_dir / "beta-main.json"),
                    "priority": 2,
                },
            ]
        }
        self.config = self._load_config(cfg_extra)
        self._new("Write code", description="生成 report.md 文件")
        with self.assertRaises(dispatch.DispatchError) as ctx:
            dispatch.cmd_start(
                self.config,
                self.ledger_path,
                "T-001",
                "alpha-main",
                run_adapter=True,
                work_dir=str(self.run_dir / "work"),
            )
        self.assertIn("zero-output", str(ctx.exception))
        self.assertEqual(self._task("T-001").status, "stopped")

    # ---- same-cause stop ----

    def test_same_cause_three_rounds_stops_and_needs_change_note(self) -> None:
        self._new("Flaky task", description="生成 report.md 文件")
        for round_no in range(3):
            self._to_review("T-001", f"round{round_no}")
            dispatch.cmd_review_pick(self.config, self.ledger_path, "T-001")
            dispatch.cmd_verdict(
                self.config,
                self.ledger_path,
                "T-001",
                "fail",
                "output missing required section",
            )
        stopped = self._task("T-001")
        self.assertEqual(stopped.status, "stopped")
        self.assertIn("Same-cause stop", stopped.stop_reason or "")
        with self.assertRaises(dispatch.DispatchError) as ctx:
            dispatch.cmd_approve(self.ledger_path, "T-001", "resume")
        self.assertIn("change-note", str(ctx.exception))
        resumed = dispatch.cmd_approve(
            self.ledger_path,
            "T-001",
            "resume",
            change_note="worker now writes the missing section first",
        )
        self.assertEqual(resumed["status"], "queued")
        self.assertEqual(
            resumed["stop_dispositions"][-1]["change_note"],
            "worker now writes the missing section first",
        )

    def test_different_causes_do_not_trigger_same_cause_stop(self) -> None:
        self._new("Flaky task", description="生成 report.md 文件")
        notes = ["missing section", "wrong totals", "missing section"]
        for round_no, note in enumerate(notes):
            self._to_review("T-001", f"diff{round_no}")
            dispatch.cmd_review_pick(self.config, self.ledger_path, "T-001")
            dispatch.cmd_verdict(
                self.config, self.ledger_path, "T-001", "fail", note
            )
        self.assertEqual(self._task("T-001").status, "queued")

    # ---- stop disposition channel ----

    def test_stop_notification_and_patrol_anomaly(self) -> None:
        self._new("Buy domain", description="花钱购买域名并写入 report.md 文件")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(self.config, self.ledger_path, "T-001", "alpha-main")
        events = [ev["event"] for ev in self._task("T-001").history]
        self.assertIn("stop_notified", events)
        report = dispatch.cmd_patrol(self.ledger_path)
        item = next(r for r in report if r["task_id"] == "T-001")
        self.assertTrue(
            any("stop_without_disposition" in a for a in item["anomalies"])
        )
        dispatch.cmd_approve(self.ledger_path, "T-001", "stop")
        report = dispatch.cmd_patrol(self.ledger_path)
        item = next(r for r in report if r["task_id"] == "T-001")
        self.assertEqual(item["anomalies"], [])
        self.assertEqual(len(self._task("T-001").stop_dispositions), 1)

    # ---- observation mode ----

    def test_strong_gate_observe_records_and_proceeds(self) -> None:
        self.config = self._load_config({"gates": {"strong_matter": "observe"}})
        self._new("Buy domain", description="花钱购买域名并写入 report.md 文件")
        dispatch.cmd_pick(self.config, self.ledger_path, task_id="T-001")
        started = dispatch.cmd_start(
            self.config, self.ledger_path, "T-001", "alpha-main"
        )
        self.assertEqual(started["task"]["status"], "working")
        observations = [
            o
            for o in self._task("T-001").gate_observations
            if o.get("gate") == "strong_matter"
        ]
        self.assertEqual(len(observations), 1)
        self.assertTrue(observations[0]["would_block"])

    def test_gate_report_counts_false_alarm_candidates(self) -> None:
        self.config = self._load_config({"gates": {"strong_matter": "observe"}})
        self._new("Buy domain", description="花钱购买域名并写入 report.md 文件")
        self._to_review("T-001", "gate")
        dispatch.cmd_review_pick(self.config, self.ledger_path, "T-001")
        dispatch.cmd_verdict(
            self.config, self.ledger_path, "T-001", "pass", "verified fine"
        )
        report = dispatch.cmd_gate_report(self.ledger_path)
        bucket = report["gates"]["strong_matter"]
        self.assertEqual(bucket["would_block_count"], 1)
        self.assertEqual(bucket["candidate_false_alarms"], ["T-001"])

    # ---- installer queue ----

    def _install_task(self, name: str) -> tuple[Path, Path]:
        staging = self.run_dir / f"{name}-staging"
        target = self.run_dir / f"{name}-target"
        staging.mkdir(parents=True)
        target.mkdir(parents=True)
        (staging / "app.txt").write_text("new version\n", encoding="utf-8")
        (target / "app.txt").write_text("old version\n", encoding="utf-8")
        self._new(
            "Install app update",
            description="把暂存目录的文件装到目标目录并跑正式位测试",
            task_kind="install",
            install_from=str(staging),
            install_to=str(target),
        )
        return staging, target

    def test_installer_refuses_unreviewed_task(self) -> None:
        self._install_task("refuse")
        with self.assertRaises(dispatch.DispatchError) as ctx:
            dispatch.cmd_install(self.config, self.ledger_path, "T-001")
        self.assertIn("Install refused", str(ctx.exception))
        self.assertEqual(self._task("T-001").install_result["result"], "refused")

    def test_installer_places_files_with_backup(self) -> None:
        _staging, target = self._install_task("ok")
        self._to_review("T-001", "inst")
        dispatch.cmd_review_pick(self.config, self.ledger_path, "T-001")
        dispatch.cmd_verdict(
            self.config, self.ledger_path, "T-001", "pass", "install payload verified"
        )
        result = dispatch.cmd_install(
            self.config,
            self.ledger_path,
            "T-001",
            test_command=["python3", "-c", "assert open('app.txt').read().startswith('new')"],
        )
        self.assertEqual(result["install_result"]["result"], "installed")
        self.assertEqual((target / "app.txt").read_text(encoding="utf-8"), "new version\n")
        backups = list(target.glob("app.txt.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "old version\n")

    def test_installer_rolls_back_on_test_failure(self) -> None:
        _staging, target = self._install_task("rollback")
        self._to_review("T-001", "inst2")
        dispatch.cmd_review_pick(self.config, self.ledger_path, "T-001")
        dispatch.cmd_verdict(
            self.config, self.ledger_path, "T-001", "pass", "install payload verified"
        )
        with self.assertRaises(dispatch.DispatchError) as ctx:
            dispatch.cmd_install(
                self.config,
                self.ledger_path,
                "T-001",
                test_command=["python3", "-c", "raise SystemExit(3)"],
            )
        self.assertIn("rolled back", str(ctx.exception))
        self.assertEqual((target / "app.txt").read_text(encoding="utf-8"), "old version\n")
        self.assertEqual(self._task("T-001").install_result["result"], "rolled_back")


if __name__ == "__main__":
    unittest.main()
