#!/usr/bin/env python3
"""Quota-aware task dispatch and independent review CLI (minimal edition).

Manages a local append-only JSONL task ledger with a fixed state machine:
    queued -> working -> review -> done / stopped

Security rule:
    Only invokes configured official CLI tools or local mock adapters.
    Never reads, stores, or forwards login credentials or API secrets.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

VALID_STATUSES = ("queued", "working", "review", "done", "stopped")
VALID_VERDICTS = ("pass", "fail", "unclear")

ALLOWED_TRANSITIONS = {
    None: {"queued"},
    "queued": {"working"},
    "working": {"review"},
    "review": {"done", "queued", "stopped"},
    "done": set(),
    "stopped": set(),
}

FORBIDDEN_SECRET_KEYS = {
    "api_key",
    "apikey",
    "token",
    "access_token",
    "refresh_token",
    "secret",
    "client_secret",
    "password",
    "passwd",
    "cookie",
    "cookies",
    "credential",
    "credentials",
    "auth_header",
    "authorization",
    "session_key",
    "private_key",
}

SENSITIVE_ENV_MARKERS = (
    "KEY",
    "TOKEN",
    "SECRET",
    "PASSWORD",
    "PASSWD",
    "COOKIE",
    "CREDENTIAL",
    "AUTH",
    "SESSION",
    "PRIVATE",
    "BEARER",
    "OAUTH",
)

VAGUE_EXACT_EN = {
    "done",
    "complete",
    "completed",
    "finished",
    "ok",
    "okay",
    "fine",
    "good",
    "nice",
    "great",
    "better",
    "improve",
    "works",
    "it works",
    "working",
    "lgtm",
    "looks good",
    "looks good to me",
    "do well",
    "do it well",
    "make it good",
    "make it work",
    "make it better",
    "make it clean",
    "clean code",
    "high quality",
    "best effort",
    "as expected",
    "as requested",
    "no issues",
    "no bugs",
    "fix it",
    "tbd",
    "todo",
    "n/a",
    "na",
    "none",
    "pass",
    "passed",
    "success",
}

VAGUE_EXACT_ZH = {
    "好",
    "不错",
    "可以",
    "行",
    "做好",
    "做完",
    "完成",
    "搞定",
    "看着办",
    "没问题",
    "没毛病",
    "正常",
    "质量高",
    "尽量好",
    "按要求做",
    "能用就行",
    "差不多",
    "完善",
    "优化一下",
    "改好",
    "修好",
    "待定",
    "无",
    "略",
    "符合预期",
    "通过",
    "成功",
}

VAGUE_PHRASE_PATTERNS = [
    r"\b(?:just|simply|please|make sure it|should be|must be|try to|as much as possible)\b",
    r"\b(?:good|nice|great|clean|neat|proper|well|better|fine|okay|ok|high quality|best effort)\b",
    r"(?:尽量|尽可能|看着办|差不多|比较好|更好|优雅一点|干净一点|没问题|按要求|能用就行|质量高|优化一下|完善一下)",
]

VERIFIABLE_SIGNAL_RE = re.compile(
    r"(?:"
    r"\d+"
    r"|==|!=|>=|<="
    r"|\.[A-Za-z0-9]{1,8}\b"
    r"|--[A-Za-z0-9_-]+"
    r"|/[A-Za-z0-9_.-]+"
    r"|\b(?:exit|code|pass|passes|passed|fail|fails|failed|reject|rejects|rejected|"
    r"return|returns|output|outputs|print|prints|write|writes|written|create|creates|"
    r"append|appends|contain|contains|include|includes|match|matches|equal|equals|"
    r"status|state|error|test|tests|unittest|pytest|file|files|json|jsonl|stdout|"
    r"stderr|line|lines|count|field|key|verify|verified|stop|stopped|queued|review|done)\b"
    r"|(?:通过|退出码|状态|输出|包含|文件|拒绝|拒收|报错|返回|生成|写入|追加|记录|"
    r"匹配|等于|不少于|不超过|大于|小于|测试|字段|行数|校验|检查|验证|一致|停下|退回|目录|路径)"
    r")",
    re.IGNORECASE,
)


class DispatchError(Exception):
    """Domain or validation error raised by dispatch operations."""


@dataclass(frozen=True)
class PoolConfig:
    id: str
    family: str
    quota_file: Path
    stop_line: float
    priority: int = 100
    worker_command: List[str] = field(default_factory=list)
    reviewer_command: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class AppConfig:
    config_dir: Path
    ledger_path: Path
    default_stop_line: float
    default_max_attempts: int
    pools: Dict[str, PoolConfig]


@dataclass(frozen=True)
class QuotaReading:
    pool_id: str
    family: str
    status: str  # "eligible" | "below_stop_line" | "unknown"
    remaining_pct: Optional[float]
    stop_line: float
    quota_file: str
    reason: str
    priority: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pool_id": self.pool_id,
            "family": self.family,
            "status": self.status,
            "remaining_pct": self.remaining_pct,
            "stop_line": self.stop_line,
            "quota_file": self.quota_file,
            "reason": self.reason,
            "priority": self.priority,
        }


@dataclass
class TaskState:
    task_id: str
    title: str
    criteria: List[str]
    status: str
    max_attempts: int
    attempt: int = 0
    fail_count: int = 0
    picked_worker: Optional[str] = None
    picked_worker_family: Optional[str] = None
    worker_id: Optional[str] = None
    worker_family: Optional[str] = None
    artifact_path: Optional[str] = None
    raw_output_path: Optional[str] = None
    raw_output_sha256: Optional[str] = None
    delivery_summary: Optional[str] = None
    reviewer_id: Optional[str] = None
    reviewer_family: Optional[str] = None
    last_verdict: Optional[str] = None
    last_verdict_note: Optional[str] = None
    stop_reason: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    history: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self, include_history: bool = True) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "task_id": self.task_id,
            "title": self.title,
            "criteria": list(self.criteria),
            "status": self.status,
            "attempt": self.attempt,
            "max_attempts": self.max_attempts,
            "fail_count": self.fail_count,
            "picked_worker": self.picked_worker,
            "picked_worker_family": self.picked_worker_family,
            "worker_id": self.worker_id,
            "worker_family": self.worker_family,
            "artifact_path": self.artifact_path,
            "raw_output_path": self.raw_output_path,
            "raw_output_sha256": self.raw_output_sha256,
            "delivery_summary": self.delivery_summary,
            "reviewer_id": self.reviewer_id,
            "reviewer_family": self.reviewer_family,
            "last_verdict": self.last_verdict,
            "last_verdict_note": self.last_verdict_note,
            "stop_reason": self.stop_reason,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }
        if include_history:
            data["history"] = list(self.history)
        return data


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _check_no_secret_keys(obj: Any, path: str = "root") -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            key_lower = str(key).strip().lower()
            if key_lower in FORBIDDEN_SECRET_KEYS:
                raise DispatchError(
                    f"Config rejected at {path}.{key}: secret or credential keys are forbidden. "
                    "Only invoke official local CLI programs."
                )
            _check_no_secret_keys(value, f"{path}.{key}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _check_no_secret_keys(item, f"{path}[{idx}]")


def load_config(config_path: Path) -> AppConfig:
    if not config_path.is_file():
        raise DispatchError(f"Config file not found: {config_path}")
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DispatchError(f"Failed to read config {config_path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise DispatchError("Config root must be a JSON object.")

    _check_no_secret_keys(raw)

    config_dir = config_path.resolve().parent
    ledger_raw = raw.get("ledger_path", "tasks.jsonl")
    if not isinstance(ledger_raw, str) or not ledger_raw.strip():
        raise DispatchError("Config 'ledger_path' must be a non-empty string.")
    ledger_path = Path(ledger_raw)
    if not ledger_path.is_absolute():
        ledger_path = (config_dir / ledger_path).resolve()

    default_stop_line = _parse_percentage(
        raw.get("default_stop_line", 20.0), "default_stop_line"
    )
    default_max_attempts = raw.get("default_max_attempts", 2)
    if (
        isinstance(default_max_attempts, bool)
        or not isinstance(default_max_attempts, int)
        or default_max_attempts < 1
    ):
        raise DispatchError("Config 'default_max_attempts' must be a positive integer.")

    raw_pools = raw.get("pools")
    if not isinstance(raw_pools, list) or not raw_pools:
        raise DispatchError("Config 'pools' must be a non-empty list.")

    pools: Dict[str, PoolConfig] = {}
    for entry in raw_pools:
        if not isinstance(entry, dict):
            raise DispatchError("Each pool entry must be a JSON object.")
        pool_id = entry.get("id")
        family = entry.get("family")
        quota_raw = entry.get("quota_file")
        if not isinstance(pool_id, str) or not pool_id.strip():
            raise DispatchError("Each pool must have a non-empty string 'id'.")
        if pool_id in pools:
            raise DispatchError(f"Duplicate pool id in config: {pool_id}")
        if not isinstance(family, str) or not family.strip():
            raise DispatchError(f"Pool '{pool_id}' must have a non-empty string 'family'.")
        if not isinstance(quota_raw, str) or not quota_raw.strip():
            raise DispatchError(
                f"Pool '{pool_id}' must have a non-empty string 'quota_file'."
            )

        quota_path = Path(quota_raw)
        if not quota_path.is_absolute():
            quota_path = (config_dir / quota_path).resolve()

        stop_line = _parse_percentage(
            entry.get("stop_line", default_stop_line), f"pools[{pool_id}].stop_line"
        )
        priority = entry.get("priority", 100)
        if isinstance(priority, bool) or not isinstance(priority, int):
            raise DispatchError(f"Pool '{pool_id}' priority must be an integer.")

        worker_cmd = _parse_command_list(
            entry.get("worker_command", []), f"pools[{pool_id}].worker_command"
        )
        reviewer_cmd = _parse_command_list(
            entry.get("reviewer_command", []), f"pools[{pool_id}].reviewer_command"
        )
        pools[pool_id] = PoolConfig(
            id=pool_id,
            family=family,
            quota_file=quota_path,
            stop_line=stop_line,
            priority=priority,
            worker_command=worker_cmd,
            reviewer_command=reviewer_cmd,
        )

    return AppConfig(
        config_dir=config_dir,
        ledger_path=ledger_path,
        default_stop_line=default_stop_line,
        default_max_attempts=default_max_attempts,
        pools=pools,
    )


def _parse_percentage(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DispatchError(f"Config '{field_name}' must be a number between 0 and 100.")
    num = float(value)
    if math.isnan(num) or math.isinf(num) or num < 0.0 or num > 100.0:
        raise DispatchError(f"Config '{field_name}' must be between 0 and 100.")
    return num


def _parse_command_list(value: Any, field_name: str) -> List[str]:
    if not isinstance(value, list) or any(not isinstance(x, str) or not x for x in value):
        raise DispatchError(f"Config '{field_name}' must be a list of non-empty strings.")
    return list(value)


def validate_criteria(criteria_list: Sequence[str]) -> List[str]:
    """Reject missing, empty, or vague boilerplate acceptance criteria."""
    if not criteria_list:
        raise DispatchError(
            "Acceptance criteria required: pass at least one concrete --criteria item."
        )

    cleaned: List[str] = []
    for idx, raw_item in enumerate(criteria_list, start=1):
        item = raw_item.strip() if isinstance(raw_item, str) else ""
        if not item:
            raise DispatchError(f"Criteria #{idx} is empty.")

        norm = re.sub(r"[\s,.;:!?。，、；：！？\"'()\[\]{}]+", " ", item).strip().lower()
        norm_compact = re.sub(r"\s+", "", norm)
        if norm in VAGUE_EXACT_EN or norm_compact in VAGUE_EXACT_ZH:
            raise DispatchError(
                f"Criteria #{idx} rejected as vague boilerplate: {item!r}. "
                "State a verifiable check (exit code, file path, test result, or exact output)."
            )

        # Strip vague filler phrases and check remaining substance.
        stripped = item
        for pat in VAGUE_PHRASE_PATTERNS:
            stripped = re.sub(pat, " ", stripped, flags=re.IGNORECASE)
        stripped = re.sub(r"[\s,.;:!?。，、；：！？\"'()\[\]{}]+", " ", stripped).strip()

        cjk_chars = re.findall(r"[\u4e00-\u9fff]", stripped)
        en_words = re.findall(r"[A-Za-z0-9_./-]+", stripped)
        if cjk_chars:
            effective_len = len(cjk_chars) + sum(len(w) for w in en_words)
            if effective_len < 8:
                raise DispatchError(
                    f"Criteria #{idx} is too short or vague: {item!r}. "
                    "Include concrete, verifiable acceptance conditions."
                )
        else:
            effective_chars = sum(len(w) for w in en_words)
            if len(en_words) < 4 or effective_chars < 15:
                raise DispatchError(
                    f"Criteria #{idx} is too short or vague: {item!r}. "
                    "Include at least a concrete check (command, file, count, or expected output)."
                )

        if not VERIFIABLE_SIGNAL_RE.search(item):
            raise DispatchError(
                f"Criteria #{idx} lacks a verifiable condition: {item!r}. "
                "Specify an observable outcome such as exit code 0, a file to produce, "
                "a passing test, or a required output field."
            )

        cleaned.append(item)

    return cleaned


def read_quota(pool: PoolConfig) -> QuotaReading:
    """Read a pool's quota JSON.

    Unreadable or malformed quota files are marked 'unknown' with remaining_pct=None:
    never treated as 0 and never treated as 100.
    """
    qpath = pool.quota_file
    if not qpath.is_file():
        return QuotaReading(
            pool_id=pool.id,
            family=pool.family,
            status="unknown",
            remaining_pct=None,
            stop_line=pool.stop_line,
            quota_file=str(qpath),
            reason="quota file unreadable or missing (not treated as 0 or 100)",
            priority=pool.priority,
        )

    try:
        data = json.loads(qpath.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return QuotaReading(
            pool_id=pool.id,
            family=pool.family,
            status="unknown",
            remaining_pct=None,
            stop_line=pool.stop_line,
            quota_file=str(qpath),
            reason=f"quota JSON unreadable ({exc}); not treated as 0 or 100",
            priority=pool.priority,
        )

    if not isinstance(data, dict):
        return QuotaReading(
            pool_id=pool.id,
            family=pool.family,
            status="unknown",
            remaining_pct=None,
            stop_line=pool.stop_line,
            quota_file=str(qpath),
            reason="quota JSON root is not an object (not treated as 0 or 100)",
            priority=pool.priority,
        )

    pct: Optional[float] = None
    if "remaining_pct" in data and data["remaining_pct"] is not None:
        raw_pct = data["remaining_pct"]
        if not isinstance(raw_pct, bool) and isinstance(raw_pct, (int, float)):
            val = float(raw_pct)
            if not (math.isnan(val) or math.isinf(val)) and 0.0 <= val <= 100.0:
                pct = round(val, 2)
    elif "remaining" in data and "limit" in data:
        rem = data["remaining"]
        lim = data["limit"]
        if (
            not isinstance(rem, bool)
            and not isinstance(lim, bool)
            and isinstance(rem, (int, float))
            and isinstance(lim, (int, float))
        ):
            rem_f, lim_f = float(rem), float(lim)
            if (
                not (math.isnan(rem_f) or math.isinf(rem_f) or math.isnan(lim_f) or math.isinf(lim_f))
                and lim_f > 0.0
                and 0.0 <= rem_f <= lim_f
            ):
                pct = round((rem_f / lim_f) * 100.0, 2)

    if pct is None:
        return QuotaReading(
            pool_id=pool.id,
            family=pool.family,
            status="unknown",
            remaining_pct=None,
            stop_line=pool.stop_line,
            quota_file=str(qpath),
            reason="quota value missing or invalid (not treated as 0 or 100)",
            priority=pool.priority,
        )

    if pct < pool.stop_line:
        return QuotaReading(
            pool_id=pool.id,
            family=pool.family,
            status="below_stop_line",
            remaining_pct=pct,
            stop_line=pool.stop_line,
            quota_file=str(qpath),
            reason=f"remaining {pct:.2f}% is below stop line {pool.stop_line:.2f}%",
            priority=pool.priority,
        )

    return QuotaReading(
        pool_id=pool.id,
        family=pool.family,
        status="eligible",
        remaining_pct=pct,
        stop_line=pool.stop_line,
        quota_file=str(qpath),
        reason=f"eligible ({pct:.2f}% >= stop line {pool.stop_line:.2f}%)",
        priority=pool.priority,
    )


def select_pool(
    config: AppConfig,
    exclude_family: Optional[str] = None,
) -> Tuple[Optional[QuotaReading], List[Dict[str, Any]]]:
    """Evaluate all configured pools and pick the eligible one with highest quota."""
    diagnostics: List[Dict[str, Any]] = []
    eligible: List[QuotaReading] = []

    for pool in config.pools.values():
        if exclude_family is not None and pool.family == exclude_family:
            diagnostics.append(
                {
                    "pool_id": pool.id,
                    "family": pool.family,
                    "status": "excluded_same_family",
                    "remaining_pct": None,
                    "stop_line": pool.stop_line,
                    "quota_file": str(pool.quota_file),
                    "reason": f"same model family '{pool.family}' cannot review its own work",
                    "priority": pool.priority,
                }
            )
            continue

        reading = read_quota(pool)
        diagnostics.append(reading.to_dict())
        if reading.status == "eligible":
            eligible.append(reading)

    if not eligible:
        return None, diagnostics

    # Highest remaining percentage first; tie-break by lower priority number, then pool_id.
    eligible.sort(
        key=lambda r: (
            -(r.remaining_pct if r.remaining_pct is not None else -1.0),
            r.priority,
            r.pool_id,
        )
    )
    return eligible[0], diagnostics


def _assert_transition(current: Optional[str], target: str, action: str) -> None:
    allowed = ALLOWED_TRANSITIONS.get(current, set())
    if target not in allowed:
        cur_label = current if current is not None else "<none>"
        raise DispatchError(
            f"Illegal state transition on '{action}': {cur_label} -> {target}."
        )


def read_ledger_events(ledger_path: Path) -> List[Dict[str, Any]]:
    if not ledger_path.exists():
        return []
    if not ledger_path.is_file():
        raise DispatchError(f"Ledger path is not a file: {ledger_path}")

    events: List[Dict[str, Any]] = []
    text = ledger_path.read_text(encoding="utf-8")
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise DispatchError(
                f"Corrupted JSONL in ledger {ledger_path} line {line_no}: {exc}"
            ) from exc
        if not isinstance(item, dict):
            raise DispatchError(
                f"Ledger entry on line {line_no} must be a JSON object."
            )
        events.append(item)
    return events


def append_ledger_event(
    ledger_path: Path, event_type: str, task_id: str, data: Dict[str, Any]
) -> Dict[str, Any]:
    """Append a single immutable event line to the ledger file."""
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    existing = read_ledger_events(ledger_path)
    seq = len(existing) + 1
    record = {
        "seq": seq,
        "timestamp": utc_now_iso(),
        "event": event_type,
        "task_id": task_id,
        "data": data,
    }
    line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    with ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(line)
    return record


def replay_ledger(ledger_path: Path) -> Dict[str, TaskState]:
    """Rebuild current task states by replaying the append-only event log."""
    events = read_ledger_events(ledger_path)
    tasks: Dict[str, TaskState] = {}

    for ev in events:
        ev_type = ev.get("event")
        task_id = ev.get("task_id")
        data = ev.get("data", {})
        ts = ev.get("timestamp")
        if not isinstance(task_id, str) or not isinstance(data, dict):
            raise DispatchError(f"Malformed event in ledger: {ev}")

        if ev_type == "task_created":
            if task_id in tasks:
                raise DispatchError(f"Duplicate task_created event for {task_id}")
            _assert_transition(None, "queued", "new")
            task = TaskState(
                task_id=task_id,
                title=str(data["title"]),
                criteria=list(data["criteria"]),
                status="queued",
                max_attempts=int(data["max_attempts"]),
                created_at=ts,
                updated_at=ts,
            )
            task.history.append(ev)
            tasks[task_id] = task

        elif ev_type == "worker_picked":
            task = _require_task(tasks, task_id)
            if task.status != "queued":
                raise DispatchError(
                    f"Ledger error: worker_picked requires queued, got {task.status}"
                )
            task.picked_worker = data.get("pool_id")
            task.picked_worker_family = data.get("family")
            task.updated_at = ts
            task.history.append(ev)

        elif ev_type == "task_started":
            task = _require_task(tasks, task_id)
            _assert_transition(task.status, "working", "start")
            task.status = "working"
            task.attempt = int(data["attempt"])
            task.worker_id = str(data["worker_id"])
            task.worker_family = str(data["worker_family"])
            task.picked_worker = None
            task.picked_worker_family = None
            task.artifact_path = None
            task.raw_output_path = None
            task.raw_output_sha256 = None
            task.delivery_summary = None
            task.reviewer_id = None
            task.reviewer_family = None
            task.updated_at = ts
            task.history.append(ev)

        elif ev_type == "task_delivered":
            task = _require_task(tasks, task_id)
            _assert_transition(task.status, "review", "deliver")
            task.status = "review"
            task.artifact_path = str(data["artifact_path"])
            task.raw_output_path = str(data["raw_output_path"])
            task.raw_output_sha256 = data.get("raw_output_sha256")
            task.delivery_summary = data.get("summary")
            task.updated_at = ts
            task.history.append(ev)

        elif ev_type == "reviewer_picked":
            task = _require_task(tasks, task_id)
            if task.status != "review":
                raise DispatchError(
                    f"Ledger error: reviewer_picked requires review, got {task.status}"
                )
            task.reviewer_id = str(data["reviewer_id"])
            task.reviewer_family = str(data["reviewer_family"])
            task.updated_at = ts
            task.history.append(ev)

        elif ev_type == "verdict_recorded":
            task = _require_task(tasks, task_id)
            next_status = str(data["next_status"])
            _assert_transition(task.status, next_status, "verdict")
            task.status = next_status
            task.reviewer_id = str(data["reviewer_id"])
            task.reviewer_family = str(data["reviewer_family"])
            task.last_verdict = str(data["result"])
            task.last_verdict_note = str(data["note"])
            task.fail_count = int(data["fail_count"])
            task.stop_reason = data.get("stop_reason")
            task.updated_at = ts
            task.history.append(ev)

        else:
            raise DispatchError(f"Unknown event type in ledger: {ev_type}")

    return tasks


def _require_task(tasks: Dict[str, TaskState], task_id: str) -> TaskState:
    if task_id not in tasks:
        raise DispatchError(f"Task not found: {task_id}")
    return tasks[task_id]


def next_task_id(tasks: Dict[str, TaskState]) -> str:
    max_num = 0
    for tid in tasks:
        m = re.fullmatch(r"T-(\d+)", tid)
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"T-{max_num + 1:03d}"


def build_safe_env() -> Dict[str, str]:
    """Construct a sanitized environment that strips credential/secret variables."""
    env: Dict[str, str] = {}
    for key, value in os.environ.items():
        upper = key.upper()
        if any(marker in upper for marker in SENSITIVE_ENV_MARKERS):
            continue
        env[key] = value
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def run_adapter_command(
    command_template: Sequence[str],
    placeholders: Dict[str, str],
    cwd: Path,
) -> Dict[str, Any]:
    if not command_template:
        raise DispatchError("Adapter command is not configured for this pool.")

    rendered: List[str] = []
    for part in command_template:
        try:
            rendered.append(part.format(**placeholders))
        except KeyError as exc:
            raise DispatchError(f"Unknown placeholder {exc} in adapter command.") from exc

    proc = subprocess.run(
        rendered,
        cwd=str(cwd),
        env=build_safe_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise DispatchError(
            f"Adapter command failed (exit {proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
        )
    stdout = proc.stdout.strip()
    try:
        parsed = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise DispatchError(
            f"Adapter command did not return valid JSON on stdout: {stdout!r}"
        ) from exc
    if not isinstance(parsed, dict):
        raise DispatchError("Adapter JSON output must be an object.")
    return parsed


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# ---- Domain operations ----

def cmd_new(
    config: AppConfig,
    ledger_path: Path,
    title: str,
    criteria: Sequence[str],
    task_id: Optional[str] = None,
    max_attempts: Optional[int] = None,
) -> Dict[str, Any]:
    clean_title = title.strip() if isinstance(title, str) else ""
    if not clean_title:
        raise DispatchError("Task --title must be non-empty.")

    validated_criteria = validate_criteria(criteria)

    attempts_limit = (
        config.default_max_attempts if max_attempts is None else max_attempts
    )
    if isinstance(attempts_limit, bool) or not isinstance(attempts_limit, int) or attempts_limit < 1:
        raise DispatchError("--max-attempts must be a positive integer.")

    tasks = replay_ledger(ledger_path)
    tid = task_id.strip() if task_id else next_task_id(tasks)
    if not tid:
        raise DispatchError("Task ID cannot be blank.")
    if tid in tasks:
        raise DispatchError(f"Task ID already exists: {tid}")

    _assert_transition(None, "queued", "new")
    append_ledger_event(
        ledger_path,
        "task_created",
        tid,
        {
            "title": clean_title,
            "criteria": validated_criteria,
            "max_attempts": attempts_limit,
        },
    )
    updated = replay_ledger(ledger_path)[tid]
    return updated.to_dict(include_history=False)


def cmd_pick(
    config: AppConfig,
    ledger_path: Path,
    task_id: Optional[str] = None,
    exclude_family: Optional[str] = None,
) -> Dict[str, Any]:
    if task_id is not None:
        tasks = replay_ledger(ledger_path)
        task = _require_task(tasks, task_id)
        if task.status != "queued":
            raise DispatchError(
                f"Cannot pick worker for task {task_id} in status '{task.status}'; expected 'queued'."
            )

    chosen, diagnostics = select_pool(config, exclude_family=exclude_family)
    if chosen is None:
        summary = "; ".join(
            f"{d['pool_id']}({d['family']}): {d['status']}" for d in diagnostics
        )
        raise DispatchError(f"No eligible worker pool available. Checked: {summary}")

    if task_id is not None:
        append_ledger_event(
            ledger_path,
            "worker_picked",
            task_id,
            {
                "pool_id": chosen.pool_id,
                "family": chosen.family,
                "remaining_pct": chosen.remaining_pct,
                "stop_line": chosen.stop_line,
            },
        )

    return {
        "task_id": task_id,
        "selected": chosen.to_dict(),
        "candidates": diagnostics,
    }


def cmd_start(
    config: AppConfig,
    ledger_path: Path,
    task_id: str,
    worker_id: Optional[str] = None,
    run_adapter: bool = False,
    work_dir: Optional[str] = None,
) -> Dict[str, Any]:
    tasks = replay_ledger(ledger_path)
    task = _require_task(tasks, task_id)
    _assert_transition(task.status, "working", "start")

    resolved_worker = worker_id or task.picked_worker
    if not resolved_worker:
        raise DispatchError(
            f"No worker specified for {task_id}. Run 'pick --task {task_id}' first or pass --worker."
        )
    if resolved_worker not in config.pools:
        raise DispatchError(f"Unknown worker pool: {resolved_worker}")

    pool = config.pools[resolved_worker]
    reading = read_quota(pool)
    if reading.status != "eligible":
        raise DispatchError(
            f"Worker pool '{pool.id}' is not eligible ({reading.status}): {reading.reason}"
        )

    next_attempt = task.attempt + 1
    if next_attempt > task.max_attempts:
        raise DispatchError(
            f"Task {task_id} already reached max attempts ({task.max_attempts})."
        )

    append_ledger_event(
        ledger_path,
        "task_started",
        task_id,
        {
            "attempt": next_attempt,
            "worker_id": pool.id,
            "worker_family": pool.family,
            "remaining_pct": reading.remaining_pct,
            "stop_line": reading.stop_line,
        },
    )

    updated = replay_ledger(ledger_path)[task_id]
    result: Dict[str, Any] = {"task": updated.to_dict(include_history=False)}

    if run_adapter:
        if work_dir:
            out_dir = Path(work_dir).resolve()
            out_dir.mkdir(parents=True, exist_ok=True)
        else:
            out_dir = Path(
                tempfile.mkdtemp(prefix=f"dispatch-work-{task_id}-a{next_attempt}-")
            )
        adapter_out = run_adapter_command(
            pool.worker_command,
            {
                "pool_id": pool.id,
                "family": pool.family,
                "task_id": task_id,
                "title": updated.title,
                "attempt": str(next_attempt),
                "work_dir": str(out_dir),
            },
            cwd=config.config_dir,
        )
        result["adapter_output"] = adapter_out

    return result


def cmd_deliver(
    ledger_path: Path,
    task_id: str,
    artifact: Optional[str],
    raw_output: Optional[str],
    summary: str = "",
) -> Dict[str, Any]:
    tasks = replay_ledger(ledger_path)
    task = _require_task(tasks, task_id)
    _assert_transition(task.status, "review", "deliver")

    if not artifact or not artifact.strip():
        raise DispatchError("Delivery rejected: --artifact path is required.")
    if not raw_output or not raw_output.strip():
        raise DispatchError("Delivery rejected: --raw-output file path is required.")

    artifact_path = Path(artifact).expanduser().resolve()
    raw_output_path = Path(raw_output).expanduser().resolve()

    if not artifact_path.exists():
        raise DispatchError(
            f"Delivery rejected: artifact path does not exist: {artifact_path}"
        )
    if artifact_path.is_file():
        if artifact_path.stat().st_size == 0:
            raise DispatchError(
                f"Delivery rejected: artifact file is empty: {artifact_path}"
            )
        artifact_kind = "file"
    elif artifact_path.is_dir():
        if not any(artifact_path.iterdir()):
            raise DispatchError(
                f"Delivery rejected: artifact directory is empty: {artifact_path}"
            )
        artifact_kind = "dir"
    else:
        raise DispatchError(
            f"Delivery rejected: unsupported artifact path type: {artifact_path}"
        )

    if not raw_output_path.is_file():
        raise DispatchError(
            f"Delivery rejected: raw output file does not exist or is not a file: {raw_output_path}"
        )
    raw_bytes = raw_output_path.stat().st_size
    if raw_bytes == 0:
        raise DispatchError(
            f"Delivery rejected: raw output file is empty: {raw_output_path}"
        )
    try:
        raw_text = raw_output_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise DispatchError(
            f"Delivery rejected: cannot read raw output file: {exc}"
        ) from exc
    if not raw_text.strip():
        raise DispatchError(
            f"Delivery rejected: raw output file contains only whitespace: {raw_output_path}"
        )

    raw_sha = _sha256_file(raw_output_path)
    append_ledger_event(
        ledger_path,
        "task_delivered",
        task_id,
        {
            "attempt": task.attempt,
            "artifact_path": str(artifact_path),
            "artifact_kind": artifact_kind,
            "raw_output_path": str(raw_output_path),
            "raw_output_bytes": raw_bytes,
            "raw_output_sha256": raw_sha,
            "summary": summary.strip(),
        },
    )
    updated = replay_ledger(ledger_path)[task_id]
    return updated.to_dict(include_history=False)


def cmd_review_pick(
    config: AppConfig,
    ledger_path: Path,
    task_id: str,
    run_adapter: bool = False,
) -> Dict[str, Any]:
    tasks = replay_ledger(ledger_path)
    task = _require_task(tasks, task_id)
    if task.status != "review":
        raise DispatchError(
            f"Cannot pick reviewer for task {task_id} in status '{task.status}'; expected 'review'."
        )
    if not task.worker_family:
        raise DispatchError(f"Task {task_id} has no recorded worker family.")

    chosen, diagnostics = select_pool(config, exclude_family=task.worker_family)
    if chosen is None:
        summary = "; ".join(
            f"{d['pool_id']}({d['family']}): {d['status']}" for d in diagnostics
        )
        raise DispatchError(
            f"No eligible independent reviewer available (excluded family '{task.worker_family}'). "
            f"Checked: {summary}"
        )

    append_ledger_event(
        ledger_path,
        "reviewer_picked",
        task_id,
        {
            "attempt": task.attempt,
            "reviewer_id": chosen.pool_id,
            "reviewer_family": chosen.family,
            "worker_family": task.worker_family,
            "remaining_pct": chosen.remaining_pct,
            "stop_line": chosen.stop_line,
        },
    )

    result: Dict[str, Any] = {
        "task_id": task_id,
        "excluded_worker_family": task.worker_family,
        "selected": chosen.to_dict(),
        "candidates": diagnostics,
    }

    if run_adapter:
        pool = config.pools[chosen.pool_id]
        adapter_out = run_adapter_command(
            pool.reviewer_command,
            {
                "pool_id": pool.id,
                "family": pool.family,
                "task_id": task_id,
                "title": task.title,
                "attempt": str(task.attempt),
                "artifact_path": task.artifact_path or "",
                "raw_output_path": task.raw_output_path or "",
            },
            cwd=config.config_dir,
        )
        result["adapter_output"] = adapter_out

    return result


def cmd_verdict(
    config: AppConfig,
    ledger_path: Path,
    task_id: str,
    verdict_result: str,
    note: str,
    reviewer_id: Optional[str] = None,
) -> Dict[str, Any]:
    if verdict_result not in VALID_VERDICTS:
        raise DispatchError(
            f"Invalid verdict {verdict_result!r}; must be one of {', '.join(VALID_VERDICTS)}."
        )
    clean_note = note.strip() if isinstance(note, str) else ""
    if not clean_note:
        raise DispatchError("Verdict --note is required and must be non-empty.")

    tasks = replay_ledger(ledger_path)
    task = _require_task(tasks, task_id)
    if task.status != "review":
        raise DispatchError(
            f"Illegal state transition on 'verdict': {task.status} is not in 'review'."
        )

    resolved_reviewer = reviewer_id or task.reviewer_id
    if not resolved_reviewer:
        raise DispatchError(
            f"No reviewer specified for {task_id}. Run 'review-pick {task_id}' first or pass --reviewer."
        )
    if resolved_reviewer not in config.pools:
        raise DispatchError(f"Unknown reviewer pool: {resolved_reviewer}")

    reviewer_pool = config.pools[resolved_reviewer]
    if reviewer_pool.family == task.worker_family:
        raise DispatchError(
            f"Independent review violation: reviewer '{reviewer_pool.id}' belongs to family "
            f"'{reviewer_pool.family}', same as worker '{task.worker_id}'."
        )

    new_fail_count = task.fail_count
    stop_reason: Optional[str] = None
    if verdict_result == "pass":
        next_status = "done"
    elif verdict_result == "fail":
        new_fail_count += 1
        if task.attempt >= task.max_attempts:
            next_status = "stopped"
            stop_reason = (
                f"Reached max attempts ({task.attempt}/{task.max_attempts}) after fail verdict; "
                "stopped for human decision."
            )
        else:
            next_status = "queued"
    else:  # unclear
        next_status = "stopped"
        stop_reason = "Review verdict is unclear; stopped for human decision."

    _assert_transition(task.status, next_status, "verdict")
    append_ledger_event(
        ledger_path,
        "verdict_recorded",
        task_id,
        {
            "attempt": task.attempt,
            "reviewer_id": reviewer_pool.id,
            "reviewer_family": reviewer_pool.family,
            "result": verdict_result,
            "note": clean_note,
            "fail_count": new_fail_count,
            "next_status": next_status,
            "stop_reason": stop_reason,
        },
    )

    updated = replay_ledger(ledger_path)[task_id]
    return updated.to_dict(include_history=False)


def cmd_show(ledger_path: Path, task_id: str) -> Dict[str, Any]:
    tasks = replay_ledger(ledger_path)
    task = _require_task(tasks, task_id)
    return task.to_dict(include_history=True)


def cmd_list(
    ledger_path: Path, status_filter: Optional[str] = None
) -> List[Dict[str, Any]]:
    if status_filter is not None and status_filter not in VALID_STATUSES:
        raise DispatchError(
            f"Invalid --status {status_filter!r}; expected one of {', '.join(VALID_STATUSES)}."
        )
    tasks = replay_ledger(ledger_path)
    rows = [
        t.to_dict(include_history=False)
        for t in tasks.values()
        if status_filter is None or t.status == status_filter
    ]
    return rows


# ---- CLI formatting and parser ----

def _format_task_summary(task: Dict[str, Any]) -> str:
    lines = [
        f"Task: {task['task_id']} [{task['status']}]",
        f"  Title:    {task['title']}",
        f"  Attempts: {task['attempt']}/{task['max_attempts']} (fails: {task['fail_count']})",
        f"  Worker:   {task['worker_id'] or '-'} ({task['worker_family'] or '-'})",
        f"  Reviewer: {task['reviewer_id'] or '-'} ({task['reviewer_family'] or '-'})",
    ]
    if task.get("picked_worker"):
        lines.append(
            f"  Picked:   {task['picked_worker']} ({task['picked_worker_family']})"
        )
    if task.get("artifact_path"):
        lines.append(f"  Artifact: {task['artifact_path']}")
    if task.get("raw_output_path"):
        lines.append(f"  RawOut:   {task['raw_output_path']}")
    if task.get("last_verdict"):
        lines.append(
            f"  Verdict:  {task['last_verdict']} ({task['last_verdict_note']})"
        )
    if task.get("stop_reason"):
        lines.append(f"  Stopped:  {task['stop_reason']}")
    lines.append("  Criteria:")
    for item in task["criteria"]:
        lines.append(f"    - {item}")
    if "history" in task:
        lines.append(f"  History ({len(task['history'])} events, append-only):")
        for ev in task["history"]:
            lines.append(
                f"    #{ev['seq']} {ev['timestamp']} {ev['event']}"
            )
    return "\n".join(lines)


def _format_pick_result(result: Dict[str, Any], label: str) -> str:
    sel = result["selected"]
    lines = [
        f"Selected {label}: {sel['pool_id']} (family={sel['family']}, "
        f"remaining={sel['remaining_pct']:.2f}%, stop_line={sel['stop_line']:.2f}%)"
    ]
    if result.get("task_id"):
        lines.append(f"  Task: {result['task_id']}")
    lines.append("  Candidates:")
    for c in result["candidates"]:
        rem = "unknown" if c["remaining_pct"] is None else f"{c['remaining_pct']:.2f}%"
        lines.append(
            f"    - {c['pool_id']} ({c['family']}): status={c['status']}, "
            f"remaining={rem}, stop_line={c['stop_line']:.2f}% | {c['reason']}"
        )
    if "adapter_output" in result:
        lines.append(
            f"  Adapter output: {json.dumps(result['adapter_output'], ensure_ascii=False)}"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--config",
        default=argparse.SUPPRESS,
        help="Path to JSON config file (default: config.example.json).",
    )
    common.add_argument(
        "--ledger",
        default=argparse.SUPPRESS,
        help="Override append-only JSONL task ledger path.",
    )
    common.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        dest="as_json",
        help="Output machine-readable JSON.",
    )

    parser = argparse.ArgumentParser(
        prog="dispatch.py",
        description="Quota-aware task dispatch and independent review CLI.",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="Path to JSON config file (default: config.example.json).",
    )
    parser.add_argument(
        "--ledger",
        default=None,
        help="Override append-only JSONL task ledger path.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        dest="as_json",
        help="Output machine-readable JSON.",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    p_new = sub.add_parser("new", parents=[common], help="Create a queued task.")
    p_new.add_argument("--id", dest="task_id", default=None, help="Optional task ID.")
    p_new.add_argument("--title", required=True, help="Short task title.")
    p_new.add_argument(
        "--criteria",
        action="append",
        default=[],
        help="Concrete acceptance criterion (repeat for multiple).",
    )
    p_new.add_argument(
        "--max-attempts",
        type=int,
        default=None,
        help="Max attempts before stopping for human decision.",
    )

    p_pick = sub.add_parser(
        "pick", parents=[common], help="Pick a worker pool by remaining quota."
    )
    p_pick.add_argument(
        "--task",
        dest="task_id",
        default=None,
        help="Optional queued task ID to record the picked worker.",
    )
    p_pick.add_argument(
        "--exclude-family",
        default=None,
        help="Optional model family to exclude.",
    )

    p_start = sub.add_parser(
        "start", parents=[common], help="Transition queued task to working."
    )
    p_start.add_argument("task_id", help="Task ID.")
    p_start.add_argument("--worker", default=None, help="Worker pool ID.")
    p_start.add_argument(
        "--run-adapter",
        action="store_true",
        help="Invoke the configured worker adapter command.",
    )
    p_start.add_argument(
        "--work-dir",
        default=None,
        help="Directory for adapter outputs (defaults to a fresh temp directory).",
    )

    p_deliver = sub.add_parser(
        "deliver", parents=[common], help="Deliver artifact and raw output for review."
    )
    p_deliver.add_argument("task_id", help="Task ID.")
    p_deliver.add_argument(
        "--artifact", default=None, help="Path to deliverable file or directory."
    )
    p_deliver.add_argument(
        "--raw-output", default=None, help="Path to non-empty raw output file."
    )
    p_deliver.add_argument("--summary", default="", help="Optional delivery note.")

    p_rpick = sub.add_parser(
        "review-pick",
        parents=[common],
        help="Pick an independent reviewer from a different model family.",
    )
    p_rpick.add_argument("task_id", help="Task ID in review status.")
    p_rpick.add_argument(
        "--run-adapter",
        action="store_true",
        help="Invoke the configured reviewer adapter command.",
    )

    p_verdict = sub.add_parser(
        "verdict",
        parents=[common],
        help="Record pass/fail/unclear verdict from an independent reviewer.",
    )
    p_verdict.add_argument("task_id", help="Task ID in review status.")
    p_verdict.add_argument(
        "--result", required=True, choices=VALID_VERDICTS, help="Review verdict."
    )
    p_verdict.add_argument("--note", required=True, help="Evidence-based verdict note.")
    p_verdict.add_argument(
        "--reviewer", default=None, help="Reviewer pool ID (defaults to picked reviewer)."
    )

    p_show = sub.add_parser(
        "show", parents=[common], help="Show task details and append-only history."
    )
    p_show.add_argument("task_id", help="Task ID.")

    p_list = sub.add_parser("list", parents=[common], help="List tasks in the ledger.")
    p_list.add_argument(
        "--status", default=None, choices=VALID_STATUSES, help="Filter by task status."
    )

    return parser


def _resolve_config_and_ledger(
    args: argparse.Namespace, needs_config: bool
) -> Tuple[Optional[AppConfig], Path]:
    config_arg = getattr(args, "config", None)
    ledger_arg = getattr(args, "ledger", None)

    config: Optional[AppConfig] = None
    if needs_config or config_arg is not None:
        cfg_path = (
            Path(config_arg).expanduser().resolve()
            if config_arg
            else (Path(__file__).resolve().parent / "config.example.json")
        )
        config = load_config(cfg_path)

    if ledger_arg:
        ledger_path = Path(ledger_arg).expanduser().resolve()
    elif config is not None:
        ledger_path = config.ledger_path
    else:
        ledger_path = (Path.cwd() / "tasks.jsonl").resolve()

    return config, ledger_path


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = bool(getattr(args, "as_json", False))

    needs_config = args.command in {"new", "pick", "start", "review-pick", "verdict"}

    try:
        config, ledger_path = _resolve_config_and_ledger(args, needs_config)

        if args.command == "new":
            assert config is not None
            payload = cmd_new(
                config=config,
                ledger_path=ledger_path,
                title=args.title,
                criteria=args.criteria,
                task_id=args.task_id,
                max_attempts=args.max_attempts,
            )
            if as_json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(_format_task_summary(payload))

        elif args.command == "pick":
            assert config is not None
            payload = cmd_pick(
                config=config,
                ledger_path=ledger_path,
                task_id=args.task_id,
                exclude_family=args.exclude_family,
            )
            if as_json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(_format_pick_result(payload, "worker"))

        elif args.command == "start":
            assert config is not None
            payload = cmd_start(
                config=config,
                ledger_path=ledger_path,
                task_id=args.task_id,
                worker_id=args.worker,
                run_adapter=args.run_adapter,
                work_dir=args.work_dir,
            )
            if as_json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(_format_task_summary(payload["task"]))
                if "adapter_output" in payload:
                    print(
                        "  Adapter output: "
                        + json.dumps(payload["adapter_output"], ensure_ascii=False)
                    )

        elif args.command == "deliver":
            payload = cmd_deliver(
                ledger_path=ledger_path,
                task_id=args.task_id,
                artifact=args.artifact,
                raw_output=args.raw_output,
                summary=args.summary,
            )
            if as_json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(_format_task_summary(payload))

        elif args.command == "review-pick":
            assert config is not None
            payload = cmd_review_pick(
                config=config,
                ledger_path=ledger_path,
                task_id=args.task_id,
                run_adapter=args.run_adapter,
            )
            if as_json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(_format_pick_result(payload, "reviewer"))

        elif args.command == "verdict":
            assert config is not None
            payload = cmd_verdict(
                config=config,
                ledger_path=ledger_path,
                task_id=args.task_id,
                verdict_result=args.result,
                note=args.note,
                reviewer_id=args.reviewer,
            )
            if as_json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(_format_task_summary(payload))

        elif args.command == "show":
            payload = cmd_show(ledger_path=ledger_path, task_id=args.task_id)
            if as_json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(_format_task_summary(payload))

        elif args.command == "list":
            rows = cmd_list(ledger_path=ledger_path, status_filter=args.status)
            if as_json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
            else:
                if not rows:
                    print("No tasks found.")
                else:
                    for row in rows:
                        print(
                            f"{row['task_id']}  {row['status']:<8}  "
                            f"attempt={row['attempt']}/{row['max_attempts']}  "
                            f"worker={row['worker_id'] or '-'}  "
                            f"reviewer={row['reviewer_id'] or '-'}  "
                            f"{row['title']}"
                        )
        else:
            raise DispatchError(f"Unknown command: {args.command}")

        return 0
    except DispatchError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
