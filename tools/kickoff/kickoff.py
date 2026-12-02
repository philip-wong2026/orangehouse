#!/usr/bin/env python3
"""Session kickoff tool: read live workspace files before an AI session starts.

Usage:
    python3 kickoff.py <project> [--space PATH] [--prompt-version VERSION] [--json]

Exit codes:
    0  All required files read successfully (warnings may still be printed).
    1  A required file is missing, empty, unreadable, or invalid.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Sequence, Set

DONE_STATUSES = {
    "done",
    "completed",
    "complete",
    "closed",
    "cancelled",
    "canceled",
    "已完成",
    "完成",
    "已取消",
    "已关闭",
}

PASSCODE_KEYS = (
    "check-code",
    "passcode",
    "verification-code",
    "校验暗号",
    "暗号",
)

VERSION_KEYS = (
    "prompt-version",
    "instruction-version",
    "说明版本",
    "提示版本",
)

STATUS_HEADINGS = {
    "current status",
    "status",
    "当前状态",
    "项目进度",
}

NEXT_FILES_HEADINGS = {
    "next files to read",
    "next to read",
    "files to read next",
    "reading list",
    "接下来要读",
    "接下来要读的文件",
}


@dataclass
class NextFileItem:
    path: str
    note: str
    exists: bool


@dataclass
class KickoffReport:
    project: str
    space_root: str
    passcode: str
    rules_prompt_version: Optional[str]
    cli_prompt_version: Optional[str]
    warnings: List[str] = field(default_factory=list)
    iron_rules: str = ""
    rule_directory: str = ""
    project_rules: str = ""
    project_status: str = ""
    open_tasks: List[Dict[str, Any]] = field(default_factory=list)
    next_files: List[NextFileItem] = field(default_factory=list)


class KickoffError(Exception):
    """Raised when required kickoff files are missing, empty, or invalid."""

    def __init__(self, errors: Sequence[str]) -> None:
        self.errors = list(errors)
        super().__init__("\n".join(self.errors))


def validate_project_name(project: str) -> Optional[str]:
    cleaned = project.strip()
    if not cleaned:
        return "Project name must not be empty."
    if cleaned in {".", ".."} or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        return f"Invalid project name '{project}': must be a single folder name."
    return None


def read_required_text(
    path: Path,
    display_path: str,
    label: str,
    errors: List[str],
) -> Optional[str]:
    if not path.exists():
        errors.append(f"Missing required file ({label}): {display_path}")
        return None
    if not path.is_file():
        errors.append(f"Required path is not a file ({label}): {display_path}")
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        errors.append(f"Cannot read required file ({label}): {display_path} ({exc})")
        return None
    if not text.strip():
        errors.append(f"Required file is empty ({label}): {display_path}")
        return None
    return text.replace("\r\n", "\n").strip()


def extract_metadata_value(text: str, keys: Sequence[str]) -> Optional[str]:
    lowered_keys = {k.lower() for k in keys}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        # Allow optional blockquote or bullet prefix like "> Key: Value" or "- Key: Value"
        line = re.sub(r"^[>\-\*\s]+", "", line)
        # Strip simple bold markers around key or whole line
        line = line.replace("**", "")
        match = re.match(r"^([^:：]{1,40})[:：]\s*(.+?)\s*$", line)
        if not match:
            continue
        key = match.group(1).strip().lower()
        value = match.group(2).strip().strip("`")
        if key in lowered_keys and value:
            return value
    return None


def extract_markdown_section(text: str, target_headings: Set[str]) -> Optional[str]:
    lines = text.splitlines()
    start_idx: Optional[int] = None
    start_level = 0
    for idx, line in enumerate(lines):
        match = re.match(r"^(#{1,6})\s+(.+?)\s*#*$", line.strip())
        if not match:
            continue
        level = len(match.group(1))
        heading = match.group(2).strip().lower()
        if start_idx is None:
            if heading in target_headings:
                start_idx = idx + 1
                start_level = level
        else:
            if level <= start_level:
                section = "\n".join(lines[start_idx:idx]).strip()
                return section
    if start_idx is not None:
        return "\n".join(lines[start_idx:]).strip()
    return None


def normalize_version(raw: str) -> str:
    cleaned = raw.strip()
    if len(cleaned) >= 2 and cleaned[0] in {"v", "V"} and cleaned[1].isdigit():
        return cleaned[1:]
    return cleaned


def parse_tasks(
    path: Path,
    display_path: str,
    project: str,
    errors: List[str],
) -> List[Dict[str, Any]]:
    raw = read_required_text(path, display_path, "tasks file", errors)
    if raw is None:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        errors.append(f"Invalid JSON in tasks file: {display_path} ({exc})")
        return []

    if isinstance(data, list):
        items = data
    elif isinstance(data, dict) and isinstance(data.get("tasks"), list):
        items = data["tasks"]
    else:
        errors.append(
            f"Invalid tasks format in {display_path}: expected a JSON list or an object with a 'tasks' list."
        )
        return []

    open_tasks: List[Dict[str, Any]] = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append(f"Invalid task entry at index {idx} in {display_path}: expected an object.")
            continue
        task_project = item.get("project")
        if task_project not in (None, "", project):
            continue
        status = str(item.get("status", "todo")).strip()
        if status.lower() in DONE_STATUSES:
            continue
        open_tasks.append(
            {
                "id": str(item.get("id", f"T-{idx + 1}")),
                "title": str(item.get("title", "(untitled task)")),
                "status": status or "todo",
                "priority": str(item.get("priority", "")).strip(),
                "due": str(item.get("due", "")).strip(),
                "project": str(task_project) if task_project else "(global)",
                "note": str(item.get("note", "")).strip(),
            }
        )
    return open_tasks


def parse_next_files(
    readme_text: str,
    space_root: Path,
    project_dir: Path,
) -> List[NextFileItem]:
    section = extract_markdown_section(readme_text, NEXT_FILES_HEADINGS)
    items: List[NextFileItem] = []

    if section:
        for raw_line in section.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            line = re.sub(r"^(?:[\-\*]|\d+[.)])\s+", "", line)
            if not line:
                continue

            # Prefer backticked path: `path/to/file.md` - reason
            bt_match = re.match(r"^`([^`]+)`\s*(?:[-–—:：]\s*(.*))?$", line)
            if bt_match:
                rel_path = bt_match.group(1).strip()
                note = (bt_match.group(2) or "").strip()
            else:
                parts = re.split(r"\s+[-–—]\s+|\s*[:：]\s+", line, maxsplit=1)
                rel_path = parts[0].strip().strip("`")
                note = parts[1].strip() if len(parts) > 1 else ""

            if not rel_path:
                continue
            candidate = _resolve_candidate(rel_path, space_root, project_dir)
            items.append(NextFileItem(path=rel_path, note=note, exists=candidate.exists()))

    if items:
        return items

    # Fallback: suggest remaining markdown files in the project directory
    for entry in sorted(project_dir.iterdir()):
        if entry.is_file() and entry.name not in {"README.md", "rules.md"}:
            rel = entry.relative_to(space_root).as_posix()
            items.append(NextFileItem(path=rel, note="project file", exists=True))
    return items


def _resolve_candidate(rel_path: str, space_root: Path, project_dir: Path) -> Path:
    as_space = space_root / rel_path
    if as_space.exists():
        return as_space
    as_project = project_dir / rel_path
    if as_project.exists():
        return as_project
    return as_space


def build_kickoff_report(
    project: str,
    space_root: Path,
    prompt_version: Optional[str] = None,
) -> KickoffReport:
    errors: List[str] = []
    name_err = validate_project_name(project)
    if name_err:
        raise KickoffError([name_err])

    root = space_root
    project_dir = root / "projects" / project

    iron_rules_rel = "rules/iron-rules.md"
    rule_index_rel = "rules/index.md"
    project_rules_rel = f"projects/{project}/rules.md"
    project_readme_rel = f"projects/{project}/README.md"
    tasks_rel = "tasks.json"

    iron_rules_path = root / iron_rules_rel
    rule_index_path = root / rule_index_rel
    project_rules_path = root / project_rules_rel
    project_readme_path = root / project_readme_rel
    tasks_path = root / tasks_rel

    iron_rules = read_required_text(iron_rules_path, iron_rules_rel, "iron rules", errors)
    rule_directory = read_required_text(rule_index_path, rule_index_rel, "rule directory", errors)
    project_rules = read_required_text(project_rules_path, project_rules_rel, "project rules", errors)
    project_readme = read_required_text(project_readme_path, project_readme_rel, "project README", errors)
    open_tasks = parse_tasks(tasks_path, tasks_rel, project, errors)

    passcode: Optional[str] = None
    rules_version: Optional[str] = None
    if iron_rules is not None:
        passcode = extract_metadata_value(iron_rules, PASSCODE_KEYS)
        if not passcode:
            errors.append(
                f"Missing verification code (Check-Code / 校验暗号) in {iron_rules_rel}"
            )
        rules_version = extract_metadata_value(iron_rules, VERSION_KEYS)

    project_status: Optional[str] = None
    if project_readme is not None:
        project_status = extract_markdown_section(project_readme, STATUS_HEADINGS)
        if project_status is None or not project_status.strip():
            errors.append(
                f"Missing or empty 'Current Status' / '当前状态' section in {project_readme_rel}"
            )

    if errors:
        raise KickoffError(errors)

    warnings: List[str] = []
    if prompt_version is not None:
        if rules_version is None:
            warnings.append(
                f"Prompt version '{prompt_version}' was supplied, "
                f"but {iron_rules_path.name} does not declare a Prompt-Version."
            )
        elif normalize_version(prompt_version) != normalize_version(rules_version):
            warnings.append(
                f"Prompt version mismatch: session prompt is '{prompt_version}', "
                f"but {iron_rules_path.name} is at '{rules_version}'. "
                "Update your AI project instructions before continuing."
            )

    next_files = parse_next_files(project_readme or "", root, project_dir)

    return KickoffReport(
        project=project,
        space_root=str(root),
        passcode=passcode or "",
        rules_prompt_version=rules_version,
        cli_prompt_version=prompt_version,
        warnings=warnings,
        iron_rules=iron_rules or "",
        rule_directory=rule_directory or "",
        project_rules=project_rules or "",
        project_status=project_status or "",
        open_tasks=open_tasks,
        next_files=next_files,
    )


def format_report_text(report: KickoffReport) -> str:
    lines: List[str] = []
    lines.append(f"=== KICKOFF BRIEF: {report.project} ===")
    if report.rules_prompt_version:
        if report.cli_prompt_version and not report.warnings:
            lines.append(
                f"Prompt Version: {report.rules_prompt_version} (matches --prompt-version {report.cli_prompt_version})"
            )
        else:
            lines.append(f"Prompt Version (rules): {report.rules_prompt_version}")

    for warning in report.warnings:
        lines.append("")
        lines.append(f"[WARNING] {warning}")

    lines.append("")
    lines.append("[1/7] Verification Code")
    lines.append(f"  {report.passcode}")

    lines.append("")
    lines.append("[2/7] Iron Rules")
    lines.append(report.iron_rules)

    lines.append("")
    lines.append("[3/7] Rule Directory")
    lines.append(report.rule_directory)

    lines.append("")
    lines.append("[4/7] Project Rules")
    lines.append(report.project_rules)

    lines.append("")
    lines.append("[5/7] Project Status")
    lines.append(report.project_status)

    lines.append("")
    lines.append("[6/7] Open Tasks")
    if not report.open_tasks:
        lines.append("  No open tasks.")
    else:
        for task in report.open_tasks:
            meta: List[str] = [task["status"]]
            if task["priority"]:
                meta.append(f"priority={task['priority']}")
            if task["due"]:
                meta.append(f"due={task['due']}")
            if task["project"] == "(global)":
                meta.append("global")
            entry = f"  - [{task['id']}] {task['title']} ({', '.join(meta)})"
            if task["note"]:
                entry += f" - {task['note']}"
            lines.append(entry)

    lines.append("")
    lines.append("[7/7] Next Files to Read")
    if not report.next_files:
        lines.append("  No extra files listed.")
    else:
        for item in report.next_files:
            tag = "OK" if item.exists else "MISSING"
            suffix = f" - {item.note}" if item.note else ""
            lines.append(f"  - [{tag}] {item.path}{suffix}")

    return "\n".join(lines)


def report_to_dict(report: KickoffReport) -> Dict[str, Any]:
    return {
        "project": report.project,
        "space_root": report.space_root,
        "passcode": report.passcode,
        "rules_prompt_version": report.rules_prompt_version,
        "cli_prompt_version": report.cli_prompt_version,
        "warnings": report.warnings,
        "iron_rules": report.iron_rules,
        "rule_directory": report.rule_directory,
        "project_rules": report.project_rules,
        "project_status": report.project_status,
        "open_tasks": report.open_tasks,
        "next_files": [
            {"path": item.path, "note": item.note, "exists": item.exists}
            for item in report.next_files
        ],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kickoff.py",
        description="Read live rules, project status, and open tasks at the start of an AI session.",
    )
    parser.add_argument(
        "project",
        help="Project folder name under <space>/projects/<project>.",
    )
    parser.add_argument(
        "--space",
        "--root",
        dest="space",
        default=os.environ.get("SPACE_ROOT", "."),
        help="Path to the workspace root (default: SPACE_ROOT env var or current directory).",
    )
    parser.add_argument(
        "--prompt-version",
        dest="prompt_version",
        default=None,
        help="Prompt instruction version to compare against rules/iron-rules.md.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output the kickoff brief as JSON.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        report = build_kickoff_report(
            project=args.project,
            space_root=Path(args.space),
            prompt_version=args.prompt_version,
        )
    except KickoffError as exc:
        print("KICKOFF STOPPED: required context is incomplete. Do not work from memory.", file=sys.stderr)
        for err in exc.errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report_to_dict(report), ensure_ascii=False, indent=2))
    else:
        print(format_report_text(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
