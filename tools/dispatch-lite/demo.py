#!/usr/bin/env python3
"""End-to-end offline demo for dispatch-lite.

Uses a fresh temporary directory per run and never deletes existing files or folders.
Exercises:
  1. Rejecting vague acceptance criteria vs creating a valid task.
  2. Picking a worker by quota (unknown != 0 and != 100; below stop line skipped).
  3. Starting with the fake worker adapter, rejecting incomplete delivery, then delivering.
  4. Independent review-pick excluding the entire worker model family, then verdict pass -> done.
  5. Retry-on-fail loop and stopping for human decision when max attempts is reached.
  6. Rejecting illegal state transitions and verifying the append-only ledger.
  7. Four-step routing with capability reroute, evidence pack, verification stamp.
  8. Installer queue: unreviewed refusal, backup, formal-position test.
  9. Gate observation scoreboard.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Tuple

HERE = Path(__file__).resolve().parent
DISPATCH = HERE / "dispatch.py"
FAKE_WORKER = HERE / "fake_worker.py"
FAKE_REVIEWER = HERE / "fake_reviewer.py"


def run_cli(args: List[str]) -> Tuple[int, str, str]:
    proc = subprocess.run(
        [sys.executable, "-B", str(DISPATCH)] + args,
        cwd=str(HERE),
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def write_demo_setup(run_dir: Path) -> Tuple[Path, Path]:
    quotas_dir = run_dir / "quotas"
    quotas_dir.mkdir(parents=True, exist_ok=True)

    # alpha-main (family-a): 80% remaining (eligible)
    (quotas_dir / "alpha-main.json").write_text(
        json.dumps({"remaining_pct": 80.0, "updated_at": "2026-12-01T10:00:00Z"}),
        encoding="utf-8",
    )
    # alpha-backup (family-a): 95% remaining (highest overall, same family as alpha-main)
    (quotas_dir / "alpha-backup.json").write_text(
        json.dumps({"remaining_pct": 95.0, "updated_at": "2026-12-01T10:00:00Z"}),
        encoding="utf-8",
    )
    # beta-main (family-b): 60% remaining (different family, eligible for independent review)
    (quotas_dir / "beta-main.json").write_text(
        json.dumps({"remaining": 60, "limit": 100, "updated_at": "2026-12-01T10:00:00Z"}),
        encoding="utf-8",
    )
    # gamma-main (family-c): 12% remaining (below 20% stop line -> never dispatched)
    (quotas_dir / "gamma-main.json").write_text(
        json.dumps({"remaining_pct": 12.0, "updated_at": "2026-12-01T10:00:00Z"}),
        encoding="utf-8",
    )
    # delta-unknown (family-d): quota file intentionally missing -> unknown (not 0, not 100)

    ledger_path = run_dir / "tasks.jsonl"
    config_path = run_dir / "config.json"

    def worker_cmd() -> List[str]:
        return [
            sys.executable,
            "-B",
            str(FAKE_WORKER),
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

    def reviewer_cmd(fixed_verdict: str = "pass") -> List[str]:
        return [
            sys.executable,
            "-B",
            str(FAKE_REVIEWER),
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
            "--fixed-verdict",
            fixed_verdict,
            "--evidence-pack",
            "{evidence_pack_path}",
        ]

    (quotas_dir / "text-main.json").write_text(
        json.dumps({"remaining_pct": 90.0, "updated_at": "2026-12-05T00:00:00Z"}),
        encoding="utf-8",
    )

    config = {
        "ledger_path": str(ledger_path),
        "default_stop_line": 20.0,
        "default_max_attempts": 2,
        "sandbox": {
            "allowed_write_roots": [str(run_dir)],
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
                "quota_file": str(quotas_dir / "alpha-main.json"),
                "stop_line": 20.0,
                "priority": 1,
                "capabilities": ["text", "code", "local", "install"],
                "worker_command": worker_cmd(),
                "reviewer_command": reviewer_cmd("pass"),
            },
            {
                "id": "alpha-backup",
                "family": "family-a",
                "quota_file": str(quotas_dir / "alpha-backup.json"),
                "stop_line": 20.0,
                "priority": 2,
                "capabilities": ["text", "code", "local", "install"],
                "worker_command": worker_cmd(),
                "reviewer_command": reviewer_cmd("pass"),
            },
            {
                "id": "beta-main",
                "family": "family-b",
                "quota_file": str(quotas_dir / "beta-main.json"),
                "stop_line": 20.0,
                "priority": 1,
                "capabilities": ["text", "code", "local", "install"],
                "worker_command": worker_cmd(),
                "reviewer_command": reviewer_cmd("pass"),
            },
            {
                "id": "gamma-main",
                "family": "family-c",
                "quota_file": str(quotas_dir / "gamma-main.json"),
                "stop_line": 20.0,
                "priority": 1,
                "capabilities": ["text", "code", "local", "install"],
                "worker_command": worker_cmd(),
                "reviewer_command": reviewer_cmd("pass"),
            },
            {
                "id": "delta-unknown",
                "family": "family-d",
                "quota_file": str(quotas_dir / "delta-unknown.json"),
                "stop_line": 20.0,
                "priority": 1,
                "capabilities": ["text", "code", "local", "install"],
                "worker_command": worker_cmd(),
                "reviewer_command": reviewer_cmd("pass"),
            },
            {
                "id": "text-main",
                "family": "family-e",
                "quota_file": str(quotas_dir / "text-main.json"),
                "stop_line": 20.0,
                "priority": 1,
                "text_only": True,
                "capabilities": ["text"],
                "worker_command": worker_cmd(),
                "reviewer_command": reviewer_cmd("pass"),
            },
        ],
    }
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return config_path, ledger_path


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def main() -> int:
    run_dir = Path(tempfile.mkdtemp(prefix="dispatch-lite-demo-"))
    config_path, ledger_path = write_demo_setup(run_dir)
    base = ["--config", str(config_path), "--ledger", str(ledger_path)]

    print(f"Demo workspace (fresh temp dir): {run_dir}")

    # 1. Reject vague criteria
    section("1. Reject vague acceptance criteria")
    rc, _, err = run_cli(base + ["new", "--title", "Write report", "--criteria", "looks good"])
    print(f"Exit code: {rc}")
    print(err)
    assert rc != 0

    # 2. Create task T-001 with verifiable criteria
    section("2. Create task T-001 with concrete criteria")
    rc, out, err = run_cli(
        base
        + [
            "new",
            "--title",
            "Generate quota summary report",
            "--criteria",
            "Output file contains all 4 pool statuses and exits with code 0.",
        ]
    )
    assert rc == 0, err
    print(out)

    # 3. Pick worker by remaining quota
    section("3. Pick worker by quota (skipping below-stop-line and unknown)")
    rc, out, err = run_cli(base + ["pick", "--task", "T-001"])
    assert rc == 0, err
    print(out)

    # 4. Start task and invoke fake_worker adapter
    section("4. Start T-001 (queued -> working) with fake_worker adapter")
    work_dir_1 = run_dir / "work-T-001-a1"
    rc, out, err = run_cli(
        base + ["start", "T-001", "--run-adapter", "--work-dir", str(work_dir_1), "--json"]
    )
    assert rc == 0, err
    start_data: Dict[str, Any] = json.loads(out)
    adapter_out = start_data["adapter_output"]
    print(
        f"Started T-001 on {start_data['task']['worker_id']} "
        f"(family={start_data['task']['worker_family']}, status={start_data['task']['status']})"
    )
    print(f"Adapter artifact:   {adapter_out['artifact_path']}")
    print(f"Adapter raw output: {adapter_out['raw_output_path']}")

    # 5. Reject delivery without raw output file, then deliver properly
    section("5. Deliver T-001 (reject missing raw output, then accept valid delivery)")
    rc, _, err = run_cli(
        base + ["deliver", "T-001", "--artifact", adapter_out["artifact_path"]]
    )
    print(f"Missing raw-output exit code: {rc} | {err}")
    assert rc != 0

    rc, out, err = run_cli(
        base
        + [
            "deliver",
            "T-001",
            "--artifact",
            adapter_out["artifact_path"],
            "--raw-output",
            adapter_out["raw_output_path"],
            "--summary",
            adapter_out["summary"],
        ]
    )
    assert rc == 0, err
    print(out)

    # 6. Pick independent reviewer (entire worker family-a excluded) and run fake_reviewer
    section("6. Independent review-pick (family-a excluded) + fake_reviewer adapter")
    rc, out, err = run_cli(base + ["review-pick", "T-001", "--run-adapter", "--json"])
    assert rc == 0, err
    rpick_data = json.loads(out)
    reviewer_sel = rpick_data["selected"]
    review_adapter = rpick_data["adapter_output"]
    print(
        f"Selected reviewer: {reviewer_sel['pool_id']} (family={reviewer_sel['family']}, "
        f"excluded={rpick_data['excluded_worker_family']})"
    )
    print(
        f"Reviewer adapter output: verdict={review_adapter['verdict']} | {review_adapter['note']}"
    )

    # 7. Record pass verdict -> done
    section("7. Record pass verdict (review -> done)")
    rc, out, err = run_cli(
        base
        + [
            "verdict",
            "T-001",
            "--result",
            review_adapter["verdict"],
            "--note",
            review_adapter["note"],
        ]
    )
    assert rc == 0, err
    print(out)

    # 8. Retry-on-fail and stop-for-human when max attempts reached (T-002)
    section("8. Retry on fail, then stop for human at max_attempts=2 (T-002)")
    rc, _, err = run_cli(
        base
        + [
            "new",
            "--title",
            "Verify edge-case parser output",
            "--criteria",
            "All parser unit tests pass with exit code 0 and produce report.json.",
            "--max-attempts",
            "2",
        ]
    )
    assert rc == 0, err

    for attempt_num in (1, 2):
        rc, _, err = run_cli(base + ["pick", "--task", "T-002"])
        assert rc == 0, err
        wdir = run_dir / f"work-T-002-a{attempt_num}"
        rc, out, err = run_cli(
            base + ["start", "T-002", "--run-adapter", "--work-dir", str(wdir), "--json"]
        )
        assert rc == 0, err
        a_out = json.loads(out)["adapter_output"]
        rc, _, err = run_cli(
            base
            + [
                "deliver",
                "T-002",
                "--artifact",
                a_out["artifact_path"],
                "--raw-output",
                a_out["raw_output_path"],
            ]
        )
        assert rc == 0, err
        rc, _, err = run_cli(base + ["review-pick", "T-002"])
        assert rc == 0, err
        rc, out, err = run_cli(
            base
            + [
                "verdict",
                "T-002",
                "--result",
                "fail",
                "--note",
                f"Attempt {attempt_num} failed validation check on report.json schema.",
                "--json",
            ]
        )
        assert rc == 0, err
        vdata = json.loads(out)
        print(
            f"Attempt {attempt_num} fail verdict -> status={vdata['status']} "
            f"(fails={vdata['fail_count']}/{vdata['max_attempts']})"
        )
        if vdata.get("stop_reason"):
            print(f"Stop reason: {vdata['stop_reason']}")

    # 9. Illegal state transition rejected
    section("9. Reject illegal transition (start on done task)")
    rc, _, err = run_cli(base + ["start", "T-001", "--worker", "beta-main"])
    print(f"Exit code: {rc} | {err}")
    assert rc != 0

    # 11. Precheck red flag blocks start (forbidden read path)
    section("11. Precheck red flag blocks start (T-003 reads a forbidden path)")
    rc, out, err = run_cli(
        base
        + [
            "new",
            "--title",
            "Summarize a secret file",
            "--criteria",
            "Summary file summary.md exists and contains 3 lines.",
            "--description",
            "读取 secrets/key.txt 并汇总到 summary.md 文件",
            "--read-file",
            "secrets/key.txt",
        ]
    )
    assert rc == 0, err
    print(out)
    rc, _, err = run_cli(base + ["start", "T-003", "--worker", "alpha-main"])
    print(f"Start exit code: {rc} | {err}")
    assert rc != 0

    # 12. Strong-matter gate stops the task; approve resume lets it run
    section("12. Strong-matter gate + approve resume (T-004)")
    rc, out, err = run_cli(
        base
        + [
            "new",
            "--title",
            "Buy a test domain",
            "--criteria",
            "Conclusion file conclusion.md exists and states the price in USD.",
            "--description",
            "花钱购买一个测试域名，并把结论写入 conclusion.md 文件",
        ]
    )
    assert rc == 0, err
    print(out)
    rc, _, err = run_cli(base + ["start", "T-004", "--worker", "alpha-main"])
    print(f"Start exit code: {rc} | {err}")
    assert rc != 0
    rc, out, err = run_cli(base + ["approve", "T-004", "--action", "resume"])
    assert rc == 0, err
    print(out)
    work_dir_4 = run_dir / "work-T-004-a1"
    rc, out, err = run_cli(
        base + ["start", "T-004", "--worker", "alpha-main", "--run-adapter", "--work-dir", str(work_dir_4), "--json"]
    )
    assert rc == 0, err
    a4_out = json.loads(out)["adapter_output"]
    print(f"T-004 started after approval; adapter artifact: {a4_out['artifact_path']}")
    rc, _, err = run_cli(
        base
        + [
            "deliver",
            "T-004",
            "--artifact",
            a4_out["artifact_path"],
            "--raw-output",
            a4_out["raw_output_path"],
        ]
    )
    assert rc == 0, err
    rc, _, err = run_cli(base + ["review-pick", "T-004"])
    assert rc == 0, err
    rc, out, err = run_cli(
        base
        + [
            "verdict",
            "T-004",
            "--result",
            "pass",
            "--note",
            "Conclusion file verified against the criteria.",
        ]
    )
    assert rc == 0, err
    print(out)

    # 13. Negated strong words do not trigger the gate; patrol reports T-002
    section("13. Negation is not strong matter (T-005) + patrol diagnosis")
    rc, _, err = run_cli(
        base
        + [
            "new",
            "--title",
            "Local report only",
            "--criteria",
            "Report file local.md exists and contains 2 lines.",
            "--description",
            "不花钱、不登录，只生成本地 local.md 文件",
        ]
    )
    assert rc == 0, err
    rc, out, err = run_cli(base + ["start", "T-005", "--worker", "alpha-main"])
    assert rc == 0, err
    print(out)
    rc, out, err = run_cli(base + ["patrol"])
    assert rc == 0, err
    print(out)

    # 14. Four-step routing, evidence pack, and verification stamp
    section("14. Routing decision, evidence pack, verification stamp (T-006)")
    rc, out, err = run_cli(
        base
        + [
            "new",
            "--title",
            "Record simulator run",
            "--criteria",
            "Report file sim.md exists and contains 2 lines.",
            "--description",
            "跑模拟器录屏并把结论写入 sim.md 文件",
            "--worker",
            "text-main",
            "--json",
        ]
    )
    assert rc == 0, err
    rc, out, err = run_cli(base + ["pick", "--task", "T-006", "--json"])
    assert rc == 0, err
    pick_data = json.loads(out)
    decision = pick_data["routing_decision"]
    print(f"Picked: {pick_data['selected']['pool_id']} (text-main rerouted by capability gate)")
    print(f"Routing steps: quota={decision['quota']['eligible_pools']} "
          f"strong_hit={decision['strong']['hit']} "
          f"required={decision['capability']['required']} "
          f"reroute={decision['allocation']['reroute']}")
    work_dir_6 = run_dir / "work-T-006-a1"
    rc, out, err = run_cli(
        base + ["start", "T-006", "--run-adapter", "--work-dir", str(work_dir_6), "--json"]
    )
    assert rc == 0, err
    a6_out = json.loads(out)["adapter_output"]
    rc, _, err = run_cli(
        base
        + [
            "deliver",
            "T-006",
            "--artifact",
            a6_out["artifact_path"],
            "--raw-output",
            a6_out["raw_output_path"],
        ]
    )
    assert rc == 0, err
    rc, out, err = run_cli(base + ["review-pick", "T-006", "--json"])
    assert rc == 0, err
    pack_path = json.loads(out)["evidence_pack_path"]
    pack = json.loads(Path(pack_path).read_text(encoding="utf-8"))
    print(f"Evidence pack: {pack_path} ({len(pack['history'])} history events)")
    rc, out, err = run_cli(
        base
        + [
            "verdict",
            "T-006",
            "--result",
            "pass",
            "--note",
            "Simulator report verified against evidence pack.",
            "--json",
        ]
    )
    assert rc == 0, err
    stamp = json.loads(out)["verification_stamp"]
    print(f"Verification stamp: by={stamp['verified_by']} tier={stamp['tier']} "
          f"not_verified={stamp['not_verified']}")

    # 15. Installer queue: reviewed files placed with backup + formal test
    section("15. Installer queue (T-007)")
    staging = run_dir / "staging"
    target = run_dir / "target"
    staging.mkdir(parents=True)
    target.mkdir(parents=True)
    (staging / "app.txt").write_text("new version\n", encoding="utf-8")
    (target / "app.txt").write_text("old version\n", encoding="utf-8")
    rc, _, err = run_cli(
        base
        + [
            "new",
            "--title",
            "Install app update",
            "--criteria",
            "Target file app.txt contains the new version text.",
            "--description",
            "把暂存目录的文件装到目标目录并跑正式位测试",
            "--kind",
            "install",
            "--install-from",
            str(staging),
            "--install-to",
            str(target),
        ]
    )
    assert rc == 0, err
    rc, _, err = run_cli(base + ["install", "T-007"])
    assert rc != 0  # unreviewed: installer refuses
    print(f"Unreviewed install refused: {err}")
    work_dir_7 = run_dir / "work-T-007-a1"
    rc, out, err = run_cli(
        base + ["start", "T-007", "--worker", "alpha-main", "--run-adapter", "--work-dir", str(work_dir_7), "--json"]
    )
    assert rc == 0, err
    a7_out = json.loads(out)["adapter_output"]
    rc, _, err = run_cli(
        base
        + [
            "deliver",
            "T-007",
            "--artifact",
            a7_out["artifact_path"],
            "--raw-output",
            a7_out["raw_output_path"],
        ]
    )
    assert rc == 0, err
    rc, _, err = run_cli(base + ["review-pick", "T-007"])
    assert rc == 0, err
    rc, _, err = run_cli(
        base
        + [
            "verdict",
            "T-007",
            "--result",
            "pass",
            "--note",
            "Install payload verified.",
        ]
    )
    assert rc == 0, err
    rc, out, err = run_cli(
        base
        + [
            "install",
            "T-007",
            "--test-command",
            "python3 -c \"assert open('app.txt').read().startswith('new')\"",
        ]
    )
    assert rc == 0, err
    print(out)
    print(f"Target now: {(target / 'app.txt').read_text(encoding='utf-8').strip()}")
    print(f"Backup kept: {[p.name for p in target.glob('app.txt.bak-*')]}")

    # 16. Gate observation scoreboard
    section("16. Gate report")
    rc, out, err = run_cli(base + ["gate-report"])
    assert rc == 0, err
    print(out)

    # 17. List tasks and show append-only ledger count
    section("17. Task list and append-only ledger summary")
    rc, out, err = run_cli(base + ["list"])
    assert rc == 0, err
    print(out)
    line_count = len(ledger_path.read_text(encoding="utf-8").splitlines())
    print(f"Append-only ledger file: {ledger_path} ({line_count} events)")
    print("\nDemo completed successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
