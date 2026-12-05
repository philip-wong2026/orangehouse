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
                "worker_command": worker_cmd(),
                "reviewer_command": reviewer_cmd("pass"),
            },
            {
                "id": "alpha-backup",
                "family": "family-a",
                "quota_file": str(quotas_dir / "alpha-backup.json"),
                "stop_line": 20.0,
                "priority": 2,
                "worker_command": worker_cmd(),
                "reviewer_command": reviewer_cmd("pass"),
            },
            {
                "id": "beta-main",
                "family": "family-b",
                "quota_file": str(quotas_dir / "beta-main.json"),
                "stop_line": 20.0,
                "priority": 1,
                "worker_command": worker_cmd(),
                "reviewer_command": reviewer_cmd("pass"),
            },
            {
                "id": "gamma-main",
                "family": "family-c",
                "quota_file": str(quotas_dir / "gamma-main.json"),
                "stop_line": 20.0,
                "priority": 1,
                "worker_command": worker_cmd(),
                "reviewer_command": reviewer_cmd("pass"),
            },
            {
                "id": "delta-unknown",
                "family": "family-d",
                "quota_file": str(quotas_dir / "delta-unknown.json"),
                "stop_line": 20.0,
                "priority": 1,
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

    # 14. List tasks and show append-only ledger count
    section("14. Task list and append-only ledger summary")
    rc, out, err = run_cli(base + ["list"])
    assert rc == 0, err
    print(out)
    line_count = len(ledger_path.read_text(encoding="utf-8").splitlines())
    print(f"Append-only ledger file: {ledger_path} ({line_count} events)")
    print("\nDemo completed successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
