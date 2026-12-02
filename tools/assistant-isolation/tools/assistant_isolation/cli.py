"""Command-line interface for two-assistant isolation tooling."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.assistant_isolation.audit import audit_claude_settings, audit_isolation
from tools.assistant_isolation.conclusion import ConclusionViolationError, validate_conclusion
from tools.assistant_isolation.config import default_config_dict, load_config
from tools.assistant_isolation.handoff import read_response, submit_request, write_response


def _cmd_init_layout(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser().resolve()
    work_dirs = (
        root / "work",
        root / "config" / "claude-work",
        root / "sessions" / "work",
        root / "handoff" / "requests",
        root / "handoff" / "responses",
    )
    private_dirs = (
        root / "private",
        root / "config" / "claude-private",
        root / "sessions" / "private",
    )
    for d in work_dirs:
        d.mkdir(parents=True, exist_ok=True)
    for d in private_dirs:
        d.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            os.chmod(d, 0o700)

    config_path = root / "isolation-policy.json"
    cfg = default_config_dict(root=str(root))
    config_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Initialized isolated layout under {root}")
    print(f"Policy written to {config_path}")
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    report = audit_isolation(cfg, check_fs=args.check_fs)
    combined_findings = list(report.findings)

    if args.claude_settings:
        settings_report = audit_claude_settings(args.claude_settings)
        combined_findings.extend(settings_report.findings)

    error_count = sum(1 for f in combined_findings if f.severity == "error")
    warning_count = sum(1 for f in combined_findings if f.severity == "warning")
    passed = error_count == 0

    if args.json:
        payload = {
            "passed": passed,
            "error_count": error_count,
            "warning_count": warning_count,
            "findings": [
                {
                    "code": f.code,
                    "severity": f.severity,
                    "message": f.message,
                    "suggestion": f.suggestion,
                }
                for f in combined_findings
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if passed else "FAIL"
        print(f"Audit result: {status} ({error_count} errors, {warning_count} warnings)")
        for f in combined_findings:
            print(f"  [{f.severity.upper()}] {f.code}: {f.message}")
            print(f"    -> {f.suggestion}")
    return 0 if passed else 2


def _cmd_check_conclusion(args: argparse.Namespace) -> int:
    policy = load_config(args.config).conclusion_policy if args.config else None
    result = validate_conclusion(args.text, policy=policy)
    if args.json:
        print(
            json.dumps(
                {
                    "ok": result.ok,
                    "text": result.text,
                    "reasons": list(result.reasons),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        if result.ok:
            print(f"OK: {result.text}")
        else:
            print("REJECTED:")
            for r in result.reasons:
                print(f"  - {r}")
    return 0 if result.ok else 2


def _cmd_handoff_request(args: argparse.Namespace) -> int:
    path = submit_request(
        args.dir,
        request_id=args.id,
        topic=args.topic,
        question=args.question,
        requester=args.requester,
    )
    print(f"Request saved: {path}")
    return 0


def _cmd_handoff_respond(args: argparse.Namespace) -> int:
    policy = load_config(args.config).conclusion_policy if args.config else None
    try:
        path = write_response(
            args.dir,
            request_id=args.id,
            conclusion=args.conclusion,
            status=args.status,
            policy=policy,
            fail_closed=args.fail_closed,
        )
    except ConclusionViolationError as exc:
        print(f"REJECTED: {exc}", file=sys.stderr)
        return 2
    print(f"Response saved: {path}")
    return 0


def _cmd_handoff_read(args: argparse.Namespace) -> int:
    policy = load_config(args.config).conclusion_policy if args.config else None
    try:
        resp = read_response(args.dir, args.id, policy=policy)
    except ConclusionViolationError as exc:
        print(f"INVALID RESPONSE: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(resp.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"[{resp.status}] {resp.conclusion}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="assistant-isolation",
        description="Audit two-assistant isolation and enforce one-sentence private conclusions.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init-layout", help="Create isolated directories and a starter policy JSON.")
    p_init.add_argument("--root", required=True, help="Root workspace directory (e.g. ~/your-space).")
    p_init.set_defaults(func=_cmd_init_layout)

    p_audit = sub.add_parser("audit", help="Audit an isolation policy and optional Claude Code settings.")
    p_audit.add_argument("--config", required=True, help="Path to isolation-policy JSON.")
    p_audit.add_argument("--claude-settings", help="Optional path to work assistant Claude settings JSON.")
    p_audit.add_argument("--check-fs", action="store_true", help="Inspect live directory existence and POSIX modes.")
    p_audit.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_audit.set_defaults(func=_cmd_audit)

    p_chk = sub.add_parser("check-conclusion", help="Validate a private assistant one-sentence conclusion.")
    p_chk.add_argument("--text", required=True, help="Candidate conclusion text.")
    p_chk.add_argument("--config", help="Optional path to isolation-policy JSON.")
    p_chk.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_chk.set_defaults(func=_cmd_check_conclusion)

    p_req = sub.add_parser("handoff-request", help="Submit a question from work zone to private zone.")
    p_req.add_argument("--dir", required=True, help="Handoff queue directory.")
    p_req.add_argument("--id", required=True, help="Unique request ID.")
    p_req.add_argument("--topic", required=True, help="Short topic label.")
    p_req.add_argument("--question", required=True, help="Question text.")
    p_req.add_argument("--requester", default="alex", help="Work assistant name.")
    p_req.set_defaults(func=_cmd_handoff_request)

    p_resp = sub.add_parser("handoff-respond", help="Write a validated one-sentence private conclusion.")
    p_resp.add_argument("--dir", required=True, help="Handoff queue directory.")
    p_resp.add_argument("--id", required=True, help="Request ID to answer.")
    p_resp.add_argument("--conclusion", required=True, help="Single-sentence conclusion.")
    p_resp.add_argument("--status", default="answered", help="Status label.")
    p_resp.add_argument("--config", help="Optional path to isolation-policy JSON.")
    p_resp.add_argument("--fail-closed", action="store_true", help="Write fallback message if validation fails.")
    p_resp.set_defaults(func=_cmd_handoff_respond)

    p_read = sub.add_parser("handoff-read", help="Read and re-validate a handoff response.")
    p_read.add_argument("--dir", required=True, help="Handoff queue directory.")
    p_read.add_argument("--id", required=True, help="Request ID to read.")
    p_read.add_argument("--config", help="Optional path to isolation-policy JSON.")
    p_read.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_read.set_defaults(func=_cmd_handoff_read)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
