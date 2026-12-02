"""Standard-library CLI. Run from tools/local-core/: python3 -B -m orangehouse --help."""
import argparse
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys
from . import evidence, paths, release_audit, review, routing


def read_json(value):
    return json.loads(Path(value).read_text(encoding="utf-8-sig"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("review", help="select an independent reviewer; do not call any model")
    p.add_argument("--config", required=True)
    p.add_argument("--state", required=True)
    p.add_argument("--worker", required=True)
    p.add_argument("--level", type=int, default=3)
    p.add_argument("--now")
    p = commands.add_parser("route", help="plan an execution line; do not execute")
    p.add_argument("--config", required=True)
    p.add_argument("--request", required=True)
    p.add_argument("--now")
    p = commands.add_parser("scope", help="check structured file permissions")
    p.add_argument("--root", required=True)
    p.add_argument("--policy", required=True)
    p.add_argument("--action", choices=("read", "write"), default="read")
    p.add_argument("files", nargs="+")
    p = commands.add_parser("evidence", help="create or verify file fingerprints")
    e = p.add_subparsers(dest="action", required=True)
    m = e.add_parser("make")
    m.add_argument("--root", required=True)
    m.add_argument("--output", required=True)
    m.add_argument("files", nargs="+")
    v = e.add_parser("verify")
    v.add_argument("--root", required=True)
    v.add_argument("--manifest", required=True)
    p = commands.add_parser("audit", help="find privacy candidates, including Git metadata")
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--root")
    source.add_argument("--git-dir")
    p.add_argument("--terms", help="local private terms file, one term per line; never publish it")
    p.add_argument("--require-terms", action="store_true")
    a = parser.parse_args(argv)
    try:
        now = getattr(a, "now", None) or dt.datetime.now().astimezone()
        if a.command == "review":
            state = read_json(a.state)
            result = review.choose(a.worker, read_json(a.config), state["quotas"],
                                   state["availability"], a.level, now)
            code = 0 if result["status"] == "ready" else 1
        elif a.command == "route":
            result = routing.plan(read_json(a.request), read_json(a.config), now)
            code = 0 if result["status"] == "planned" else 1
        elif a.command == "scope":
            policy = read_json(a.policy)
            result = paths.check(a.root, a.files, policy["grants"], policy.get("protected", []), a.action)
            code = 0 if result["ok"] else 1
        elif a.command == "evidence":
            if a.action == "make":
                result = evidence.create(a.root, a.files)
                # Exclusive creation keeps earlier evidence intact.
                with Path(a.output).open("x", encoding="utf-8") as output:
                    output.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
                result = {"ok": True, "files": len(result["files"])}
            else:
                result = evidence.verify(a.root, read_json(a.manifest))
            code = 0 if result["ok"] else 1
        else:
            terms = release_audit.terms_from(a.terms)
            if a.require_terms and not terms:
                raise ValueError("private terms are required")
            result = release_audit.history(a.git_dir, terms) if a.git_dir else release_audit.directory(a.root, terms)
            code = 2 if result["unchecked"] else 0 if result["ok"] else 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return code
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.CalledProcessError):
        # Do not echo untrusted text, file contents, tokens or subprocess stderr.
        print(json.dumps({"ok": False, "error": "input-or-scan-failed",
                          "next": "Check the documented schema, paths and complete local Git history."}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
