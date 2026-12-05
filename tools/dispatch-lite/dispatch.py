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
    "queued": {"working", "stopped"},
    "working": {"review"},
    "review": {"done", "queued", "stopped"},
    "done": set(),
    "stopped": {"queued"},
}

DEFAULT_STRONG_KEYWORDS = [
    "花钱",
    "付费",
    "购买",
    "注册",
    "登录",
    "对外发布",
    "发布到",
    "删除",
    "改网络",
    "spend money",
    "pay for",
    "register",
    "sign up",
    "log in",
    "publish",
    "delete",
    "change network",
]

NEGATION_TOKENS = (
    "不",
    "没",
    "没有",
    "无",
    "禁止",
    "别",
    "不用",
    "勿",
    "非",
    "未",
    "不要",
    "不得",
    "不许",
    "不必",
    "not ",
    "no ",
    "never",
    "without",
    "don't",
    "do not",
)

PATH_LIKE_RE = re.compile(r"(?:[\w.\-]+/)+[\w.\-]*|[\w.\-]+\.[A-Za-z0-9]{1,8}\b")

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
    text_only: bool = False


@dataclass(frozen=True)
class AppConfig:
    config_dir: Path
    ledger_path: Path
    default_stop_line: float
    default_max_attempts: int
    pools: Dict[str, PoolConfig]
    sandbox_allowed_write_roots: List[Path] = field(default_factory=list)
    sandbox_forbidden_read: List[str] = field(default_factory=list)
    strong_keywords: List[str] = field(
        default_factory=lambda: list(DEFAULT_STRONG_KEYWORDS)
    )
    strong_negation_window: int = 8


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
    description: str = ""
    read_files: List[str] = field(default_factory=list)
    planned_artifact_path: Optional[str] = None
    intended_worker: Optional[str] = None
    red_flags: List[Dict[str, Any]] = field(default_factory=list)
    strong_matter: Optional[Dict[str, Any]] = None
    strong_approved: bool = False
    approvals: List[Dict[str, Any]] = field(default_factory=list)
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
            "description": self.description,
            "read_files": list(self.read_files),
            "planned_artifact_path": self.planned_artifact_path,
            "intended_worker": self.intended_worker,
            "red_flags": [dict(f) for f in self.red_flags],
            "strong_matter": dict(self.strong_matter) if self.strong_matter else None,
            "strong_approved": self.strong_approved,
            "approvals": [dict(a) for a in self.approvals],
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
        text_only = entry.get("text_only", False)
        if not isinstance(text_only, bool):
            raise DispatchError(f"Pool '{pool_id}' text_only must be a boolean.")
        pools[pool_id] = PoolConfig(
            id=pool_id,
            family=family,
            quota_file=quota_path,
            stop_line=stop_line,
            priority=priority,
            worker_command=worker_cmd,
            reviewer_command=reviewer_cmd,
            text_only=text_only,
        )

    sandbox_allowed: List[Path] = []
    sandbox_forbidden: List[str] = []
    raw_sandbox = raw.get("sandbox", {})
    if raw_sandbox is not None:
        if not isinstance(raw_sandbox, dict):
            raise DispatchError("Config 'sandbox' must be a JSON object.")
        raw_roots = raw_sandbox.get("allowed_write_roots", [])
        if not isinstance(raw_roots, list) or any(
            not isinstance(x, str) or not x.strip() for x in raw_roots
        ):
            raise DispatchError(
                "Config 'sandbox.allowed_write_roots' must be a list of non-empty strings."
            )
        for root_raw in raw_roots:
            root_path = Path(root_raw).expanduser()
            if not root_path.is_absolute():
                root_path = (config_dir / root_path).resolve()
            sandbox_allowed.append(root_path)
        raw_forbidden = raw_sandbox.get("forbidden_read", [])
        if not isinstance(raw_forbidden, list) or any(
            not isinstance(x, str) or not x.strip() for x in raw_forbidden
        ):
            raise DispatchError(
                "Config 'sandbox.forbidden_read' must be a list of non-empty strings."
            )
        sandbox_forbidden = [x.strip() for x in raw_forbidden]

    strong_keywords = list(DEFAULT_STRONG_KEYWORDS)
    strong_window = 8
    raw_strong = raw.get("strong_matter", {})
    if raw_strong is not None:
        if not isinstance(raw_strong, dict):
            raise DispatchError("Config 'strong_matter' must be a JSON object.")
        raw_keywords = raw_strong.get("keywords")
        if raw_keywords is not None:
            if not isinstance(raw_keywords, list) or any(
                not isinstance(x, str) or not x.strip() for x in raw_keywords
            ):
                raise DispatchError(
                    "Config 'strong_matter.keywords' must be a list of non-empty strings."
                )
            strong_keywords = [x.strip() for x in raw_keywords]
        raw_window = raw_strong.get("negation_window", 8)
        if isinstance(raw_window, bool) or not isinstance(raw_window, int) or raw_window < 0:
            raise DispatchError(
                "Config 'strong_matter.negation_window' must be a non-negative integer."
            )
        strong_window = raw_window

    return AppConfig(
        config_dir=config_dir,
        ledger_path=ledger_path,
        default_stop_line=default_stop_line,
        default_max_attempts=default_max_attempts,
        pools=pools,
        sandbox_allowed_write_roots=sandbox_allowed,
        sandbox_forbidden_read=sandbox_forbidden,
        strong_keywords=strong_keywords,
        strong_negation_window=strong_window,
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


def detect_strong_matter(
    text: str, keywords: Sequence[str], negation_window: int = 8
) -> Optional[Dict[str, Any]]:
    """Detect strong-matter keywords, ignoring negated mentions.

    A keyword hit counts only when the text right before it (within
    ``negation_window`` characters) carries no negation token such as
    不/没/禁止/别/不用 or "not"/"never". Returns None when nothing counts.
    """
    if not text:
        return None
    lowered = text.lower()
    matched: List[str] = []
    negated: List[str] = []
    for keyword in keywords:
        kw = keyword.strip()
        if not kw:
            continue
        kw_lower = kw.lower()
        start = 0
        while True:
            idx = lowered.find(kw_lower, start)
            if idx < 0:
                break
            window_start = max(0, idx - max(negation_window, 0))
            prefix = lowered[window_start:idx]
            if any(tok in prefix for tok in NEGATION_TOKENS):
                if kw not in negated:
                    negated.append(kw)
            else:
                if kw not in matched:
                    matched.append(kw)
            start = idx + max(len(kw_lower), 1)
    if not matched:
        return None
    return {"matched": matched, "negated": negated}


def _normalize_path_text(value: str) -> str:
    text = value.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


def _path_matches_forbidden(candidate: str, forbidden: Sequence[str]) -> Optional[str]:
    cand = _normalize_path_text(candidate)
    cand_lower = cand.lower()
    for raw_prefix in forbidden:
        prefix = _normalize_path_text(raw_prefix)
        if not prefix:
            continue
        if cand_lower == prefix.lower() or cand_lower.startswith(prefix.lower()):
            return raw_prefix
        if prefix.lower() in cand_lower:
            return raw_prefix
    return None


def _resolve_config_relative(config: AppConfig, raw_path: str) -> Path:
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        path = (config.config_dir / path).resolve()
    return path


def run_precheck(
    config: AppConfig,
    description: str,
    read_files: Sequence[str],
    planned_artifact_path: Optional[str],
    worker_pool: Optional[PoolConfig],
) -> List[Dict[str, Any]]:
    """Doomed-task precheck: flag problems at creation, never reject the task.

    Returns red flags. Each flag has kind/detail/auto_fixable/resolved.
    """
    flags: List[Dict[str, Any]] = []

    for read_file in read_files:
        hit = _path_matches_forbidden(read_file, config.sandbox_forbidden_read)
        if hit is not None:
            flags.append(
                {
                    "kind": "forbidden_read",
                    "detail": f"read file '{read_file}' matches forbidden prefix '{hit}'",
                    "auto_fixable": False,
                    "resolved": False,
                }
            )
    if description:
        for raw_prefix in config.sandbox_forbidden_read:
            prefix = _normalize_path_text(raw_prefix)
            if prefix and prefix.lower() in description.lower():
                flags.append(
                    {
                        "kind": "forbidden_read",
                        "detail": f"description references forbidden prefix '{raw_prefix}'",
                        "auto_fixable": False,
                        "resolved": False,
                    }
                )

    if (
        worker_pool is not None
        and worker_pool.text_only
        and not read_files
        and description
        and PATH_LIKE_RE.search(description)
    ):
        flags.append(
            {
                "kind": "text_only_missing_reads",
                "detail": (
                    f"text-only pool '{worker_pool.id}' cannot open files, but the task "
                    "mentions file paths without declaring --read-file inputs"
                ),
                "auto_fixable": False,
                "resolved": False,
            }
        )

    if planned_artifact_path:
        resolved = _resolve_config_relative(config, planned_artifact_path)
        if not resolved.parent.exists():
            flags.append(
                {
                    "kind": "artifact_parent_missing",
                    "detail": f"artifact parent directory does not exist: {resolved.parent}",
                    "auto_fixable": True,
                    "resolved": False,
                }
            )

    return flags


def unresolved_flags(task: TaskState) -> List[Dict[str, Any]]:
    return [f for f in task.red_flags if not f.get("resolved")]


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
                description=str(data.get("description", "")),
                read_files=[str(x) for x in data.get("read_files", [])],
                planned_artifact_path=data.get("planned_artifact_path"),
                intended_worker=data.get("intended_worker"),
                red_flags=[dict(f) for f in data.get("red_flags", [])],
                strong_matter=data.get("strong_matter"),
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

        elif ev_type == "red_flag_added":
            task = _require_task(tasks, task_id)
            flag = data.get("flag")
            if isinstance(flag, dict):
                task.red_flags.append(dict(flag))
            task.updated_at = ts
            task.history.append(ev)

        elif ev_type == "red_flag_fixed":
            task = _require_task(tasks, task_id)
            kind = data.get("kind")
            detail = data.get("detail")
            for flag in task.red_flags:
                if flag.get("kind") == kind and (
                    detail is None or flag.get("detail") == detail
                ):
                    flag["resolved"] = True
                    flag["fix_note"] = data.get("fix_note", "")
            task.updated_at = ts
            task.history.append(ev)

        elif ev_type == "task_stopped":
            task = _require_task(tasks, task_id)
            _assert_transition(task.status, "stopped", "stop")
            task.status = "stopped"
            task.stop_reason = data.get("stop_reason")
            if data.get("strong_matter") is not None:
                task.strong_matter = data.get("strong_matter")
            task.updated_at = ts
            task.history.append(ev)

        elif ev_type == "approval_recorded":
            task = _require_task(tasks, task_id)
            action = str(data.get("action", ""))
            if task.status != "stopped":
                raise DispatchError(
                    f"Ledger error: approval_recorded requires stopped, got {task.status}"
                )
            task.approvals.append(
                {
                    "action": action,
                    "channel": data.get("channel", "cli"),
                    "note": data.get("note", ""),
                    "timestamp": ts,
                }
            )
            if action == "resume":
                _assert_transition(task.status, "queued", "approve")
                task.status = "queued"
                task.stop_reason = None
                task.strong_approved = True
                if data.get("new_max_attempts") is not None:
                    task.max_attempts = int(data["new_max_attempts"])
            elif action == "stop":
                task.stop_reason = data.get("stop_reason") or task.stop_reason
            else:
                raise DispatchError(f"Unknown approval action in ledger: {action}")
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
    description: str = "",
    read_files: Optional[Sequence[str]] = None,
    artifact_path: Optional[str] = None,
    worker: Optional[str] = None,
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

    clean_description = description.strip() if isinstance(description, str) else ""
    clean_read_files = [
        str(x).strip() for x in (read_files or []) if str(x).strip()
    ]
    clean_artifact = artifact_path.strip() if artifact_path else None
    worker_pool: Optional[PoolConfig] = None
    if worker:
        if worker not in config.pools:
            raise DispatchError(f"Unknown worker pool: {worker}")
        worker_pool = config.pools[worker]

    tasks = replay_ledger(ledger_path)
    tid = task_id.strip() if task_id else next_task_id(tasks)
    if not tid:
        raise DispatchError("Task ID cannot be blank.")
    if tid in tasks:
        raise DispatchError(f"Task ID already exists: {tid}")

    strong = detect_strong_matter(
        "\n".join([clean_title, clean_description] + validated_criteria),
        config.strong_keywords,
        config.strong_negation_window,
    )
    red_flags = run_precheck(
        config, clean_description, clean_read_files, clean_artifact, worker_pool
    )

    _assert_transition(None, "queued", "new")
    append_ledger_event(
        ledger_path,
        "task_created",
        tid,
        {
            "title": clean_title,
            "criteria": validated_criteria,
            "max_attempts": attempts_limit,
            "description": clean_description,
            "read_files": clean_read_files,
            "planned_artifact_path": clean_artifact,
            "intended_worker": worker,
            "red_flags": red_flags,
            "strong_matter": strong,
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

    # Red-flag gate: recheck the text-only rule against the actual pool,
    # refuse to start on unfixable flags, auto-fix the fixable ones.
    if pool.text_only and not task.read_files and task.description and PATH_LIKE_RE.search(task.description):
        already = any(
            f.get("kind") == "text_only_missing_reads" and not f.get("resolved")
            for f in task.red_flags
        )
        if not already:
            flag = {
                "kind": "text_only_missing_reads",
                "detail": (
                    f"text-only pool '{pool.id}' cannot open files, but the task "
                    "mentions file paths without declaring --read-file inputs"
                ),
                "auto_fixable": False,
                "resolved": False,
            }
            append_ledger_event(ledger_path, "red_flag_added", task_id, {"flag": flag})
            task = replay_ledger(ledger_path)[task_id]

    blocking = [
        f
        for f in unresolved_flags(task)
        if not f.get("auto_fixable")
        and not (f.get("kind") == "text_only_missing_reads" and not pool.text_only)
    ]
    if blocking:
        details = "; ".join(
            f"{f.get('kind')}: {f.get('detail')}" for f in blocking
        )
        raise DispatchError(
            f"Start refused by red-flag gate for {task_id}: {details}. "
            "Fix the task scope or inputs, then create a corrected task."
        )

    for flag in list(unresolved_flags(task)):
        if flag.get("kind") == "text_only_missing_reads" and not pool.text_only:
            append_ledger_event(
                ledger_path,
                "red_flag_fixed",
                task_id,
                {
                    "kind": flag.get("kind"),
                    "detail": flag.get("detail"),
                    "fix_note": f"actual worker pool '{pool.id}' is not text-only",
                },
            )
        elif flag.get("kind") == "artifact_parent_missing" and task.planned_artifact_path:
            resolved_artifact = _resolve_config_relative(
                config, task.planned_artifact_path
            )
            resolved_artifact.parent.mkdir(parents=True, exist_ok=True)
            append_ledger_event(
                ledger_path,
                "red_flag_fixed",
                task_id,
                {
                    "kind": flag.get("kind"),
                    "detail": flag.get("detail"),
                    "fix_note": f"created artifact parent directory {resolved_artifact.parent}",
                },
            )
    task = replay_ledger(ledger_path)[task_id]

    # Strong-matter gate: stop for approval instead of starting.
    if task.strong_matter and not task.strong_approved:
        matched = ", ".join(task.strong_matter.get("matched", []))
        stop_reason = (
            f"Strong-matter gate: matched [{matched}]; stopped for approval. "
            f"Run 'approve {task_id} --action resume' to continue."
        )
        append_ledger_event(
            ledger_path,
            "task_stopped",
            task_id,
            {"stop_reason": stop_reason, "strong_matter": task.strong_matter},
        )
        raise DispatchError(stop_reason)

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
    config: Optional[AppConfig] = None,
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

    if config is not None and config.sandbox_allowed_write_roots:
        inside = any(
            artifact_path == root or root in artifact_path.parents
            for root in config.sandbox_allowed_write_roots
        )
        if not inside:
            roots_text = ", ".join(str(r) for r in config.sandbox_allowed_write_roots)
            raise DispatchError(
                f"Delivery rejected: artifact {artifact_path} is outside sandbox "
                f"allowed write roots [{roots_text}]."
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


def cmd_approve(
    ledger_path: Path,
    task_id: str,
    action: str,
    channel: str = "cli",
    note: str = "",
) -> Dict[str, Any]:
    """Approval channel for stopped tasks (CLI fallback for button approval)."""
    if action not in ("resume", "stop"):
        raise DispatchError(
            f"Invalid approval action {action!r}; must be 'resume' or 'stop'."
        )
    tasks = replay_ledger(ledger_path)
    task = _require_task(tasks, task_id)
    if task.status != "stopped":
        raise DispatchError(
            f"Cannot approve task {task_id} in status '{task.status}'; expected 'stopped'."
        )

    clean_channel = channel.strip() or "cli"
    clean_note = note.strip()
    if action == "resume":
        new_max = task.max_attempts
        if task.attempt >= task.max_attempts:
            new_max = task.max_attempts + 1
        append_ledger_event(
            ledger_path,
            "approval_recorded",
            task_id,
            {
                "action": "resume",
                "channel": clean_channel,
                "note": clean_note,
                "new_max_attempts": new_max,
            },
        )
    else:
        stop_reason = f"Stopped confirmed via {clean_channel} approval."
        if clean_note:
            stop_reason += f" Note: {clean_note}"
        append_ledger_event(
            ledger_path,
            "approval_recorded",
            task_id,
            {
                "action": "stop",
                "channel": clean_channel,
                "note": clean_note,
                "stop_reason": stop_reason,
            },
        )

    updated = replay_ledger(ledger_path)[task_id]
    return updated.to_dict(include_history=False)


def cmd_patrol(ledger_path: Path) -> List[Dict[str, Any]]:
    """Rule-based patrol diagnosis for stopped or repeatedly failed tasks.

    Report only: never changes task state and never calls a model.
    """
    tasks = replay_ledger(ledger_path)
    report: List[Dict[str, Any]] = []
    for task in tasks.values():
        if task.status != "stopped" and task.fail_count < 2:
            continue

        flags = unresolved_flags(task)
        hard_flags = [f for f in flags if not f.get("auto_fixable")]
        evidence = {
            "status": task.status,
            "attempt": task.attempt,
            "max_attempts": task.max_attempts,
            "fail_count": task.fail_count,
            "stop_reason": task.stop_reason,
            "red_flags": [dict(f) for f in flags],
            "strong_matter": dict(task.strong_matter) if task.strong_matter else None,
            "strong_approved": task.strong_approved,
        }

        if task.status == "stopped" and task.strong_matter and not task.strong_approved:
            diagnosis = "Strong-matter gate stopped this task before it started."
            suggestion = "await_approval"
            action_text = f"Run 'approve {task.task_id} --action resume' to let it proceed, or '--action stop' to close it."
        elif hard_flags:
            kinds = ", ".join(str(f.get("kind")) for f in hard_flags)
            diagnosis = f"Unresolved red flags block this task: {kinds}."
            suggestion = "narrow_and_redispatch"
            action_text = "Narrow the task scope or declare the missing inputs, create a corrected task, then close this one with approve --action stop."
        elif task.status == "stopped" and task.attempt >= task.max_attempts:
            diagnosis = "Attempts exhausted after fail verdicts."
            suggestion = "switch_line"
            action_text = f"Approve resume to grant one more attempt and start on a different family, or approve stop to close: 'approve {task.task_id} --action resume'."
        elif task.status == "stopped":
            diagnosis = "Stopped for a human decision (unclear verdict or confirmed stop)."
            suggestion = "await_approval"
            action_text = f"Decide with 'approve {task.task_id} --action resume' or '--action stop'."
        else:
            diagnosis = "Repeated fail verdicts while still queued."
            suggestion = "switch_line"
            action_text = "Pick a worker from a different family for the next attempt."

        report.append(
            {
                "task_id": task.task_id,
                "title": task.title,
                "diagnosis": diagnosis,
                "suggestion": suggestion,
                "action": action_text,
                "evidence": evidence,
            }
        )
    return report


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
    if task.get("description"):
        lines.append(f"  Desc:     {task['description']}")
    if task.get("planned_artifact_path"):
        lines.append(f"  Planned:  {task['planned_artifact_path']}")
    if task.get("read_files"):
        lines.append(f"  Reads:    {', '.join(task['read_files'])}")
    if task.get("strong_matter"):
        matched = ", ".join(task["strong_matter"].get("matched", []))
        approved = " (approved)" if task.get("strong_approved") else ""
        lines.append(f"  Strong:   {matched}{approved}")
    for flag in task.get("red_flags", []):
        state = "resolved" if flag.get("resolved") else "OPEN"
        fix = "auto-fixable" if flag.get("auto_fixable") else "blocking"
        lines.append(f"  RedFlag:  [{state}/{fix}] {flag.get('kind')}: {flag.get('detail')}")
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
    p_new.add_argument(
        "--description",
        default="",
        help="Task description used by precheck and strong-matter detection.",
    )
    p_new.add_argument(
        "--read-file",
        action="append",
        default=[],
        dest="read_files",
        help="Declared input file the task needs to read (repeatable).",
    )
    p_new.add_argument(
        "--artifact-path",
        default=None,
        help="Planned artifact path; precheck flags a missing parent directory.",
    )
    p_new.add_argument(
        "--worker",
        default=None,
        help="Intended worker pool ID for precheck (text-only rules).",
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

    p_approve = sub.add_parser(
        "approve",
        parents=[common],
        help="Approve a stopped task: resume it or confirm the stop.",
    )
    p_approve.add_argument("task_id", help="Stopped task ID.")
    p_approve.add_argument(
        "--action",
        required=True,
        choices=("resume", "stop"),
        help="resume requeues the task; stop confirms termination.",
    )
    p_approve.add_argument(
        "--channel",
        default="cli",
        help="Approval channel recorded in the ledger (default: cli).",
    )
    p_approve.add_argument("--note", default="", help="Optional approval note.")

    sub.add_parser(
        "patrol",
        parents=[common],
        help="Diagnose stopped or repeatedly failed tasks (report only).",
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

    needs_config = args.command in {
        "new",
        "pick",
        "start",
        "deliver",
        "review-pick",
        "verdict",
    }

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
                description=args.description,
                read_files=args.read_files,
                artifact_path=args.artifact_path,
                worker=args.worker,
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
                config=config,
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

        elif args.command == "approve":
            payload = cmd_approve(
                ledger_path=ledger_path,
                task_id=args.task_id,
                action=args.action,
                channel=args.channel,
                note=args.note,
            )
            if as_json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(_format_task_summary(payload))

        elif args.command == "patrol":
            report = cmd_patrol(ledger_path=ledger_path)
            if as_json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                if not report:
                    print("Patrol: no stopped or repeatedly failed tasks.")
                else:
                    for item in report:
                        print(
                            f"{item['task_id']}  [{item['evidence']['status']}]  "
                            f"{item['diagnosis']}"
                        )
                        print(f"  Suggestion: {item['suggestion']} | {item['action']}")

        elif args.command == "list":
            rows = cmd_list(ledger_path=ledger_path, status_filter=args.status)
            if as_json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
            else:
                if not rows:
                    print("No tasks found.")
                else:
                    for row in rows:
                        open_flags = sum(
                            1 for f in row.get("red_flags", []) if not f.get("resolved")
                        )
                        print(
                            f"{row['task_id']}  {row['status']:<8}  "
                            f"attempt={row['attempt']}/{row['max_attempts']}  "
                            f"worker={row['worker_id'] or '-'}  "
                            f"reviewer={row['reviewer_id'] or '-'}  "
                            f"redflags={open_flags}  "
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
