#!/usr/bin/env python3
"""Weekly audit tool for scheduled jobs (macOS launchd plists and crontab files).

Reads launchd .plist files from specified directories and/or crontab text files,
verifies config validity, target program existence, last run result (from user-
provided status files or logs, reporting unknown rather than guessing healthy),
and overdue schedules. Outputs a one-page Markdown report with problems first,
and exits non-zero when any issue is found.

Python 3.9+ standard library only. Does not call launchctl or touch system paths
unless explicitly passed via CLI arguments.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import plistlib
import re
import shlex
import shutil
import sys
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple, TextIO

INTERPRETERS = {
    "python",
    "python3",
    "sh",
    "bash",
    "zsh",
    "dash",
    "ksh",
    "node",
    "ruby",
    "perl",
}

INTERPRETER_STOP_FLAGS = {"-c", "-m", "-e", "--eval"}
INTERPRETER_VALUE_FLAGS = {"-W", "-X", "-I"}

MONTH_NAMES = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

WEEKDAY_NAMES = {
    "sun": 0,
    "mon": 1,
    "tue": 2,
    "wed": 3,
    "thu": 4,
    "fri": 5,
    "sat": 6,
}

CRON_MACROS = {
    "@hourly": "0 * * * *",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@weekly": "0 0 * * 0",
    "@monthly": "0 0 1 * *",
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
}

ISO_TS_RE = re.compile(
    r"(?P<ts>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)"
)
EXIT_CODE_RE = re.compile(r"\b(?:exit[_ ]?code|exit|rc)\s*[=:]\s*(-?\d+)\b", re.I)
STATUS_KV_RE = re.compile(r"\b(?:status|result)\s*[=:]\s*([A-Za-z0-9_-]+)\b", re.I)
STATUS_TAG_RE = re.compile(r"\[(OK|SUCCESS|SUCCEEDED|FAILED|FAIL|ERROR)\]", re.I)
ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
JOB_COMMENT_RE = re.compile(r"^#\s*(?:job|name)\s*:\s*([A-Za-z0-9._:/-]+)\s*$", re.I)


@dataclass
class CronExpression:
    raw: str
    minutes: Set[int]
    hours: Set[int]
    days: Set[int]
    months: Set[int]
    weekdays: Set[int]  # 0=Sun .. 6=Sat
    day_restricted: bool
    weekday_restricted: bool


@dataclass
class ScheduleSpec:
    kind: str  # "interval" | "calendar" | "cron" | "event" | "none"
    description: str
    interval_seconds: Optional[int] = None
    calendar_entries: List[Dict[str, int]] = field(default_factory=list)
    cron_expr: Optional[CronExpression] = None


@dataclass
class JobConfig:
    job_id: str
    source_type: str  # "launchd" | "crontab"
    source_file: str
    line_number: Optional[int] = None
    disabled: bool = False
    parse_errors: List[str] = field(default_factory=list)
    command: List[str] = field(default_factory=list)
    raw_command: str = ""
    schedule: Optional[ScheduleSpec] = None
    stdout_log: Optional[str] = None
    stderr_log: Optional[str] = None


@dataclass
class RunRecord:
    last_run: Optional[datetime]
    status: str  # "ok" | "failed" | "unknown"
    exit_code: Optional[int] = None
    summary: str = ""
    source: str = "none"


@dataclass
class Issue:
    code: str  # "config_error" | "target_missing" | "last_run_failed" | "overdue" | "status_unknown"
    severity: str  # "error" | "warning"
    job_id: str
    source: str
    message: str


@dataclass
class JobCheckResult:
    job: JobConfig
    target_ok: Optional[bool]
    target_detail: str
    run_record: RunRecord
    expected_last_run: Optional[datetime]
    overdue: bool
    overdue_detail: str
    issues: List[Issue]
    overall: str  # "ok" | "error" | "warning" | "disabled"


@dataclass
class AuditReport:
    checked_at: datetime
    results: List[JobCheckResult]
    global_errors: List[Issue] = field(default_factory=list)

    @property
    def issues(self) -> List[Issue]:
        all_issues = list(self.global_errors)
        for item in self.results:
            all_issues.extend(item.issues)
        return all_issues

    @property
    def has_problems(self) -> bool:
        return len(self.issues) > 0


def display_path(path: Path, base_dir: Optional[Path]) -> str:
    """Format a path relative to base_dir or cwd when possible."""
    resolved = path.resolve()
    candidates = []
    if base_dir is not None:
        candidates.append(base_dir.resolve())
    candidates.append(Path.cwd().resolve())
    for root in candidates:
        try:
            rel = resolved.relative_to(root)
            return rel.as_posix()
        except ValueError:
            continue
    return path.as_posix()


def parse_timestamp(value: str) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp into a timezone-aware UTC datetime."""
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    elif re.search(r"[+-]\d{4}$", text):
        text = text[:-2] + ":" + text[-2:]
    text = text.replace(" ", "T", 1)
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_timestamp(dt: Optional[datetime]) -> str:
    if dt is None:
        return "-"
    utc_dt = dt.astimezone(timezone.utc)
    return utc_dt.strftime("%Y-%m-%d %H:%M UTC")


def format_duration(delta: timedelta, lang: str = "en") -> str:
    total_seconds = max(0, int(delta.total_seconds()))
    days, rem = divmod(total_seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    parts: List[str] = []
    if lang == "zh":
        if days:
            parts.append(f"{days}天")
        if hours:
            parts.append(f"{hours}小时")
        if minutes and not days:
            parts.append(f"{minutes}分钟")
        if not parts:
            parts.append(f"{seconds}秒")
        return "".join(parts)
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes and not days:
        parts.append(f"{minutes}m")
    if not parts:
        parts.append(f"{seconds}s")
    return " ".join(parts)


def _parse_cron_field(
    raw: str,
    min_val: int,
    max_val: int,
    names: Optional[Dict[str, int]] = None,
    allow_seven_as_zero: bool = False,
) -> Tuple[Set[int], bool]:
    """Parse a single cron field into a set of valid integers and restriction flag."""
    text = raw.strip().lower()
    if not text:
        raise ValueError("empty cron field")
    if names:
        for name, num in names.items():
            text = re.sub(rf"\b{name}\b", str(num), text)

    restricted = text != "*"
    values: Set[int] = set()
    for part in text.split(","):
        if not part:
            raise ValueError(f"empty list item in '{raw}'")
        if "/" in part:
            pieces = part.split("/")
            if len(pieces) != 2 or not pieces[1].isdigit():
                raise ValueError(f"invalid step in '{raw}'")
            step = int(pieces[1])
            if step <= 0:
                raise ValueError(f"non-positive step in '{raw}'")
            range_part = pieces[0]
        else:
            step = 1
            range_part = part

        if range_part == "*":
            start, end = min_val, max_val
        elif "-" in range_part:
            bounds = range_part.split("-")
            if len(bounds) != 2 or not bounds[0].isdigit() or not bounds[1].isdigit():
                raise ValueError(f"invalid range in '{raw}'")
            start, end = int(bounds[0]), int(bounds[1])
            if start > end:
                raise ValueError(f"inverted range in '{raw}'")
        else:
            if not range_part.isdigit():
                raise ValueError(f"invalid number in '{raw}'")
            start = end = int(range_part)

        upper_limit = max_val + 1 if allow_seven_as_zero else max_val
        if start < min_val or end > upper_limit:
            raise ValueError(f"value out of range in '{raw}'")
        for val in range(start, end + 1, step):
            if allow_seven_as_zero and val == 7:
                values.add(0)
            else:
                values.add(val)

    if not values:
        raise ValueError(f"no values matched in '{raw}'")
    return values, restricted


def parse_cron_expression(expr: str) -> CronExpression:
    """Parse a standard 5-field cron expression."""
    fields = expr.strip().split()
    if len(fields) != 5:
        raise ValueError(f"expected 5 cron fields, got {len(fields)}")
    minutes, _ = _parse_cron_field(fields[0], 0, 59)
    hours, _ = _parse_cron_field(fields[1], 0, 23)
    days, day_restricted = _parse_cron_field(fields[2], 1, 31)
    months, _ = _parse_cron_field(fields[3], 1, 12, names=MONTH_NAMES)
    weekdays, weekday_restricted = _parse_cron_field(
        fields[4], 0, 6, names=WEEKDAY_NAMES, allow_seven_as_zero=True
    )
    return CronExpression(
        raw=" ".join(fields),
        minutes=minutes,
        hours=hours,
        days=days,
        months=months,
        weekdays=weekdays,
        day_restricted=day_restricted,
        weekday_restricted=weekday_restricted,
    )


def _python_weekday_to_cron(dt: datetime) -> int:
    # Python Monday=0..Sunday=6 -> cron/launchd Sunday=0, Monday=1..Saturday=6
    return (dt.weekday() + 1) % 7


def _describe_calendar_entry(entry: Dict[str, int]) -> str:
    weekday_labels = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    parts: List[str] = []
    if "Month" in entry:
        parts.append(f"M{entry['Month']:02d}")
    if "Day" in entry:
        parts.append(f"D{entry['Day']:02d}")
    if "Weekday" in entry:
        wd = entry["Weekday"] % 7
        parts.append(weekday_labels[wd])
    hour = entry.get("Hour")
    minute = entry.get("Minute")
    if hour is not None and minute is not None:
        time_part = f"{hour:02d}:{minute:02d}"
    elif hour is not None:
        time_part = f"{hour:02d}:*"
    elif minute is not None:
        time_part = f"*:{minute:02d}"
    else:
        time_part = "*:*"

    if not parts:
        if hour is not None:
            return f"daily {time_part}"
        if minute is not None:
            return f"hourly :{minute:02d}"
        return "every minute"
    return " ".join(parts) + f" {time_part}"


def _validate_calendar_entry(entry: Any) -> Tuple[Optional[Dict[str, int]], Optional[str]]:
    if not isinstance(entry, dict):
        return None, "StartCalendarInterval entry must be a dictionary"
    allowed = {
        "Month": (1, 12),
        "Day": (1, 31),
        "Weekday": (0, 7),
        "Hour": (0, 23),
        "Minute": (0, 59),
    }
    cleaned: Dict[str, int] = {}
    for key, value in entry.items():
        if key not in allowed:
            return None, f"Unknown StartCalendarInterval key '{key}'"
        if isinstance(value, bool) or not isinstance(value, int):
            return None, f"StartCalendarInterval '{key}' must be an integer"
        low, high = allowed[key]
        if value < low or value > high:
            return None, f"StartCalendarInterval '{key}'={value} out of range ({low}..{high})"
        cleaned[key] = 0 if (key == "Weekday" and value == 7) else value
    return cleaned, None


def parse_plist_bytes(data: bytes, source_file: str, fallback_id: str) -> JobConfig:
    """Parse a macOS launchd plist payload into a JobConfig."""
    try:
        parsed = plistlib.loads(data)
    except Exception as exc:
        return JobConfig(
            job_id=fallback_id,
            source_type="launchd",
            source_file=source_file,
            parse_errors=[f"Cannot parse plist: {exc}"],
        )

    if not isinstance(parsed, dict):
        return JobConfig(
            job_id=fallback_id,
            source_type="launchd",
            source_file=source_file,
            parse_errors=["Plist root element must be a dictionary"],
        )

    errors: List[str] = []
    label = parsed.get("Label")
    if isinstance(label, str) and label.strip():
        job_id = label.strip()
    else:
        job_id = fallback_id
        errors.append("Missing or invalid 'Label'")

    disabled = bool(parsed.get("Disabled", False))

    command: List[str] = []
    prog_args = parsed.get("ProgramArguments")
    prog = parsed.get("Program")
    if prog_args is not None:
        if (
            isinstance(prog_args, list)
            and prog_args
            and all(isinstance(x, str) and x.strip() for x in prog_args)
        ):
            command = list(prog_args)
        else:
            errors.append("'ProgramArguments' must be a non-empty list of strings")
    elif prog is not None:
        if isinstance(prog, str) and prog.strip():
            command = [prog.strip()]
        else:
            errors.append("'Program' must be a non-empty string")
    else:
        errors.append("Missing 'Program' or 'ProgramArguments'")

    schedule: Optional[ScheduleSpec] = None
    if "StartInterval" in parsed:
        interval = parsed["StartInterval"]
        if isinstance(interval, bool) or not isinstance(interval, int) or interval <= 0:
            errors.append("'StartInterval' must be a positive integer (seconds)")
        else:
            schedule = ScheduleSpec(
                kind="interval",
                description=f"every {format_duration(timedelta(seconds=interval))}",
                interval_seconds=interval,
            )
    elif "StartCalendarInterval" in parsed:
        raw_cal = parsed["StartCalendarInterval"]
        entries_raw = raw_cal if isinstance(raw_cal, list) else [raw_cal]
        if not entries_raw:
            errors.append("'StartCalendarInterval' list is empty")
        else:
            cleaned_entries: List[Dict[str, int]] = []
            for item in entries_raw:
                cleaned, err = _validate_calendar_entry(item)
                if err:
                    errors.append(err)
                elif cleaned is not None:
                    cleaned_entries.append(cleaned)
            if cleaned_entries:
                desc = "; ".join(_describe_calendar_entry(e) for e in cleaned_entries)
                schedule = ScheduleSpec(
                    kind="calendar",
                    description=desc,
                    calendar_entries=cleaned_entries,
                )
    elif parsed.get("KeepAlive") or parsed.get("RunAtLoad") or parsed.get("WatchPaths") or parsed.get("QueueDirectories"):
        triggers = [
            key
            for key in ("KeepAlive", "RunAtLoad", "WatchPaths", "QueueDirectories")
            if parsed.get(key)
        ]
        schedule = ScheduleSpec(kind="event", description=", ".join(triggers))
    else:
        errors.append(
            "No schedule defined (StartInterval, StartCalendarInterval, RunAtLoad, KeepAlive, or WatchPaths)"
        )

    stdout_log = parsed.get("StandardOutPath")
    stderr_log = parsed.get("StandardErrorPath")
    return JobConfig(
        job_id=job_id,
        source_type="launchd",
        source_file=source_file,
        disabled=disabled,
        parse_errors=errors,
        command=command,
        raw_command=" ".join(command),
        schedule=schedule,
        stdout_log=stdout_log if isinstance(stdout_log, str) else None,
        stderr_log=stderr_log if isinstance(stderr_log, str) else None,
    )


def load_launchd_dir(directory: Path, base_dir: Optional[Path] = None) -> List[JobConfig]:
    """Read all *.plist files from a directory."""
    jobs: List[JobConfig] = []
    for plist_path in sorted(directory.glob("*.plist")):
        rel_source = display_path(plist_path, base_dir)
        try:
            data = plist_path.read_bytes()
        except OSError as exc:
            jobs.append(
                JobConfig(
                    job_id=plist_path.stem,
                    source_type="launchd",
                    source_file=rel_source,
                    parse_errors=[f"Cannot read plist file: {exc}"],
                )
            )
            continue
        jobs.append(parse_plist_bytes(data, rel_source, plist_path.stem))
    return jobs


def _derive_cron_job_id(command: List[str], line_no: int, seen: Set[str]) -> str:
    candidate = ""
    target = extract_primary_target(command)
    if target:
        stem = Path(target).stem
        if stem:
            candidate = f"cron:{stem}"
    if not candidate:
        candidate = f"cron:line-{line_no}"
    if candidate not in seen:
        seen.add(candidate)
        return candidate
    idx = 2
    while f"{candidate}-{idx}" in seen:
        idx += 1
    unique = f"{candidate}-{idx}"
    seen.add(unique)
    return unique


def parse_crontab_text(text: str, source_file: str) -> List[JobConfig]:
    """Parse crontab text into JobConfig entries."""
    jobs: List[JobConfig] = []
    seen_ids: Set[str] = set()
    pending_name: Optional[str] = None

    for line_no, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line:
            pending_name = None
            continue
        if line.startswith("#"):
            match = JOB_COMMENT_RE.match(line)
            if match:
                pending_name = match.group(1)
            continue
        if ENV_ASSIGN_RE.match(line):
            pending_name = None
            continue

        assigned_name = pending_name
        pending_name = None

        errors: List[str] = []
        schedule: Optional[ScheduleSpec] = None
        cmd_str = ""

        if line.startswith("@"):
            parts = line.split(None, 1)
            macro = parts[0].lower()
            cmd_str = parts[1].strip() if len(parts) > 1 else ""
            if not cmd_str:
                errors.append(f"Line {line_no}: missing command after '{macro}'")
            if macro == "@reboot":
                schedule = ScheduleSpec(kind="event", description="@reboot")
            elif macro in CRON_MACROS:
                cron_expr = parse_cron_expression(CRON_MACROS[macro])
                schedule = ScheduleSpec(kind="cron", description=macro, cron_expr=cron_expr)
            else:
                errors.append(f"Line {line_no}: unsupported cron macro '{macro}'")
        else:
            parts = line.split(None, 5)
            if len(parts) < 6:
                errors.append(
                    f"Line {line_no}: expected 5 schedule fields and a command"
                )
            else:
                expr_str = " ".join(parts[:5])
                cmd_str = parts[5].strip()
                try:
                    cron_expr = parse_cron_expression(expr_str)
                    schedule = ScheduleSpec(
                        kind="cron",
                        description=f"cron: {cron_expr.raw}",
                        cron_expr=cron_expr,
                    )
                except ValueError as exc:
                    errors.append(f"Line {line_no}: invalid cron schedule '{expr_str}' ({exc})")

        command: List[str] = []
        if cmd_str:
            try:
                command = shlex.split(cmd_str)
            except ValueError as exc:
                errors.append(f"Line {line_no}: cannot parse command ({exc})")
        elif not errors:
            errors.append(f"Line {line_no}: empty command")

        if assigned_name:
            job_id = assigned_name
            seen_ids.add(job_id)
        else:
            job_id = _derive_cron_job_id(command, line_no, seen_ids)

        jobs.append(
            JobConfig(
                job_id=job_id,
                source_type="crontab",
                source_file=f"{source_file}:{line_no}",
                line_number=line_no,
                parse_errors=errors,
                command=command,
                raw_command=cmd_str,
                schedule=schedule,
            )
        )
    return jobs


def load_crontab_file(path: Path, base_dir: Optional[Path] = None) -> List[JobConfig]:
    rel_source = display_path(path, base_dir)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return [
            JobConfig(
                job_id=path.stem,
                source_type="crontab",
                source_file=rel_source,
                parse_errors=[f"Cannot read crontab file: {exc}"],
            )
        ]
    return parse_crontab_text(text, rel_source)


def _strip_shell_redirections(tokens: Sequence[str]) -> List[str]:
    """Remove trailing shell redirection operators and their targets."""
    cleaned: List[str] = []
    skip_next = False
    for tok in tokens:
        if skip_next:
            skip_next = False
            continue
        if tok in {">", ">>", "<", "1>", "1>>", "2>", "2>>", "&>"}:
            skip_next = True
            continue
        if re.match(r"^(?:[12]?>>?|[12]&>[12]|2>&1|&>)", tok):
            continue
        if tok in {"&&", "||", ";", "|"}:
            break
        cleaned.append(tok)
    return cleaned


def _normalize_interpreter_name(exe: str) -> str:
    name = Path(exe).name.lower()
    if name.startswith("python3."):
        return "python3"
    return name


def extract_primary_target(command: Sequence[str]) -> Optional[str]:
    """Extract the script or executable path to verify from a command vector."""
    tokens = _strip_shell_redirections(command)
    idx = 0
    while idx < len(tokens) and (
        Path(tokens[idx]).name == "env" or ENV_ASSIGN_RE.match(tokens[idx])
    ):
        idx += 1
    if idx >= len(tokens):
        return None

    exe = tokens[idx]
    interp = _normalize_interpreter_name(exe)
    if interp in INTERPRETERS:
        arg_idx = idx + 1
        while arg_idx < len(tokens):
            arg = tokens[arg_idx]
            if arg in INTERPRETER_STOP_FLAGS:
                return exe
            if arg in INTERPRETER_VALUE_FLAGS:
                arg_idx += 2
                continue
            if arg.startswith("-"):
                arg_idx += 1
                continue
            return arg
    return exe


def _resolve_candidate_path(raw: str, base_dir: Optional[Path]) -> Path:
    if raw.startswith("~"):
        return Path(raw).expanduser()
    p = Path(raw)
    if p.is_absolute():
        return p
    if base_dir is not None:
        return base_dir / p
    return p


def check_target_exists(
    command: Sequence[str], base_dir: Optional[Path] = None
) -> Tuple[bool, str]:
    """Verify that the target executable and/or script exists."""
    tokens = _strip_shell_redirections(command)
    idx = 0
    while idx < len(tokens) and (
        Path(tokens[idx]).name == "env" or ENV_ASSIGN_RE.match(tokens[idx])
    ):
        idx += 1
    if idx >= len(tokens):
        return False, "No executable command specified"

    exe = tokens[idx]
    interp = _normalize_interpreter_name(exe)
    checks: List[Tuple[str, bool]] = []

    if "/" in exe or exe.startswith(".") or exe.startswith("~"):
        checks.append((exe, True))
    else:
        checks.append((exe, False))

    if interp in INTERPRETERS:
        arg_idx = idx + 1
        while arg_idx < len(tokens):
            arg = tokens[arg_idx]
            if arg in INTERPRETER_STOP_FLAGS:
                break
            if arg in INTERPRETER_VALUE_FLAGS:
                arg_idx += 2
                continue
            if arg.startswith("-"):
                arg_idx += 1
                continue
            checks.append((arg, True))
            break

    missing: List[str] = []
    verified_label = checks[-1][0]
    for item, is_path in checks:
        if is_path:
            resolved = _resolve_candidate_path(item, base_dir)
            if not resolved.exists():
                missing.append(f"{item} (not found)")
            elif resolved.is_dir():
                missing.append(f"{item} (is a directory, not a file)")
        else:
            if shutil.which(item) is None:
                missing.append(f"{item} (command not found on PATH)")

    if missing:
        return False, "; ".join(missing)
    return True, verified_label


def _normalize_status_value(
    raw_status: Optional[Any], exit_code: Optional[int]
) -> str:
    if isinstance(raw_status, str):
        norm = raw_status.strip().lower()
        if norm in {"ok", "success", "succeeded", "pass", "passed", "healthy"}:
            if exit_code is not None and exit_code != 0:
                return "failed"
            return "ok"
        if norm in {"fail", "failed", "error", "errored", "timeout", "crashed"}:
            return "failed"
        if norm in {"unknown", "none", "n/a", ""}:
            return "unknown"
    if exit_code is not None:
        return "ok" if exit_code == 0 else "failed"
    return "unknown"


def _parse_status_entry(entry: Dict[str, Any], source: str) -> RunRecord:
    raw_ts = (
        entry.get("last_run")
        or entry.get("last_run_at")
        or entry.get("timestamp")
        or entry.get("finished_at")
    )
    last_run = parse_timestamp(str(raw_ts)) if raw_ts is not None else None

    raw_exit = entry.get("exit_code")
    exit_code: Optional[int] = None
    if isinstance(raw_exit, int) and not isinstance(raw_exit, bool):
        exit_code = raw_exit

    raw_status = entry.get("status")
    if raw_status is None:
        raw_status = entry.get("result")
    status = _normalize_status_value(raw_status, exit_code)

    msg = entry.get("message") or entry.get("summary") or entry.get("error") or ""
    if not isinstance(msg, str):
        msg = str(msg)
    msg = msg.strip()
    if not msg:
        if status == "ok":
            msg = f"exit code {exit_code}" if exit_code is not None else "ok"
        elif status == "failed":
            msg = f"exit code {exit_code}" if exit_code is not None else "failed"
        else:
            msg = "status unclear in record"

    return RunRecord(
        last_run=last_run,
        status=status,
        exit_code=exit_code,
        summary=msg,
        source=source,
    )


def load_status_files(
    paths: Sequence[Path], base_dir: Optional[Path] = None
) -> Tuple[Dict[str, RunRecord], List[Issue]]:
    """Load structured JSON status files keyed by job_id."""
    records: Dict[str, RunRecord] = {}
    errors: List[Issue] = []

    for path in paths:
        rel_source = display_path(path, base_dir)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(
                Issue(
                    code="config_error",
                    severity="error",
                    job_id="(status-file)",
                    source=rel_source,
                    message=f"Cannot read status file: {exc}",
                )
            )
            continue

        if isinstance(raw, dict):
            container = raw.get("jobs") if isinstance(raw.get("jobs"), (dict, list)) else raw
            if isinstance(container, dict):
                for job_id, entry in container.items():
                    if isinstance(entry, dict):
                        records[str(job_id)] = _parse_status_entry(entry, rel_source)
            elif isinstance(container, list):
                for entry in container:
                    if isinstance(entry, dict):
                        jid = entry.get("job_id") or entry.get("label") or entry.get("name")
                        if isinstance(jid, str) and jid.strip():
                            records[jid.strip()] = _parse_status_entry(entry, rel_source)
        elif isinstance(raw, list):
            for entry in raw:
                if isinstance(entry, dict):
                    jid = entry.get("job_id") or entry.get("label") or entry.get("name")
                    if isinstance(jid, str) and jid.strip():
                        records[jid.strip()] = _parse_status_entry(entry, rel_source)
        else:
            errors.append(
                Issue(
                    code="config_error",
                    severity="error",
                    job_id="(status-file)",
                    source=rel_source,
                    message="Status file JSON root must be an object or list",
                )
            )
    return records, errors


def parse_log_text(text: str, source: str) -> Optional[RunRecord]:
    """Extract the most recent run timestamp and status from a plain text log.

    Returns None or status='unknown' when no clear outcome marker exists; never
    assumes a job succeeded.
    """
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return None

    last_ts: Optional[datetime] = None
    last_status = "unknown"
    last_exit: Optional[int] = None
    summary = ""

    for line in lines:
        ts_match = ISO_TS_RE.search(line)
        if ts_match:
            parsed_ts = parse_timestamp(ts_match.group("ts"))
            if parsed_ts is not None:
                last_ts = parsed_ts

        exit_match = EXIT_CODE_RE.search(line)
        kv_match = STATUS_KV_RE.search(line)
        tag_match = STATUS_TAG_RE.search(line)

        line_exit = int(exit_match.group(1)) if exit_match else None
        line_status_raw: Optional[str] = None
        if kv_match:
            line_status_raw = kv_match.group(1)
        elif tag_match:
            line_status_raw = tag_match.group(1)
        elif "Traceback (most recent call last):" in line:
            line_status_raw = "failed"

        if line_exit is not None or line_status_raw is not None:
            last_exit = line_exit
            last_status = _normalize_status_value(line_status_raw, line_exit)
            summary = line[:120]

    if last_ts is None and last_status == "unknown":
        return RunRecord(
            last_run=None,
            status="unknown",
            exit_code=None,
            summary="log has no recognizable timestamp or status marker",
            source=source,
        )

    if not summary:
        summary = "timestamp found, but no recognizable result marker"
    return RunRecord(
        last_run=last_ts,
        status=last_status,
        exit_code=last_exit,
        summary=summary,
        source=source,
    )


def _candidate_log_names(job_id: str) -> List[str]:
    safe_dash = re.sub(r"[^A-Za-z0-9._-]+", "-", job_id)
    safe_under = re.sub(r"[^A-Za-z0-9._-]+", "_", job_id)
    bases = []
    for name in (job_id, safe_dash, safe_under):
        if name not in bases:
            bases.append(name)
    candidates: List[str] = []
    for base in bases:
        candidates.extend([f"{base}.json", f"{base}.status.json", f"{base}.log"])
    return candidates


def find_run_record(
    job: JobConfig,
    status_records: Dict[str, RunRecord],
    log_dirs: Sequence[Path],
    base_dir: Optional[Path] = None,
) -> RunRecord:
    """Resolve the last run result for a job from status files or logs."""
    if job.job_id in status_records:
        return status_records[job.job_id]

    for log_dir in log_dirs:
        for fname in _candidate_log_names(job.job_id):
            candidate = log_dir / fname
            if not candidate.is_file():
                continue
            rel_source = display_path(candidate, base_dir)
            if candidate.suffix == ".json":
                try:
                    payload = json.loads(candidate.read_text(encoding="utf-8"))
                    if isinstance(payload, dict):
                        return _parse_status_entry(payload, rel_source)
                except Exception as exc:
                    return RunRecord(
                        last_run=None,
                        status="unknown",
                        summary=f"cannot parse status log: {exc}",
                        source=rel_source,
                    )
            else:
                try:
                    text = candidate.read_text(encoding="utf-8")
                except OSError as exc:
                    return RunRecord(
                        last_run=None,
                        status="unknown",
                        summary=f"cannot read log: {exc}",
                        source=rel_source,
                    )
                parsed = parse_log_text(text, rel_source)
                if parsed is not None:
                    return parsed

    for raw_log in (job.stderr_log, job.stdout_log):
        if not raw_log:
            continue
        log_path = _resolve_candidate_path(raw_log, base_dir)
        if not log_path.is_file():
            continue
        rel_source = display_path(log_path, base_dir)
        try:
            text = log_path.read_text(encoding="utf-8")
        except OSError:
            continue
        parsed = parse_log_text(text, rel_source)
        if parsed is not None and (parsed.status != "unknown" or parsed.last_run is not None):
            return parsed

    return RunRecord(
        last_run=None,
        status="unknown",
        exit_code=None,
        summary="no status or log record found",
        source="none",
    )


def _cron_matches_day(expr: CronExpression, dt: datetime) -> bool:
    dom_ok = dt.day in expr.days
    dow_ok = _python_weekday_to_cron(dt) in expr.weekdays
    if expr.day_restricted and expr.weekday_restricted:
        return dom_ok or dow_ok
    return dom_ok and dow_ok


def previous_cron_trigger(
    expr: CronExpression, reference: datetime, max_lookback_days: int = 400
) -> Optional[datetime]:
    """Return the latest datetime <= reference matching the cron expression."""
    dt = reference.astimezone(timezone.utc).replace(second=0, microsecond=0)
    earliest = dt - timedelta(days=max_lookback_days)

    while dt >= earliest:
        if dt.month not in expr.months:
            # Jump to last minute of previous month
            first_of_month = dt.replace(day=1, hour=0, minute=0)
            dt = first_of_month - timedelta(minutes=1)
            continue
        if not _cron_matches_day(expr, dt):
            start_of_day = dt.replace(hour=0, minute=0)
            dt = start_of_day - timedelta(minutes=1)
            continue
        if dt.hour not in expr.hours:
            start_of_hour = dt.replace(minute=0)
            dt = start_of_hour - timedelta(minutes=1)
            continue
        if dt.minute not in expr.minutes:
            smaller = [m for m in expr.minutes if m < dt.minute]
            if smaller:
                dt = dt.replace(minute=max(smaller))
            else:
                dt = dt.replace(minute=0) - timedelta(minutes=1)
            continue
        return dt
    return None


def _calendar_entry_matches_day(entry: Dict[str, int], dt: datetime) -> bool:
    if "Day" in entry and dt.day != entry["Day"]:
        return False
    if "Weekday" in entry and _python_weekday_to_cron(dt) != entry["Weekday"]:
        return False
    return True


def previous_calendar_trigger(
    entries: Sequence[Dict[str, int]], reference: datetime, max_lookback_days: int = 400
) -> Optional[datetime]:
    """Return the latest datetime <= reference matching any launchd calendar entry."""
    latest: Optional[datetime] = None
    ref_utc = reference.astimezone(timezone.utc).replace(second=0, microsecond=0)
    earliest = ref_utc - timedelta(days=max_lookback_days)

    for entry in entries:
        dt = ref_utc
        while dt >= earliest:
            if "Month" in entry and dt.month != entry["Month"]:
                dt = dt.replace(day=1, hour=0, minute=0) - timedelta(minutes=1)
                continue
            if not _calendar_entry_matches_day(entry, dt):
                dt = dt.replace(hour=0, minute=0) - timedelta(minutes=1)
                continue
            if "Hour" in entry and dt.hour != entry["Hour"]:
                dt = dt.replace(minute=0) - timedelta(minutes=1)
                continue
            if "Minute" in entry and dt.minute != entry["Minute"]:
                if entry["Minute"] < dt.minute:
                    dt = dt.replace(minute=entry["Minute"])
                else:
                    dt = dt.replace(minute=0) - timedelta(minutes=1)
                continue
            if latest is None or dt > latest:
                latest = dt
            break
    return latest


def check_overdue(
    schedule: Optional[ScheduleSpec],
    last_run: Optional[datetime],
    now: datetime,
    grace_minutes: int = 30,
    lang: str = "en",
) -> Tuple[Optional[datetime], bool, str]:
    """Check whether a scheduled job is overdue compared to its schedule."""
    if schedule is None or schedule.kind in {"event", "none"}:
        return None, False, ""
    if last_run is None:
        return None, False, ""

    now_utc = now.astimezone(timezone.utc)
    last_utc = last_run.astimezone(timezone.utc)
    cutoff = now_utc - timedelta(minutes=grace_minutes)

    expected: Optional[datetime] = None
    if schedule.kind == "interval" and schedule.interval_seconds:
        expected = cutoff - timedelta(seconds=schedule.interval_seconds)
        if last_utc < expected:
            age = format_duration(now_utc - last_utc, lang=lang)
            every = format_duration(timedelta(seconds=schedule.interval_seconds), lang=lang)
            if lang == "zh":
                return expected, True, f"上次运行在 {age}前（计划每 {every} 一次）"
            return expected, True, f"Last ran {age} ago (scheduled every {every})"
        return expected, False, ""

    if schedule.kind == "cron" and schedule.cron_expr is not None:
        expected = previous_cron_trigger(schedule.cron_expr, cutoff)
    elif schedule.kind == "calendar" and schedule.calendar_entries:
        expected = previous_calendar_trigger(schedule.calendar_entries, cutoff)

    if expected is not None and last_utc < expected:
        age = format_duration(now_utc - last_utc, lang=lang)
        exp_str = format_timestamp(expected)
        if lang == "zh":
            return expected, True, f"应于 {exp_str} 运行，上次运行在 {age}前"
        return expected, True, f"Expected run at {exp_str}, last ran {age} ago"

    return expected, False, ""


def audit_jobs(
    launchd_dirs: Sequence[Path] = (),
    crontab_files: Sequence[Path] = (),
    status_files: Sequence[Path] = (),
    log_dirs: Sequence[Path] = (),
    base_dir: Optional[Path] = None,
    now: Optional[datetime] = None,
    grace_minutes: int = 30,
    lang: str = "en",
) -> AuditReport:
    """Run all checks across configured launchd directories and crontab files."""
    checked_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    jobs: List[JobConfig] = []

    for ldir in launchd_dirs:
        jobs.extend(load_launchd_dir(ldir, base_dir=base_dir))
    for cfile in crontab_files:
        jobs.extend(load_crontab_file(cfile, base_dir=base_dir))

    status_records, global_errors = load_status_files(status_files, base_dir=base_dir)
    results: List[JobCheckResult] = []

    for job in jobs:
        issues: List[Issue] = []

        for err in job.parse_errors:
            issues.append(
                Issue(
                    code="config_error",
                    severity="error",
                    job_id=job.job_id,
                    source=job.source_file,
                    message=err,
                )
            )

        if job.command:
            target_ok, target_detail = check_target_exists(job.command, base_dir=base_dir)
            if not target_ok and not job.disabled:
                issues.append(
                    Issue(
                        code="target_missing",
                        severity="error",
                        job_id=job.job_id,
                        source=job.source_file,
                        message=target_detail,
                    )
                )
        else:
            target_ok = None
            target_detail = "-"

        run_record = find_run_record(
            job, status_records=status_records, log_dirs=log_dirs, base_dir=base_dir
        )

        expected_last_run: Optional[datetime] = None
        overdue = False
        overdue_detail = ""

        if job.disabled:
            overall = "error" if issues else "disabled"
        else:
            if run_record.status == "failed":
                issues.append(
                    Issue(
                        code="last_run_failed",
                        severity="error",
                        job_id=job.job_id,
                        source=job.source_file,
                        message=run_record.summary,
                    )
                )
            elif run_record.status == "unknown" and not job.parse_errors:
                if lang == "zh":
                    if run_record.source == "none":
                        msg = "未找到状态文件或日志记录（不按正常放行）"
                    else:
                        msg = f"日志或状态记录无法判断成败（{run_record.summary}），不按正常放行"
                else:
                    msg = f"{run_record.summary} (not assumed healthy)"
                issues.append(
                    Issue(
                        code="status_unknown",
                        severity="warning",
                        job_id=job.job_id,
                        source=job.source_file,
                        message=msg,
                    )
                )
            elif (
                run_record.status == "ok"
                and run_record.last_run is None
                and not job.parse_errors
                and job.schedule is not None
                and job.schedule.kind in {"interval", "cron", "calendar"}
            ):
                msg = (
                    "缺少上次运行时间，无法判断是否超时（不按正常放行）"
                    if lang == "zh"
                    else "Missing last run timestamp; cannot verify schedule recency"
                )
                issues.append(
                    Issue(
                        code="status_unknown",
                        severity="warning",
                        job_id=job.job_id,
                        source=job.source_file,
                        message=msg,
                    )
                )

            if not job.parse_errors:
                expected_last_run, overdue, overdue_detail = check_overdue(
                    job.schedule,
                    run_record.last_run,
                    checked_at,
                    grace_minutes=grace_minutes,
                    lang=lang,
                )
                if overdue:
                    issues.append(
                        Issue(
                            code="overdue",
                            severity="error",
                            job_id=job.job_id,
                            source=job.source_file,
                            message=overdue_detail,
                        )
                    )

            if any(i.severity == "error" for i in issues):
                overall = "error"
            elif issues:
                overall = "warning"
            else:
                overall = "ok"

        results.append(
            JobCheckResult(
                job=job,
                target_ok=target_ok,
                target_detail=target_detail,
                run_record=run_record,
                expected_last_run=expected_last_run,
                overdue=overdue,
                overdue_detail=overdue_detail,
                issues=issues,
                overall=overall,
            )
        )

    return AuditReport(checked_at=checked_at, results=results, global_errors=global_errors)


def _escape_md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _issue_label(code: str, lang: str) -> str:
    labels_en = {
        "config_error": "Config error",
        "target_missing": "Missing target",
        "last_run_failed": "Last run failed",
        "overdue": "Overdue",
        "status_unknown": "Result unknown",
    }
    labels_zh = {
        "config_error": "配置错误",
        "target_missing": "程序缺失",
        "last_run_failed": "上次失败",
        "overdue": "超时未跑",
        "status_unknown": "结果不知道",
    }
    return (labels_zh if lang == "zh" else labels_en).get(code, code)


def _result_label(status: str, lang: str) -> str:
    if lang == "zh":
        return {"ok": "成功", "failed": "失败", "unknown": "不知道"}.get(status, "不知道")
    return {"ok": "ok", "failed": "failed", "unknown": "unknown"}.get(status, "unknown")


def _state_label(overall: str, lang: str) -> str:
    if lang == "zh":
        return {
            "ok": "正常",
            "error": "异常",
            "warning": "待确认",
            "disabled": "已停用",
        }.get(overall, overall)
    return {
        "ok": "OK",
        "error": "FAIL",
        "warning": "WARN",
        "disabled": "DISABLED",
    }.get(overall, overall)


def render_markdown_report(report: AuditReport, lang: str = "en") -> str:
    """Render a one-page Markdown review report with problems first."""
    total = len(report.results)
    ok_count = sum(1 for r in report.results if r.overall == "ok")
    disabled_count = sum(1 for r in report.results if r.overall == "disabled")
    problem_jobs = sum(1 for r in report.results if r.overall in {"error", "warning"})
    all_issues = report.issues

    lines: List[str] = []
    if lang == "zh":
        lines.append("# 定时程序每周复查报告")
        lines.append("")
        lines.append(f"- 复查时间：{format_timestamp(report.checked_at)}")
        lines.append(
            f"- 概览：共 {total} 个定时程序｜正常 {ok_count}｜需处理 {problem_jobs}｜已停用 {disabled_count}"
        )
        verdict = "发现问题（退出码 1）" if report.has_problems else "全部正常（退出码 0）"
        lines.append(f"- 结论：{verdict}")
        lines.append("")
        lines.append(f"## 需要处理的问题（{len(all_issues)}）")
        lines.append("")
        if not all_issues:
            lines.append("未发现问题，全部启用的定时程序状态正常。")
        else:
            lines.append("| 程序 | 来源 | 问题类型 | 说明 |")
            lines.append("| --- | --- | --- | --- |")
            for issue in all_issues:
                lines.append(
                    f"| `{_escape_md(issue.job_id)}` | `{_escape_md(issue.source)}` | "
                    f"{_issue_label(issue.code, 'zh')} | {_escape_md(issue.message)} |"
                )
        lines.append("")
        lines.append(f"## 全部已登记定时程序（{total}）")
        lines.append("")
        if not report.results:
            lines.append("未在指定位置找到任何定时程序。")
        else:
            lines.append("| 程序 | 来源 | 计划 | 目标程序 | 上次运行 | 上次结果 | 状态 |")
            lines.append("| --- | --- | --- | --- | --- | --- | --- |")
            for item in report.results:
                sched = item.job.schedule.description if item.job.schedule else "-"
                if item.target_ok is True:
                    prog = f"存在 ({item.target_detail})"
                elif item.target_ok is False:
                    prog = f"缺失 ({item.target_detail})"
                else:
                    prog = "-"
                last_run = format_timestamp(item.run_record.last_run)
                last_res = (
                    "-"
                    if item.job.disabled and item.run_record.status == "unknown"
                    else _result_label(item.run_record.status, "zh")
                )
                lines.append(
                    f"| `{_escape_md(item.job.job_id)}` | `{_escape_md(item.job.source_file)}` | "
                    f"{_escape_md(sched)} | {_escape_md(prog)} | {last_run} | {last_res} | "
                    f"{_state_label(item.overall, 'zh')} |"
                )
    else:
        lines.append("# Scheduled Jobs Weekly Review")
        lines.append("")
        lines.append(f"- Checked at: {format_timestamp(report.checked_at)}")
        lines.append(
            f"- Summary: {total} jobs total | {ok_count} ok | {problem_jobs} need attention | {disabled_count} disabled"
        )
        verdict = "ISSUES FOUND (exit code 1)" if report.has_problems else "ALL CLEAR (exit code 0)"
        lines.append(f"- Verdict: {verdict}")
        lines.append("")
        lines.append(f"## Problems to Fix ({len(all_issues)})")
        lines.append("")
        if not all_issues:
            lines.append("No issues found. All active scheduled jobs are healthy.")
        else:
            lines.append("| Job | Source | Issue | Detail |")
            lines.append("| --- | --- | --- | --- |")
            for issue in all_issues:
                lines.append(
                    f"| `{_escape_md(issue.job_id)}` | `{_escape_md(issue.source)}` | "
                    f"{_issue_label(issue.code, 'en')} | {_escape_md(issue.message)} |"
                )
        lines.append("")
        lines.append(f"## All Registered Jobs ({total})")
        lines.append("")
        if not report.results:
            lines.append("No scheduled jobs found in the configured paths.")
        else:
            lines.append("| Job | Source | Schedule | Program | Last Run | Last Result | State |")
            lines.append("| --- | --- | --- | --- | --- | --- | --- |")
            for item in report.results:
                sched = item.job.schedule.description if item.job.schedule else "-"
                if item.target_ok is True:
                    prog = f"found ({item.target_detail})"
                elif item.target_ok is False:
                    prog = f"missing ({item.target_detail})"
                else:
                    prog = "-"
                last_run = format_timestamp(item.run_record.last_run)
                last_res = (
                    "-"
                    if item.job.disabled and item.run_record.status == "unknown"
                    else _result_label(item.run_record.status, "en")
                )
                lines.append(
                    f"| `{_escape_md(item.job.job_id)}` | `{_escape_md(item.job.source_file)}` | "
                    f"{_escape_md(sched)} | {_escape_md(prog)} | {last_run} | {last_res} | "
                    f"{_state_label(item.overall, 'en')} |"
                )
    lines.append("")
    return "\n".join(lines)


def render_json_report(report: AuditReport) -> str:
    payload = {
        "checked_at": report.checked_at.isoformat(),
        "has_problems": report.has_problems,
        "issue_count": len(report.issues),
        "issues": [
            {
                "code": i.code,
                "severity": i.severity,
                "job_id": i.job_id,
                "source": i.source,
                "message": i.message,
            }
            for i in report.issues
        ],
        "jobs": [
            {
                "job_id": r.job.job_id,
                "source_type": r.job.source_type,
                "source_file": r.job.source_file,
                "disabled": r.job.disabled,
                "schedule": r.job.schedule.description if r.job.schedule else None,
                "target_ok": r.target_ok,
                "target_detail": r.target_detail,
                "last_run": r.run_record.last_run.isoformat() if r.run_record.last_run else None,
                "last_result": r.run_record.status,
                "last_result_source": r.run_record.source,
                "overdue": r.overdue,
                "overall": r.overall,
            }
            for r in report.results
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="schedule_check.py",
        description=(
            "Audit scheduled jobs from macOS launchd plist directories and crontab "
            "text files, then output a one-page Markdown report."
        ),
    )
    parser.add_argument(
        "--launchd-dir",
        action="append",
        default=[],
        help="Directory containing macOS launchd .plist files (repeatable).",
    )
    parser.add_argument(
        "--crontab",
        action="append",
        default=[],
        help="Path to a crontab text file (repeatable).",
    )
    parser.add_argument(
        "--status-file",
        action="append",
        default=[],
        help="Path to a JSON status file with last run results (repeatable).",
    )
    parser.add_argument(
        "--log-dir",
        action="append",
        default=[],
        help="Directory containing per-job .log or .json run logs (repeatable).",
    )
    parser.add_argument(
        "--base-dir",
        default=".",
        help="Base directory for resolving relative program and log paths (default: .).",
    )
    parser.add_argument(
        "--now",
        default=None,
        help="Override current time in ISO-8601 format, e.g. 2026-12-01T12:00:00Z.",
    )
    parser.add_argument(
        "--grace-minutes",
        type=int,
        default=30,
        help="Grace window in minutes after a scheduled run before flagging overdue (default: 30).",
    )
    parser.add_argument(
        "--lang",
        choices=["en", "zh"],
        default="en",
        help="Report language: en (default) or zh.",
    )
    parser.add_argument(
        "--format",
        choices=["markdown", "json"],
        default="markdown",
        help="Output format: markdown (default) or json.",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Write the report to this file path instead of stdout.",
    )
    return parser


def main(
    argv: Optional[Sequence[str]] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
) -> int:
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.launchd_dir and not args.crontab:
        err.write("Error: provide at least one --launchd-dir or --crontab input.\n")
        return 2

    if args.grace_minutes < 0:
        err.write("Error: --grace-minutes must be >= 0.\n")
        return 2

    now_dt: Optional[datetime] = None
    if args.now is not None:
        now_dt = parse_timestamp(args.now)
        if now_dt is None:
            err.write(f"Error: invalid --now timestamp '{args.now}'.\n")
            return 2

    base_dir = Path(args.base_dir)
    launchd_dirs: List[Path] = []
    for raw in args.launchd_dir:
        p = Path(raw)
        if not p.is_dir():
            err.write(f"Error: --launchd-dir not found or not a directory: {raw}\n")
            return 2
        launchd_dirs.append(p)

    crontab_files: List[Path] = []
    for raw in args.crontab:
        p = Path(raw)
        if not p.is_file():
            err.write(f"Error: --crontab file not found: {raw}\n")
            return 2
        crontab_files.append(p)

    status_files: List[Path] = []
    for raw in args.status_file:
        p = Path(raw)
        if not p.is_file():
            err.write(f"Error: --status-file not found: {raw}\n")
            return 2
        status_files.append(p)

    log_dirs: List[Path] = []
    for raw in args.log_dir:
        p = Path(raw)
        if not p.is_dir():
            err.write(f"Error: --log-dir not found or not a directory: {raw}\n")
            return 2
        log_dirs.append(p)

    report = audit_jobs(
        launchd_dirs=launchd_dirs,
        crontab_files=crontab_files,
        status_files=status_files,
        log_dirs=log_dirs,
        base_dir=base_dir,
        now=now_dt,
        grace_minutes=args.grace_minutes,
        lang=args.lang,
    )

    rendered = (
        render_json_report(report)
        if args.format == "json"
        else render_markdown_report(report, lang=args.lang)
    )

    if args.output:
        output = Path(args.output).expanduser()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered, encoding="utf-8")
    else:
        out.write(rendered)

    return 1 if report.has_problems else 0


if __name__ == "__main__":
    sys.exit(main())
