"""Unit and CLI integration tests for dispatch-lite.

Uses fresh temporary directories per test and never deletes existing files or folders.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from typing import Any, Dict, List, Optional

TOOL_DIR = Path(__file__).resolve().parent.parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

import dispatch  # noqa: E402


class DispatchLiteTestCase(unittest.TestCase):
    """Comprehensive tests covering criteria, quota picking, state machine, review isolation, and append-only ledger."""

    def setUp(self) -> None:
        self.run_dir = Path(tempfile.mkdtemp(prefix="dispatch-lite-test-"))
        self.quotas_dir = self.run_dir / "quotas"
        self.quotas_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.run_dir / "tasks.jsonl"
        self.config_path = self.run_dir / "config.json"

    def _write_quota(self, filename: str, payload: Any) -> Path:
        path = self.quotas_dir / filename
        if isinstance(payload, str):
            path.write_text(payload, encoding="utf-8")
        else:
            path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def _write_config(
        self,
        pools: List[Dict[str, Any]],
        default_stop_line: float = 20.0,
        default_max_attempts: int = 2,
    ) -> dispatch.AppConfig:
        cfg = {
            "ledger_path": str(self.ledger_path),
            "default_stop_line": default_stop_line,
            "default_max_attempts": default_max_attempts,
            "pools": pools,
        }
        self.config_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        return dispatch.load_config(self.config_path)

    def _make_standard_config(
        self,
        alpha_main_pct: Optional[float] = 75.0,
        alpha_backup_pct: Optional[float] = 95.0,
        beta_main_pct: Optional[float] = 55.0,
        gamma_main_pct: Optional[float] = 15.0,
    ) -> dispatch.AppConfig:
        if alpha_main_pct is not None:
            self._write_quota("alpha-main.json", {"remaining_pct": alpha_main_pct})
        if alpha_backup_pct is not None:
            self._write_quota("alpha-backup.json", {"remaining_pct": alpha_backup_pct})
        if beta_main_pct is not None:
            self._write_quota("beta-main.json", {"remaining": beta_main_pct, "limit": 100})
        if gamma_main_pct is not None:
            self._write_quota("gamma-main.json", {"remaining_pct": gamma_main_pct})

        worker_cmd = [
            sys.executable,
            "-B",
            str(TOOL_DIR / "fake_worker.py"),
            "--pool",
            "{pool_id}",
            "--task-id",
            "{task_id}",
            "--title",
            "{title}",
            "--attempt",
            "{attempt}",
            "--out-dir",
            "{work_dir}",
        ]
        reviewer_cmd = [
            sys.executable,
            "-B",
            str(TOOL_DIR / "fake_reviewer.py"),
            "--pool",
            "{pool_id}",
            "--task-id",
            "{task_id}",
            "--artifact",
            "{artifact_path}",
            "--raw-output",
            "{raw_output_path}",
            "--attempt",
            "{attempt}",
        ]
        pools = [
            {
                "id": "alpha-main",
                "family": "family-a",
                "quota_file": str(self.quotas_dir / "alpha-main.json"),
                "stop_line": 20.0,
                "priority": 1,
                "worker_command": worker_cmd,
                "reviewer_command": reviewer_cmd,
            },
            {
                "id": "alpha-backup",
                "family": "family-a",
                "quota_file": str(self.quotas_dir / "alpha-backup.json"),
                "stop_line": 20.0,
                "priority": 2,
                "worker_command": worker_cmd,
                "reviewer_command": reviewer_cmd,
            },
            {
                "id": "beta-main",
                "family": "family-b",
                "quota_file": str(self.quotas_dir / "beta-main.json"),
                "stop_line": 20.0,
                "priority": 1,
                "worker_command": worker_cmd,
                "reviewer_command": reviewer_cmd,
            },
            {
                "id": "gamma-main",
                "family": "family-c",
                "quota_file": str(self.quotas_dir / "gamma-main.json"),
                "stop_line": 20.0,
                "priority": 1,
                "worker_command": worker_cmd,
                "reviewer_command": reviewer_cmd,
            },
            {
                "id": "delta-missing",
                "family": "family-d",
                "quota_file": str(self.quotas_dir / "delta-missing.json"),
                "stop_line": 20.0,
                "priority": 1,
                "worker_command": worker_cmd,
                "reviewer_command": reviewer_cmd,
            },
        ]
        return self._write_config(pools)

    def _make_deliverables(self, label: str = "a1") -> tuple[Path, Path]:
        art = self.run_dir / f"artifact-{label}.md"
        raw = self.run_dir / f"raw-{label}.txt"
        art.write_text(f"# Artifact {label}\ncompleted\n", encoding="utf-8")
        raw.write_text(f"raw output for {label}\nexit_code=0\n", encoding="utf-8")
        return art, raw

    # ---- Criteria validation ----

    def test_new_rejects_missing_and_vague_criteria(self) -> None:
        cfg = self._make_standard_config()
        bad_cases = [
            [],
            [""],
            ["   "],
            ["looks good"],
            ["TBD"],
            ["make it clean and great"],
            ["做好"],
            ["看着办"],
            ["把代码写得更优雅一点"],
        ]
        for bad in bad_cases:
            with self.subTest(criteria=bad):
                with self.assertRaises(dispatch.DispatchError):
                    dispatch.cmd_new(cfg, self.ledger_path, "Test task", bad)
        self.assertFalse(self.ledger_path.exists())

    def test_new_accepts_concrete_en_and_zh_criteria(self) -> None:
        cfg = self._make_standard_config()
        t1 = dispatch.cmd_new(
            cfg,
            self.ledger_path,
            "Build parser",
            ["All unit tests pass with exit code 0 and write summary.json."],
        )
        self.assertEqual(t1["task_id"], "T-001")
        self.assertEqual(t1["status"], "queued")

        t2 = dispatch.cmd_new(
            cfg,
            self.ledger_path,
            "生成汇总表",
            ["运行测试退出码为 0，并生成包含 3 个字段的 report.json 文件。"],
        )
        self.assertEqual(t2["task_id"], "T-002")
        self.assertEqual(t2["status"], "queued")

    # ---- Quota reading & picking ----

    def test_quota_unreadable_is_unknown_not_zero_and_not_full(self) -> None:
        # Missing file, malformed JSON, missing fields, out-of-range value
        self._write_quota("broken.json", "{not-json")
        self._write_quota("empty-obj.json", {"updated_at": "2026-12-01T00:00:00Z"})
        self._write_quota("out-of-range.json", {"remaining_pct": 120})
        cfg = self._write_config(
            [
                {
                    "id": "p-missing",
                    "family": "f1",
                    "quota_file": str(self.quotas_dir / "nope.json"),
                    "stop_line": 0.0,
                },
                {
                    "id": "p-broken",
                    "family": "f2",
                    "quota_file": str(self.quotas_dir / "broken.json"),
                    "stop_line": 0.0,
                },
                {
                    "id": "p-empty",
                    "family": "f3",
                    "quota_file": str(self.quotas_dir / "empty-obj.json"),
                    "stop_line": 0.0,
                },
                {
                    "id": "p-range",
                    "family": "f4",
                    "quota_file": str(self.quotas_dir / "out-of-range.json"),
                    "stop_line": 0.0,
                },
            ]
        )
        for pool in cfg.pools.values():
            reading = dispatch.read_quota(pool)
            self.assertEqual(reading.status, "unknown")
            self.assertIsNone(reading.remaining_pct)
            self.assertNotEqual(reading.remaining_pct, 0)
            self.assertNotEqual(reading.remaining_pct, 100)

        # Even with stop_line=0.0, unknown pools must NOT be picked.
        chosen, _ = dispatch.select_pool(cfg)
        self.assertIsNone(chosen)

    def test_pick_skips_below_stop_line_and_accepts_exact_boundary(self) -> None:
        self._write_quota("low.json", {"remaining_pct": 19.99})
        self._write_quota("exact.json", {"remaining_pct": 20.0})
        cfg = self._write_config(
            [
                {
                    "id": "p-low",
                    "family": "f1",
                    "quota_file": str(self.quotas_dir / "low.json"),
                    "stop_line": 20.0,
                },
                {
                    "id": "p-exact",
                    "family": "f2",
                    "quota_file": str(self.quotas_dir / "exact.json"),
                    "stop_line": 20.0,
                },
            ]
        )
        chosen, diagnostics = dispatch.select_pool(cfg)
        self.assertIsNotNone(chosen)
        assert chosen is not None
        self.assertEqual(chosen.pool_id, "p-exact")
        by_id = {d["pool_id"]: d for d in diagnostics}
        self.assertEqual(by_id["p-low"]["status"], "below_stop_line")
        self.assertEqual(by_id["p-exact"]["status"], "eligible")

    def test_pick_fails_when_all_below_stop_line_or_unknown(self) -> None:
        cfg = self._make_standard_config(
            alpha_main_pct=10.0,
            alpha_backup_pct=None,
            beta_main_pct=5.0,
            gamma_main_pct=19.0,
        )
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_pick(cfg, self.ledger_path)

    # ---- Delivery validation ----

    def test_deliver_requires_existing_nonempty_artifact_and_raw_output(self) -> None:
        cfg = self._make_standard_config()
        dispatch.cmd_new(
            cfg, self.ledger_path, "Deliver test", ["Test output file contains exit code 0."]
        )
        dispatch.cmd_start(cfg, self.ledger_path, "T-001", worker_id="alpha-main")

        art, raw = self._make_deliverables("valid")
        empty_raw = self.run_dir / "empty.txt"
        empty_raw.write_text("", encoding="utf-8")
        blank_raw = self.run_dir / "blank.txt"
        blank_raw.write_text("   \n\t\n", encoding="utf-8")

        # Missing artifact
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_deliver(self.ledger_path, "T-001", None, str(raw))
        # Missing raw_output
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_deliver(self.ledger_path, "T-001", str(art), None)
        # Non-existent artifact
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_deliver(
                self.ledger_path, "T-001", str(self.run_dir / "missing.md"), str(raw)
            )
        # Empty raw output
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_deliver(self.ledger_path, "T-001", str(art), str(empty_raw))
        # Whitespace-only raw output
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_deliver(self.ledger_path, "T-001", str(art), str(blank_raw))

        # Status must still be working after rejections
        self.assertEqual(dispatch.cmd_show(self.ledger_path, "T-001")["status"], "working")

        # Valid delivery transitions to review
        delivered = dispatch.cmd_deliver(self.ledger_path, "T-001", str(art), str(raw))
        self.assertEqual(delivered["status"], "review")
        self.assertIsNotNone(delivered["raw_output_sha256"])

    def test_start_rejects_below_stop_line_or_unknown_worker(self) -> None:
        cfg = self._make_standard_config()
        dispatch.cmd_new(
            cfg, self.ledger_path, "Quota guard on start", ["Exits with code 0 and writes log.txt."]
        )
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(cfg, self.ledger_path, "T-001", worker_id="gamma-main")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(cfg, self.ledger_path, "T-001", worker_id="delta-missing")
        self.assertEqual(dispatch.cmd_show(self.ledger_path, "T-001")["status"], "queued")

    def test_deliver_accepts_nonempty_dir_and_rejects_empty_dir(self) -> None:
        cfg = self._make_standard_config()
        dispatch.cmd_new(
            cfg, self.ledger_path, "Dir artifact", ["Directory contains output.txt and exits 0."]
        )
        dispatch.cmd_start(cfg, self.ledger_path, "T-001", worker_id="alpha-main")
        _, raw = self._make_deliverables("dirtest")

        empty_dir = self.run_dir / "empty-artifact-dir"
        empty_dir.mkdir()
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_deliver(self.ledger_path, "T-001", str(empty_dir), str(raw))

        full_dir = self.run_dir / "full-artifact-dir"
        full_dir.mkdir()
        (full_dir / "output.txt").write_text("done\n", encoding="utf-8")
        delivered = dispatch.cmd_deliver(self.ledger_path, "T-001", str(full_dir), str(raw))
        self.assertEqual(delivered["status"], "review")

    # ---- Independent review & family isolation ----

    def test_review_pick_never_picks_same_model_family(self) -> None:
        # alpha-main (family-a, 75%) does work; alpha-backup (family-a, 95%) has higher quota
        # than beta-main (family-b, 55%), yet review-pick MUST exclude alpha-backup too.
        cfg = self._make_standard_config(
            alpha_main_pct=75.0, alpha_backup_pct=95.0, beta_main_pct=55.0, gamma_main_pct=15.0
        )
        dispatch.cmd_new(
            cfg, self.ledger_path, "Isolation test", ["Produces report.json and exits 0."]
        )
        dispatch.cmd_start(cfg, self.ledger_path, "T-001", worker_id="alpha-main")
        art, raw = self._make_deliverables("iso")
        dispatch.cmd_deliver(self.ledger_path, "T-001", str(art), str(raw))

        rpick = dispatch.cmd_review_pick(cfg, self.ledger_path, "T-001")
        self.assertEqual(rpick["selected"]["pool_id"], "beta-main")
        self.assertEqual(rpick["selected"]["family"], "family-b")

        by_id = {c["pool_id"]: c for c in rpick["candidates"]}
        self.assertEqual(by_id["alpha-main"]["status"], "excluded_same_family")
        self.assertEqual(by_id["alpha-backup"]["status"], "excluded_same_family")

        # Direct verdict override using same-family pool must also be rejected.
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_verdict(
                cfg,
                self.ledger_path,
                "T-001",
                verdict_result="pass",
                note="Attempting same-family self-review",
                reviewer_id="alpha-backup",
            )

    def test_review_pick_fails_if_only_same_family_is_eligible(self) -> None:
        cfg = self._make_standard_config(
            alpha_main_pct=80.0, alpha_backup_pct=90.0, beta_main_pct=10.0, gamma_main_pct=5.0
        )
        dispatch.cmd_new(
            cfg, self.ledger_path, "No reviewer test", ["Output file exists with exit code 0."]
        )
        dispatch.cmd_start(cfg, self.ledger_path, "T-001", worker_id="alpha-main")
        art, raw = self._make_deliverables("norev")
        dispatch.cmd_deliver(self.ledger_path, "T-001", str(art), str(raw))

        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_review_pick(cfg, self.ledger_path, "T-001")

    # ---- Verdict outcomes & state machine ----

    def test_verdict_fail_retries_then_stops_at_max_attempts(self) -> None:
        cfg = self._make_standard_config()
        dispatch.cmd_new(
            cfg,
            self.ledger_path,
            "Retry task",
            ["Parser outputs valid JSON and passes 5 tests."],
            max_attempts=2,
        )

        # Attempt 1 -> fail -> queued
        dispatch.cmd_start(cfg, self.ledger_path, "T-001", worker_id="alpha-main")
        art1, raw1 = self._make_deliverables("r1")
        dispatch.cmd_deliver(self.ledger_path, "T-001", str(art1), str(raw1))
        dispatch.cmd_review_pick(cfg, self.ledger_path, "T-001")
        v1 = dispatch.cmd_verdict(
            cfg, self.ledger_path, "T-001", "fail", "Missing test case #4."
        )
        self.assertEqual(v1["status"], "queued")
        self.assertEqual(v1["fail_count"], 1)

        # Attempt 2 -> fail -> stopped
        dispatch.cmd_start(cfg, self.ledger_path, "T-001", worker_id="alpha-main")
        art2, raw2 = self._make_deliverables("r2")
        dispatch.cmd_deliver(self.ledger_path, "T-001", str(art2), str(raw2))
        dispatch.cmd_review_pick(cfg, self.ledger_path, "T-001")
        v2 = dispatch.cmd_verdict(
            cfg, self.ledger_path, "T-001", "fail", "Still failing test case #4."
        )
        self.assertEqual(v2["status"], "stopped")
        self.assertEqual(v2["fail_count"], 2)
        self.assertIn("human", v2["stop_reason"].lower())

        # Cannot restart once stopped
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(cfg, self.ledger_path, "T-001", worker_id="alpha-main")

    def test_verdict_unclear_stops_for_human(self) -> None:
        cfg = self._make_standard_config()
        dispatch.cmd_new(
            cfg, self.ledger_path, "Unclear task", ["Report contains 3 verified metrics."]
        )
        dispatch.cmd_start(cfg, self.ledger_path, "T-001", worker_id="alpha-main")
        art, raw = self._make_deliverables("unclear")
        dispatch.cmd_deliver(self.ledger_path, "T-001", str(art), str(raw))
        dispatch.cmd_review_pick(cfg, self.ledger_path, "T-001")
        v = dispatch.cmd_verdict(
            cfg, self.ledger_path, "T-001", "unclear", "Metric #2 is ambiguous."
        )
        self.assertEqual(v["status"], "stopped")
        self.assertIn("unclear", v["stop_reason"].lower())

    def test_illegal_state_transitions_rejected(self) -> None:
        cfg = self._make_standard_config()
        dispatch.cmd_new(
            cfg, self.ledger_path, "FSM task", ["Script exits with code 0 and prints JSON."]
        )
        art, raw = self._make_deliverables("fsm")

        # queued -> deliver (illegal)
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_deliver(self.ledger_path, "T-001", str(art), str(raw))
        # queued -> review-pick (illegal)
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_review_pick(cfg, self.ledger_path, "T-001")
        # queued -> verdict (illegal)
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_verdict(
                cfg, self.ledger_path, "T-001", "pass", "Premature", reviewer_id="beta-main"
            )

        # working -> start (illegal) and working -> verdict (illegal)
        dispatch.cmd_start(cfg, self.ledger_path, "T-001", worker_id="alpha-main")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(cfg, self.ledger_path, "T-001", worker_id="beta-main")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_verdict(
                cfg, self.ledger_path, "T-001", "pass", "No delivery yet", reviewer_id="beta-main"
            )

        # review -> start (illegal) and review -> deliver (illegal)
        dispatch.cmd_deliver(self.ledger_path, "T-001", str(art), str(raw))
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(cfg, self.ledger_path, "T-001", worker_id="beta-main")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_deliver(self.ledger_path, "T-001", str(art), str(raw))

        # done -> any transition (illegal)
        dispatch.cmd_review_pick(cfg, self.ledger_path, "T-001")
        dispatch.cmd_verdict(cfg, self.ledger_path, "T-001", "pass", "All checks passed.")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_start(cfg, self.ledger_path, "T-001", worker_id="beta-main")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.cmd_verdict(cfg, self.ledger_path, "T-001", "fail", "Too late.")

    # ---- Append-only ledger invariant ----

    def test_ledger_is_strictly_append_only(self) -> None:
        cfg = self._make_standard_config()
        art, raw = self._make_deliverables("append")

        snapshots: List[bytes] = []

        def snap() -> None:
            current = self.ledger_path.read_bytes()
            if snapshots:
                prev = snapshots[-1]
                self.assertTrue(
                    current.startswith(prev),
                    "Ledger bytes were mutated instead of strictly appended.",
                )
                self.assertGreater(len(current), len(prev))
            snapshots.append(current)

        dispatch.cmd_new(
            cfg, self.ledger_path, "Append test", ["Ledger grows monotonically with exit code 0."]
        )
        snap()
        dispatch.cmd_pick(cfg, self.ledger_path, task_id="T-001")
        snap()
        dispatch.cmd_start(cfg, self.ledger_path, "T-001")
        snap()
        dispatch.cmd_deliver(self.ledger_path, "T-001", str(art), str(raw))
        snap()
        dispatch.cmd_review_pick(cfg, self.ledger_path, "T-001")
        snap()
        dispatch.cmd_verdict(cfg, self.ledger_path, "T-001", "pass", "Verified append-only log.")
        snap()

        shown = dispatch.cmd_show(self.ledger_path, "T-001")
        # The six lifecycle events remain, in order; routing decisions, cheap
        # checks, and the evidence pack append their own events alongside.
        lifecycle = [
            ev["event"]
            for ev in shown["history"]
            if ev["event"]
            in {
                "task_created",
                "worker_picked",
                "task_started",
                "task_delivered",
                "reviewer_picked",
                "verdict_recorded",
            }
        ]
        self.assertEqual(
            lifecycle,
            [
                "task_created",
                "worker_picked",
                "task_started",
                "task_delivered",
                "reviewer_picked",
                "verdict_recorded",
            ],
        )
        self.assertGreaterEqual(len(shown["history"]), 6)

    # ---- Security & credential guard ----

    def test_config_rejects_secret_keys_and_env_is_sanitized(self) -> None:
        bad_cfg = self.run_dir / "bad_config.json"
        bad_cfg.write_text(
            json.dumps(
                {
                    "pools": [
                        {
                            "id": "p1",
                            "family": "f1",
                            "quota_file": "quotas/p1.json",
                            "api_key": "should-never-be-allowed",
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        with self.assertRaises(dispatch.DispatchError):
            dispatch.load_config(bad_cfg)

        old_val = os.environ.get("TEST_DUMMY_API_KEY")
        os.environ["TEST_DUMMY_API_KEY"] = "secret-value"
        try:
            safe_env = dispatch.build_safe_env()
            self.assertNotIn("TEST_DUMMY_API_KEY", safe_env)
        finally:
            if old_val is None:
                os.environ.pop("TEST_DUMMY_API_KEY", None)
            else:
                os.environ["TEST_DUMMY_API_KEY"] = old_val

    # ---- CLI end-to-end with fake adapters ----

    def test_cli_end_to_end_with_fake_adapters(self) -> None:
        self._make_standard_config()
        base = [
            sys.executable,
            "-B",
            str(TOOL_DIR / "dispatch.py"),
            "--config",
            str(self.config_path),
            "--ledger",
            str(self.ledger_path),
        ]

        def run(args: List[str]) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                base + args,
                cwd=str(TOOL_DIR),
                capture_output=True,
                text=True,
                check=False,
            )

        p_new = run(
            [
                "new",
                "--title",
                "CLI E2E task",
                "--criteria",
                "CLI workflow exits with code 0 and ends in done status.",
                "--json",
            ]
        )
        self.assertEqual(p_new.returncode, 0, p_new.stderr)
        tid = json.loads(p_new.stdout)["task_id"]

        p_pick = run(["pick", "--task", tid, "--json"])
        self.assertEqual(p_pick.returncode, 0, p_pick.stderr)
        self.assertEqual(json.loads(p_pick.stdout)["selected"]["pool_id"], "alpha-backup")

        p_start = run(
            [
                "start",
                tid,
                "--run-adapter",
                "--work-dir",
                str(self.run_dir / "cli-work"),
                "--json",
            ]
        )
        self.assertEqual(p_start.returncode, 0, p_start.stderr)
        a_out = json.loads(p_start.stdout)["adapter_output"]

        p_del = run(
            [
                "deliver",
                tid,
                "--artifact",
                a_out["artifact_path"],
                "--raw-output",
                a_out["raw_output_path"],
                "--json",
            ]
        )
        self.assertEqual(p_del.returncode, 0, p_del.stderr)
        self.assertEqual(json.loads(p_del.stdout)["status"], "review")

        p_rpick = run(["review-pick", tid, "--run-adapter", "--json"])
        self.assertEqual(p_rpick.returncode, 0, p_rpick.stderr)
        rpick_json = json.loads(p_rpick.stdout)
        self.assertEqual(rpick_json["selected"]["family"], "family-b")
        rev_out = rpick_json["adapter_output"]

        p_ver = run(
            ["verdict", tid, "--result", rev_out["verdict"], "--note", rev_out["note"], "--json"]
        )
        self.assertEqual(p_ver.returncode, 0, p_ver.stderr)
        self.assertEqual(json.loads(p_ver.stdout)["status"], "done")

        p_list = run(["list", "--status", "done", "--json"])
        self.assertEqual(p_list.returncode, 0, p_list.stderr)
        rows = json.loads(p_list.stdout)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["task_id"], tid)

        p_show = run(["show", tid, "--json"])
        self.assertEqual(p_show.returncode, 0, p_show.stderr)
        self.assertEqual(json.loads(p_show.stdout)["status"], "done")


if __name__ == "__main__":
    unittest.main()
