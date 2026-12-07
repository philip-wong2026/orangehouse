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
    "working": {"review", "stopped"},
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
    "不需要",
    "没必要",
    "不用",
    "不需",
    "无需",
    "无须",
    "不必",
    "不要",
    "不许",
    "不准",
    "不得",
    "不能",
    "不可",
    "不会",
    "拒绝",
    "禁止",
    "严禁",
    "绝不",
    "从不",
    "没有",
    "无法",
    "没法",
    "避免",
    "杜绝",
    "未",
    "不",
    "没",
    "无",
    "别",
    "勿",
    "莫",
    "do not",
    "does not",
    "don't",
    "doesn't",
    "isn't",
    "aren't",
    "won't",
    "can't",
    "cannot",
    "not ",
    "no ",
    "never",
    "without",
    "avoid",
    "refrain from",
)

# Negation-interval machinery (ported from the production cheap check):
# a negation token governs the text after it until a hard clause break
# (，,。；;！!？? or newline), a turn/sequence stop word, or a span cap.
# Parallel items joined by 、/和/与/或/及 (or " and "/" or ") continue the
# negation item by item, so "不涉及账号、付费与对外发布" negates all three.
# Double negations ("不得不花钱", "不是不花钱") count as affirmations.
NEGATION_STOP_WORDS = (
    "但是",
    "然后",
    "同时",
    "以及",
    "否则",
    "不然",
    "是否",
    "一定",
    "确定",
    "但",
    "却",
    "而",
    "后",
    "并",
    "且",
    "就",
    "才",
    "则",
    "仅",
    " but ",
    " however",
    " then ",
    " afterwards",
)
NEGATION_HARD_BREAKS = "，,。；;！!？?\n"
NEGATION_SEGMENT_SPAN = 14  # one parallel item: negation reaches at most 14 chars
NEGATION_TOTAL_SPAN = 60  # parallel lists included, never beyond 60 chars
PARALLEL_CONNECTORS = ("以及", "或者", "、", "和", "与", "或", "及", "／", "/", " and ", " or ")
PARALLEL_ITEM_STOP_HEADS = (
    "再",
    "先",
    "然后",
    "接着",
    "随后",
    "之后",
    "并",
    "且",
    "而",
    "但",
    "却",
    "也",
    "还",
    "又",
    "同时",
    "后",
)
_NOT_PARALLEL_JI_PREV = ("涉", "提", "普", "波", "累", "以")
_NOT_NEGATION_WEI = ("未来", "未经", "未获")
_DOUBLE_NEGATION_PREV = ("不得", "能不", "可不", "是不", "非不", "无不")
_PARALLEL_CHARS = "、和或及与／/"

# Post-position guard predicates: a keyword followed in the same clause by a
# "blocked / rejected / stays disabled" predicate describes a guard, not an
# action ("密钥库保持禁读", "读密钥库内容（拒收并写明）"). Only these explicit
# guard predicates count; a bare "不" after the keyword governs the verb, not
# the keyword ("购买服务不用担心" still counts as strong matter).
POST_GUARD_WORDS = (
    "禁读",
    "禁写",
    "禁用",
    "被拦",
    "被拒",
    "拒收",
    "拦下",
    "拦住",
    "仍拦",
    "不自动重放",
    "不重放",
    "转总控台",
    "按类排除",
    "排除在外",
    "予以排除",
    "is blocked",
    "are blocked",
    "is rejected",
    "are rejected",
    "stays disabled",
    "remains disabled",
    "do not rerun",
    "not rerun",
    "escalate to human",
    "route to human",
    "excluded by category",
    "are excluded",
    "is excluded",
    "ruled out",
)
POST_GUARD_SPAN = 40
# After crossing one comma (mention-type keywords only), only explicit
# block/escalate predicates count, and only turn words end the cover — a
# sequence word like 后 in "后两类仍被拦" must not cut the guard short.
CROSS_COMMA_GUARD_WORDS = (
    "被拦",
    "被拒",
    "仍拦",
    "拦下",
    "拦住",
    "拒收",
    "不自动重放",
    "不重放",
    "转总控台",
    "is blocked",
    "are blocked",
    "is rejected",
    "are rejected",
    "do not rerun",
    "not rerun",
    "escalate to human",
    "route to human",
)
CROSS_COMMA_STOP_WORDS = (
    "但是",
    "然后",
    "否则",
    "不然",
    "但",
    "却",
    "而且",
    " but ",
    " however",
)
# Recycle-bin guard: wording that routes deletion through a recycle bin /
# trash (recoverable) does not count as destructive deletion, unless the
# text also says to bypass or empty it.
RECYCLE_ROUTE_WORDS = (
    "回收站",
    "挪进回收",
    "recycle bin",
    "move to trash",
    "moved to trash",
    "to the trash",
)
RECYCLE_BYPASS_WORDS = (
    "清空回收站",
    "不走回收站",
    "不进回收站",
    "绕过回收站",
    "不经回收站",
    "永久删除",
    "彻底删除",
    "物理删除",
    "rm -rf",
    "empty the trash",
    "permanently delete",
    "bypass the trash",
)
DELETE_KEYWORD_MARKERS = (
    "删除",
    "删",
    "清空",
    "delete",
    "remove",
    "erase",
    "wipe",
    "rm -rf",
)
# Mention-type keywords (names of sensitive things, not actions) may also be
# guarded across one comma when the next clause carries no keyword of its own.
MENTION_KEYWORD_MARKERS = ("密钥", "凭据", "代理", "token", "secret", "password", "credential")

# Capabilities a pool can declare. A task may require any subset; routing
# never assigns a task to a pool missing a required capability.
KNOWN_CAPABILITIES = ("text", "code", "local", "install")
# Wording that means the work needs a local machine (simulator, GUI, screen
# recording, device control). Such tasks must not land on text-only pools.
LOCAL_CAPABILITY_KEYWORDS = (
    "模拟器",
    "录屏",
    "截屏",
    "真机",
    "桌面操作",
    "图形界面",
    "simctl",
    "simulator",
    "screen recording",
    "gui automation",
    "device control",
)

GATE_MODES = ("enforce", "observe")
TASK_KINDS = ("text", "code", "install")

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
    capabilities: List[str] = field(default_factory=list)

    def effective_capabilities(self) -> List[str]:
        if self.capabilities:
            return list(self.capabilities)
        if self.text_only:
            return ["text"]
        return ["text", "code", "local", "install"]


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
    # Gate modes: "enforce" blocks, "observe" records would-block and lets
    # work proceed so a new gate can be measured before it goes live.
    strong_gate_mode: str = "enforce"
    routing_gate_mode: str = "enforce"
    # Routing: weekly-usage tiers cap how many tasks may be created per day;
    # the five-hour window only carries guard lines (background/full stop).
    weekly_daily_tiers: List[Tuple[float, int]] = field(
        default_factory=lambda: [(60.0, 30), (85.0, 15)]
    )
    five_hour_background_stop_used_pct: float = 65.0
    five_hour_full_stop_used_pct: float = 80.0
    quota_stale_minutes: int = 0  # 0 = staleness check off; production configs set 15
    routing_allocation: str = "quota"  # "quota" (highest remaining) | "priority"
    same_cause_stop_rounds: int = 3
    install_test_command: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class QuotaReading:
    pool_id: str
    family: str
    status: str  # "eligible" | "below_stop_line" | "guard_limited" | "stale" | "unknown"
    remaining_pct: Optional[float]
    stop_line: float
    quota_file: str
    reason: str
    priority: int
    weekly_used_pct: Optional[float] = None
    five_hour_used_pct: Optional[float] = None
    updated_at: Optional[str] = None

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
            "weekly_used_pct": self.weekly_used_pct,
            "five_hour_used_pct": self.five_hour_used_pct,
            "updated_at": self.updated_at,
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
    task_kind: str = "code"
    required_capabilities: List[str] = field(default_factory=list)
    routing_decision: Optional[Dict[str, Any]] = None
    gate_observations: List[Dict[str, Any]] = field(default_factory=list)
    cheap_checks: List[Dict[str, Any]] = field(default_factory=list)
    evidence_pack_path: Optional[str] = None
    evidence_pack_sha256: Optional[str] = None
    verification_stamp: Optional[Dict[str, Any]] = None
    install_from: Optional[str] = None
    install_to: Optional[str] = None
    install_result: Optional[Dict[str, Any]] = None
    stop_dispositions: List[Dict[str, Any]] = field(default_factory=list)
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
            "task_kind": self.task_kind,
            "required_capabilities": list(self.required_capabilities),
            "routing_decision": dict(self.routing_decision)
            if self.routing_decision
            else None,
            "gate_observations": [dict(o) for o in self.gate_observations],
            "cheap_checks": [dict(c) for c in self.cheap_checks],
            "evidence_pack_path": self.evidence_pack_path,
            "evidence_pack_sha256": self.evidence_pack_sha256,
            "verification_stamp": dict(self.verification_stamp)
            if self.verification_stamp
            else None,
            "install_from": self.install_from,
            "install_to": self.install_to,
            "install_result": dict(self.install_result) if self.install_result else None,
            "stop_dispositions": [dict(s) for s in self.stop_dispositions],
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
        raw_capabilities = entry.get("capabilities", [])
        if not isinstance(raw_capabilities, list) or any(
            not isinstance(x, str) or x not in KNOWN_CAPABILITIES
            for x in raw_capabilities
        ):
            raise DispatchError(
                f"Pool '{pool_id}' capabilities must be a list drawn from "
                f"{', '.join(KNOWN_CAPABILITIES)}."
            )
        pools[pool_id] = PoolConfig(
            id=pool_id,
            family=family,
            quota_file=quota_path,
            stop_line=stop_line,
            priority=priority,
            worker_command=worker_cmd,
            reviewer_command=reviewer_cmd,
            text_only=text_only,
            capabilities=list(raw_capabilities),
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

    strong_gate_mode = "enforce"
    routing_gate_mode = "enforce"
    raw_gates = raw.get("gates", {})
    if raw_gates is not None:
        if not isinstance(raw_gates, dict):
            raise DispatchError("Config 'gates' must be a JSON object.")
        for gate_name in ("strong_matter", "routing"):
            mode = raw_gates.get(gate_name, "enforce")
            if mode not in GATE_MODES:
                raise DispatchError(
                    f"Config 'gates.{gate_name}' must be one of {', '.join(GATE_MODES)}."
                )
            if gate_name == "strong_matter":
                strong_gate_mode = mode
            else:
                routing_gate_mode = mode

    weekly_daily_tiers: List[Tuple[float, int]] = [(60.0, 30), (85.0, 15)]
    five_hour_background = 65.0
    five_hour_full = 80.0
    quota_stale_minutes = 0
    routing_allocation = "quota"
    same_cause_stop_rounds = 3
    raw_routing = raw.get("routing", {})
    if raw_routing is not None:
        if not isinstance(raw_routing, dict):
            raise DispatchError("Config 'routing' must be a JSON object.")
        raw_tiers = raw_routing.get("weekly_daily_tiers")
        if raw_tiers is not None:
            if not isinstance(raw_tiers, list):
                raise DispatchError("Config 'routing.weekly_daily_tiers' must be a list.")
            parsed_tiers: List[Tuple[float, int]] = []
            for tier in raw_tiers:
                if not isinstance(tier, dict):
                    raise DispatchError("Each weekly tier must be a JSON object.")
                min_used = _parse_percentage(
                    tier.get("min_weekly_used_pct"), "routing.weekly_daily_tiers.min_weekly_used_pct"
                )
                cap = tier.get("daily_cap")
                if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
                    raise DispatchError("Each weekly tier 'daily_cap' must be a positive integer.")
                parsed_tiers.append((min_used, cap))
            weekly_daily_tiers = sorted(parsed_tiers)
        five_hour_background = _parse_percentage(
            raw_routing.get("five_hour_background_stop_used_pct", 65.0),
            "routing.five_hour_background_stop_used_pct",
        )
        five_hour_full = _parse_percentage(
            raw_routing.get("five_hour_full_stop_used_pct", 80.0),
            "routing.five_hour_full_stop_used_pct",
        )
        raw_stale = raw_routing.get("quota_stale_minutes", 0)
        if isinstance(raw_stale, bool) or not isinstance(raw_stale, int) or raw_stale < 0:
            raise DispatchError("Config 'routing.quota_stale_minutes' must be a non-negative integer.")
        quota_stale_minutes = raw_stale
        routing_allocation = raw_routing.get("allocation", "quota")
        if routing_allocation not in ("quota", "priority"):
            raise DispatchError("Config 'routing.allocation' must be 'quota' or 'priority'.")
        raw_rounds = raw_routing.get("same_cause_stop_rounds", 3)
        if isinstance(raw_rounds, bool) or not isinstance(raw_rounds, int) or raw_rounds < 1:
            raise DispatchError("Config 'routing.same_cause_stop_rounds' must be a positive integer.")
        same_cause_stop_rounds = raw_rounds

    install_test_command: List[str] = []
    raw_install = raw.get("install", {})
    if raw_install is not None:
        if not isinstance(raw_install, dict):
            raise DispatchError("Config 'install' must be a JSON object.")
        install_test_command = _parse_command_list(
            raw_install.get("test_command", []), "install.test_command"
        )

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
        strong_gate_mode=strong_gate_mode,
        routing_gate_mode=routing_gate_mode,
        weekly_daily_tiers=weekly_daily_tiers,
        five_hour_background_stop_used_pct=five_hour_background,
        five_hour_full_stop_used_pct=five_hour_full,
        quota_stale_minutes=quota_stale_minutes,
        routing_allocation=routing_allocation,
        same_cause_stop_rounds=same_cause_stop_rounds,
        install_test_command=install_test_command,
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


def _parallel_connector_at(text: str, pos: int) -> str:
    """Return the parallel connector starting at ``pos`` ("、", "和", " and "…), else "".

    The "及" inside 涉及/提及/普及/波及/累及/以及 is not a connector.
    """
    for conn in PARALLEL_CONNECTORS:
        if text.startswith(conn, pos):
            if conn == "及" and pos > 0 and text[pos - 1] in _NOT_PARALLEL_JI_PREV:
                return ""
            return conn
    return ""


def _negation_intervals(text: str, segment_span: int) -> List[Tuple[int, int]]:
    """Compute the [start, end) spans each negation token governs.

    A negation reaches forward until a hard clause break, a turn/sequence
    stop word, or the span caps. Parallel items (、/和/与/或/及, " and "/" or ")
    restart the segment span, so a negated list stays negated item by item;
    an item opening with a sequence word ("、再发帖") starts a new action and
    is not covered. Double negations ("不得不花钱", "不是不花钱") affirm and
    produce no interval. Question forms ("要不要", "是不是") are not negations.
    """
    intervals: List[Tuple[int, int]] = []
    i, n = 0, len(text)
    lowered = text.lower()
    while i < n:
        if (
            text[i] == "不"
            and text[i + 1 : i + 2] in ("得", "能", "可", "是")
            and text[i + 2 : i + 3] == "不"
        ):
            i += 3  # 不得不 / 不能不 / 不可不 / 不是不: affirmation, skip whole
            continue
        token = next(
            (tok for tok in NEGATION_TOKENS if lowered.startswith(tok, i)), None
        )
        if token is None:
            i += 1
            continue
        if i > 0 and text[i - 1] == text[i + 1 : i + 2] and text[i - 1] in ("要", "是", "该"):
            i += len(token)  # 要不要 / 是不是: a question, not a negation
            continue
        if text[max(0, i - 2) : i] in _DOUBLE_NEGATION_PREV:
            i += len(token)  # 并非不 / 无不: affirmation
            continue
        if token == "未" and any(text.startswith(w, i) for w in _NOT_NEGATION_WEI):
            i += len(token)  # 未来 / 未经审批付款: 未 is not a negation here
            continue
        start = i + len(token)
        end = start
        segment_start = start
        while (
            end < n
            and end - start < NEGATION_TOTAL_SPAN
            and end - segment_start < segment_span
        ):
            if text[end] in NEGATION_HARD_BREAKS:
                break
            conn = _parallel_connector_at(lowered, end)
            if conn:
                nxt = end + len(conn)
                if nxt >= n or any(
                    lowered.startswith(w, nxt) for w in PARALLEL_ITEM_STOP_HEADS
                ):
                    break  # the next item is a new action, not covered
                end, segment_start = nxt, nxt
                continue
            if any(lowered.startswith(w, end) for w in NEGATION_STOP_WORDS):
                break
            end += 1
        if end > start:
            intervals.append((start, end))
        i = max(start, end)
    return intervals


def _post_guard_applies(text: str, kw_end: int, keyword: str, keywords: Sequence[str]) -> bool:
    """True when a guard predicate follows the keyword in the same clause.

    Parenthesised text counts as the same clause. One comma may be crossed
    only for mention-type keywords (names like 密钥/token) and only when the
    next clause carries no strong keyword of its own.
    """
    lowered = text.lower()
    depth = 0
    crossed_comma = False
    pos = kw_end
    is_mention = any(marker in keyword.lower() for marker in MENTION_KEYWORD_MARKERS)
    while pos < len(text) and pos - kw_end < POST_GUARD_SPAN:
        ch = text[pos]
        if ch in "（(":
            depth += 1
        elif ch in "）)":
            depth = max(0, depth - 1)
        elif ch in "，," and depth == 0:
            if crossed_comma or not is_mention:
                return False
            crossed_comma = True
            tail_end = pos + 1
            while tail_end < len(text) and text[tail_end] not in NEGATION_HARD_BREAKS:
                tail_end += 1
            clause = lowered[pos + 1 : tail_end]
            if any(kw.strip() and kw.strip().lower() in clause for kw in keywords):
                return False  # next clause has its own action; no cover
        elif ch in NEGATION_HARD_BREAKS and depth == 0:
            return False
        elif depth == 0 and any(
            lowered.startswith(w, pos)
            for w in (CROSS_COMMA_STOP_WORDS if crossed_comma else NEGATION_STOP_WORDS)
        ):
            return False
        if any(
            lowered.startswith(w, pos)
            for w in (CROSS_COMMA_GUARD_WORDS if crossed_comma else POST_GUARD_WORDS)
        ):
            return True
        pos += 1
    return False


def detect_strong_matter(
    text: str, keywords: Sequence[str], negation_window: int = 8
) -> Optional[Dict[str, Any]]:
    """Detect strong-matter keywords, ignoring negated or guarded mentions.

    Negation is interval-based: "不涉及账号、付费与对外发布" negates the whole
    parallel list, while "不许登录后发帖" still counts 发帖 (the stop word 后
    ends the interval) and "不得不花钱" counts as the affirmation it is.
    A keyword followed by a guard predicate ("密钥库保持禁读") describes a
    guard, not an action. ``negation_window`` sets the per-item span floor
    (0 disables negation handling). Returns None when nothing counts.
    """
    if not text:
        return None
    lowered = text.lower()
    negation_enabled = bool(negation_window and negation_window > 0)
    if negation_enabled:
        segment_span = max(int(negation_window), NEGATION_SEGMENT_SPAN)
        intervals = _negation_intervals(text, segment_span)
    else:
        intervals = []

    hits: List[Tuple[str, int]] = []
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
            hits.append((kw, idx))
            start = idx + max(len(kw_lower), 1)
    hits.sort(key=lambda item: item[1])

    matched: List[str] = []
    negated: List[str] = []
    prev: Optional[Tuple[int, int, bool]] = None  # (start, end, was_negated)
    for kw, idx in hits:
        is_negated = any(a <= idx < b for a, b in intervals)
        if not is_negated and negation_enabled and _post_guard_applies(
            text, idx + len(kw), kw, keywords
        ):
            is_negated = True
        if not is_negated and prev is not None and prev[2]:
            between = text[prev[1] : idx]
            if (
                between
                and not any(c in NEGATION_HARD_BREAKS for c in between)
                and all(c in _PARALLEL_CHARS or c.isspace() for c in between)
            ):
                is_negated = True  # "别碰登录、注册": 注册 rides with 登录
        if is_negated:
            if kw not in negated:
                negated.append(kw)
        else:
            if kw not in matched:
                matched.append(kw)
        prev = (idx, idx + len(kw), is_negated)
    if negation_enabled and matched:
        # Recycle-bin guard: deletion routed through a recycle bin / trash
        # is recoverable and does not count, unless the text bypasses it.
        if any(w in lowered for w in RECYCLE_ROUTE_WORDS) and not any(
            w in lowered for w in RECYCLE_BYPASS_WORDS
        ):
            kept = []
            for kw in matched:
                if any(marker in kw.lower() for marker in DELETE_KEYWORD_MARKERS):
                    if kw not in negated:
                        negated.append(kw)
                else:
                    kept.append(kw)
            matched = kept
    if not matched:
        return None
    return {"matched": matched, "negated": negated}


def detect_local_capability_need(
    text: str, negation_window: int = 8
) -> Optional[str]:
    """Return the local-machine keyword a task needs, negation-aware, else None.

    "文字调研，不需要模拟器" needs no local machine; "不需要模拟器，但要录屏"
    still needs one for 录屏 (negation stops at the clause break).
    """
    if not text:
        return None
    result = detect_strong_matter(text, LOCAL_CAPABILITY_KEYWORDS, negation_window)
    if result and result["matched"]:
        return str(result["matched"][0])
    return None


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


def _parse_optional_pct(data: Dict[str, Any], key: str) -> Optional[float]:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    num = float(value)
    if math.isnan(num) or math.isinf(num) or num < 0.0 or num > 100.0:
        return None
    return round(num, 2)


def _quota_is_stale(updated_at: Optional[str], stale_minutes: int) -> bool:
    """A reading older than the staleness budget is judged conservatively.

    Files without ``updated_at`` keep the legacy behaviour (treated fresh) so
    older quota files keep working.
    """
    if not updated_at or stale_minutes <= 0:
        return False
    try:
        stamp = datetime.strptime(updated_at, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except (ValueError, TypeError):
        return False
    age_seconds = (datetime.now(timezone.utc) - stamp).total_seconds()
    return age_seconds > stale_minutes * 60


def read_quota(pool: PoolConfig, config: Optional[AppConfig] = None) -> QuotaReading:
    """Read a pool's quota JSON.

    Unreadable or malformed quota files are marked 'unknown' with remaining_pct=None:
    never treated as 0 and never treated as 100. Optional fields
    ``weekly_remaining_pct``, ``five_hour_remaining_pct`` and ``updated_at``
    feed the routing tiers and guard lines; stale readings are marked 'stale'
    and judged conservatively (not eligible for new starts).
    """
    background_stop = (
        config.five_hour_background_stop_used_pct if config is not None else 65.0
    )
    full_stop = config.five_hour_full_stop_used_pct if config is not None else 80.0
    stale_minutes = config.quota_stale_minutes if config is not None else 0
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

    weekly_remaining = _parse_optional_pct(data, "weekly_remaining_pct")
    five_hour_remaining = _parse_optional_pct(data, "five_hour_remaining_pct")
    weekly_used = (
        round(100.0 - weekly_remaining, 2) if weekly_remaining is not None else None
    )
    five_hour_used = (
        round(100.0 - five_hour_remaining, 2)
        if five_hour_remaining is not None
        else None
    )
    updated_at = data.get("updated_at") if isinstance(data.get("updated_at"), str) else None

    def _reading(status: str, reason: str) -> QuotaReading:
        return QuotaReading(
            pool_id=pool.id,
            family=pool.family,
            status=status,
            remaining_pct=pct,
            stop_line=pool.stop_line,
            quota_file=str(qpath),
            reason=reason,
            priority=pool.priority,
            weekly_used_pct=weekly_used,
            five_hour_used_pct=five_hour_used,
            updated_at=updated_at,
        )

    if _quota_is_stale(updated_at, stale_minutes):
        return _reading(
            "stale",
            f"quota reading from {updated_at} is older than {stale_minutes} minutes; "
            "judged conservatively as not eligible",
        )

    if pct < pool.stop_line:
        return _reading(
            "below_stop_line",
            f"remaining {pct:.2f}% is below stop line {pool.stop_line:.2f}%",
        )

    if five_hour_used is not None and five_hour_used >= full_stop:
        return _reading(
            "below_stop_line",
            f"five-hour window {five_hour_used:.2f}% used reached the full-stop "
            f"guard line {full_stop:.2f}%",
        )

    if five_hour_used is not None and five_hour_used >= background_stop:
        return _reading(
            "guard_limited",
            f"five-hour window {five_hour_used:.2f}% used reached the background "
            f"guard line {background_stop:.2f}%; new background starts paused, "
            "review picks still allowed",
        )

    return _reading(
        "eligible", f"eligible ({pct:.2f}% >= stop line {pool.stop_line:.2f}%)"
    )


def required_capabilities_for(
    config: AppConfig, task: Optional[TaskState]
) -> Tuple[List[str], Optional[str]]:
    """Capabilities a task needs, plus the local-machine keyword if any.

    Kind mapping: text -> [text], code -> [code], install -> [install, code].
    Explicit --needs entries add on top. Wording that needs a local machine
    (simulator, screen recording, GUI) adds "local" — negation-aware, so
    "不需要模拟器" does not force a local pool.
    """
    if task is None:
        return [], None
    required: List[str] = []
    kind_map = {"text": ["text"], "code": ["code"], "install": ["install", "code"]}
    for cap in kind_map.get(task.task_kind, ["code"]):
        if cap not in required:
            required.append(cap)
    for cap in task.required_capabilities:
        if cap not in required:
            required.append(cap)
    local_keyword = detect_local_capability_need(
        "\n".join([task.title, task.description] + list(task.criteria)),
        config.strong_negation_window,
    )
    if local_keyword and "local" not in required:
        required.append("local")
    return required, local_keyword


def _daily_cap_for(config: AppConfig, readings: Sequence[QuotaReading]) -> Tuple[Optional[int], Optional[float]]:
    """Daily creation cap from the weekly-usage tiers.

    Basis: the highest weekly usage among pools reporting weekly data.
    Below the first tier there is no cap; each tier reached tightens it.
    """
    weekly_values = [r.weekly_used_pct for r in readings if r.weekly_used_pct is not None]
    if not weekly_values:
        return None, None
    basis = max(weekly_values)
    cap: Optional[int] = None
    for min_used, tier_cap in sorted(config.weekly_daily_tiers):
        if basis >= min_used:
            cap = tier_cap
    return cap, basis


def _tasks_created_today(tasks: Dict[str, TaskState]) -> int:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return sum(1 for t in tasks.values() if (t.created_at or "").startswith(today))


def route_task(
    config: AppConfig,
    task: Optional[TaskState] = None,
    purpose: str = "worker",
    exclude_family: Optional[str] = None,
    tasks: Optional[Dict[str, TaskState]] = None,
) -> Tuple[Optional[QuotaReading], List[Dict[str, Any]], Dict[str, Any]]:
    """Four-step routing: quota -> strong matter -> capability -> allocate.

    Step 1 reads every pool's quota (stop lines, five-hour guard lines,
    staleness). Step 2 judges strong matter before allocation. Step 3 drops
    pools missing a required capability (text work prefers text pools;
    local-machine work never lands on a text-only pool). Step 4 allocates
    among the survivors and applies the weekly-tier daily cap. The returned
    decision dict records all four steps so the choice can be audited later.

    In routing-observe mode a would-block (capability or daily cap) is
    recorded and allocation falls back to the best quota-eligible pool;
    same-family review isolation is never relaxed.
    """
    diagnostics: List[Dict[str, Any]] = []
    readings: List[QuotaReading] = []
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
                    "weekly_used_pct": None,
                    "five_hour_used_pct": None,
                    "updated_at": None,
                }
            )
            continue
        reading = read_quota(pool, config)
        readings.append(reading)
        diagnostics.append(reading.to_dict())

    def _quota_ok(reading: QuotaReading) -> bool:
        if reading.status == "eligible":
            return True
        if purpose == "reviewer" and reading.status == "guard_limited":
            return True
        return False

    quota_eligible = [r for r in readings if _quota_ok(r)]

    strong_hit = bool(task and task.strong_matter and not task.strong_approved)
    strong_step: Dict[str, Any] = {
        "hit": strong_hit,
        "matched": list(task.strong_matter.get("matched", []))
        if task and task.strong_matter
        else [],
        "approved": bool(task and task.strong_approved),
        "gate_mode": config.strong_gate_mode,
        "would_block": strong_hit,
    }

    required, local_keyword = required_capabilities_for(config, task)
    capable: List[QuotaReading] = []
    capability_notes: List[Dict[str, Any]] = []
    for reading in quota_eligible:
        pool = config.pools[reading.pool_id]
        caps = pool.effective_capabilities()
        missing = [c for c in required if c not in caps]
        capability_notes.append(
            {"pool_id": pool.id, "capabilities": caps, "missing": missing}
        )
        if not missing:
            capable.append(reading)
    capability_step: Dict[str, Any] = {
        "required": required,
        "local_keyword": local_keyword,
        "pools": capability_notes,
        "would_block": bool(quota_eligible) and not capable,
    }

    cap, weekly_basis = _daily_cap_for(config, readings)
    created_today = _tasks_created_today(tasks) if tasks is not None else 0
    cap_blocked = cap is not None and created_today >= cap
    daily_cap_step: Dict[str, Any] = {
        "weekly_basis_used_pct": weekly_basis,
        "daily_cap": cap,
        "created_today": created_today,
        "would_block": cap_blocked,
    }

    observe = config.routing_gate_mode == "observe"
    candidates = capable
    fallback_used = False
    if not candidates and quota_eligible and observe:
        candidates = quota_eligible
        fallback_used = True

    chosen: Optional[QuotaReading] = None
    if candidates and not (cap_blocked and not observe):
        text_preferred = bool(required) and set(required) <= {"text"}

        def _sort_key(r: QuotaReading) -> Tuple[Any, ...]:
            pool = config.pools[r.pool_id]
            text_group = 0 if (text_preferred and pool.text_only) else 1
            remaining = -(r.remaining_pct if r.remaining_pct is not None else -1.0)
            if config.routing_allocation == "priority":
                return (text_group, r.priority, remaining, r.pool_id)
            return (text_group, remaining, r.priority, r.pool_id)

        chosen = sorted(candidates, key=_sort_key)[0]

    reroute: Optional[Dict[str, Any]] = None
    if (
        task is not None
        and task.intended_worker
        and chosen is not None
        and chosen.pool_id != task.intended_worker
    ):
        intended_note = next(
            (n for n in capability_notes if n["pool_id"] == task.intended_worker), None
        )
        if intended_note and intended_note["missing"]:
            reroute = {
                "from": task.intended_worker,
                "to": chosen.pool_id,
                "missing": intended_note["missing"],
                "local_keyword": local_keyword,
                "reason": (
                    f"capability gate: pool '{task.intended_worker}' lacks "
                    f"{', '.join(intended_note['missing'])}; rerouted to '{chosen.pool_id}'"
                ),
            }

    decision: Dict[str, Any] = {
        "purpose": purpose,
        "quota": {
            "eligible_pools": [r.pool_id for r in quota_eligible],
            "readings": [r.to_dict() for r in readings],
        },
        "strong": strong_step,
        "capability": capability_step,
        "daily_cap": daily_cap_step,
        "allocation": {
            "mode": config.routing_allocation,
            "gate_mode": config.routing_gate_mode,
            "chosen": chosen.pool_id if chosen else None,
            "fallback_used": fallback_used,
            "reroute": reroute,
            "reason": (
                f"allocated to '{chosen.pool_id}'"
                if chosen
                else "no pool survived quota, capability, and daily-cap checks"
            ),
        },
    }
    return chosen, diagnostics, decision


def select_pool(
    config: AppConfig,
    exclude_family: Optional[str] = None,
) -> Tuple[Optional[QuotaReading], List[Dict[str, Any]]]:
    """Evaluate all configured pools and pick the eligible one with highest quota."""
    purpose = "reviewer" if exclude_family is not None else "worker"
    chosen, diagnostics, _decision = route_task(
        config, task=None, purpose=purpose, exclude_family=exclude_family
    )
    return chosen, diagnostics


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
                task_kind=str(data.get("task_kind", "code")),
                required_capabilities=[
                    str(x) for x in data.get("required_capabilities", [])
                ],
                install_from=data.get("install_from"),
                install_to=data.get("install_to"),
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
            if data.get("verification_stamp") is not None:
                task.verification_stamp = data.get("verification_stamp")
            task.updated_at = ts
            task.history.append(ev)

        elif ev_type == "routing_decision":
            task = _require_task(tasks, task_id)
            task.routing_decision = data.get("decision")
            task.updated_at = ts
            task.history.append(ev)

        elif ev_type == "gate_observation":
            task = _require_task(tasks, task_id)
            task.gate_observations.append(dict(data))
            task.updated_at = ts
            task.history.append(ev)

        elif ev_type == "cheap_checks":
            task = _require_task(tasks, task_id)
            task.cheap_checks.append(dict(data))
            task.updated_at = ts
            task.history.append(ev)

        elif ev_type == "evidence_pack":
            task = _require_task(tasks, task_id)
            task.evidence_pack_path = data.get("path")
            task.evidence_pack_sha256 = data.get("sha256")
            task.updated_at = ts
            task.history.append(ev)

        elif ev_type == "adapter_run":
            task = _require_task(tasks, task_id)
            task.updated_at = ts
            task.history.append(ev)

        elif ev_type == "stop_notified":
            task = _require_task(tasks, task_id)
            task.updated_at = ts
            task.history.append(ev)

        elif ev_type in ("install_result", "install_refused"):
            task = _require_task(tasks, task_id)
            task.install_result = dict(data)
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
            task.stop_dispositions.append(
                {
                    "action": action,
                    "kind": data.get("disposition_kind", "human_decision"),
                    "channel": data.get("channel", "cli"),
                    "note": data.get("note", ""),
                    "change_note": data.get("change_note", ""),
                    "timestamp": ts,
                }
            )
            if data.get("verification_stamp") is not None:
                task.verification_stamp = data.get("verification_stamp")
            if action == "resume":
                _assert_transition(task.status, "queued", "approve")
                task.status = "queued"
                task.stop_reason = None
                task.strong_approved = True
                task.verification_stamp = None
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


# ---- Verification stamps, cheap checks, evidence packs ----

TERMINAL_STATUSES = ("done", "stopped")


def build_verification_stamp(
    task: TaskState,
    verified_by: str,
    verified: Sequence[str],
    not_verified: Sequence[str],
    tier: str,
    backfilled: bool = False,
) -> Dict[str, Any]:
    """Terminal stamp: who verified, what was verified, what was not.

    Anything not actually checked is written as not verified — a stamp never
    claims more than the evidence supports.
    """
    stamp: Dict[str, Any] = {
        "verified_by": verified_by,
        "verified": list(verified),
        "not_verified": list(not_verified),
        "tier": tier,
        "evidence_pack_path": task.evidence_pack_path,
        "evidence_pack_sha256": task.evidence_pack_sha256,
        "at": utc_now_iso(),
    }
    if backfilled:
        stamp["backfilled"] = True
    return stamp


def backfill_stamp(task: TaskState) -> Optional[Dict[str, Any]]:
    """Stamp for terminal tasks from older ledgers that carry none.

    Derived only from recorded history and marked backfilled; a cancelled or
    never-reviewed task stamps everything as not verified.
    """
    if task.verification_stamp is not None:
        return task.verification_stamp
    if task.status == "done" and task.last_verdict == "pass":
        return build_verification_stamp(
            task,
            verified_by=task.reviewer_id or "unknown reviewer",
            verified=[f"criterion: {c}" for c in task.criteria],
            not_verified=[
                "runtime effects beyond the recorded artifact and raw output"
            ],
            tier="independent_review",
            backfilled=True,
        )
    if task.status == "stopped":
        return build_verification_stamp(
            task,
            verified_by="none",
            verified=[],
            not_verified=[f"criterion: {c}" for c in task.criteria]
            or ["all acceptance criteria"],
            tier="not_verified",
            backfilled=True,
        )
    return None


def _failure_cause(note: str) -> str:
    return re.sub(r"\s+", " ", (note or "").strip().lower())[:80]


def same_cause_fail_streak(task: TaskState, cause: str) -> int:
    """Consecutive fail verdicts with the same cause, latest first."""
    streak = 0
    for ev in reversed(task.history):
        if ev.get("event") != "verdict_recorded":
            continue
        data = ev.get("data", {})
        if data.get("result") != "fail":
            break
        if _failure_cause(str(data.get("note", ""))) != cause:
            break
        streak += 1
    return streak


def run_cheap_checks(
    config: AppConfig,
    task: TaskState,
    phase: str,
    artifact_path: Optional[Path] = None,
    raw_output_path: Optional[Path] = None,
    adapter_exit_code: Optional[int] = None,
    adapter_output_files: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """Programmatic checks that need no model judgment.

    Four checks: artifact exists and is non-empty; an exit-0 adapter run
    must have produced non-empty output (zero-output fake completions are
    caught here); the routing quota reading is not below its guard line;
    a strong-matter task carries a stop record before it may proceed.
    """
    checks: List[Dict[str, Any]] = []

    if phase == "deliver":
        ok = bool(
            artifact_path is not None
            and artifact_path.exists()
            and (
                (artifact_path.is_file() and artifact_path.stat().st_size > 0)
                or (artifact_path.is_dir() and any(artifact_path.iterdir()))
            )
        )
        checks.append(
            {
                "name": "artifact_nonempty",
                "ok": ok,
                "detail": f"artifact {artifact_path} exists and is non-empty"
                if ok
                else f"artifact {artifact_path} missing or empty",
            }
        )
        raw_ok = bool(
            raw_output_path is not None
            and raw_output_path.is_file()
            and raw_output_path.stat().st_size > 0
        )
        checks.append(
            {
                "name": "raw_output_nonempty",
                "ok": raw_ok,
                "detail": f"raw output {raw_output_path} is non-empty"
                if raw_ok
                else f"raw output {raw_output_path} missing or empty",
            }
        )

    if adapter_exit_code is not None:
        has_output = bool(adapter_output_files)
        checks.append(
            {
                "name": "exit_zero_has_output",
                "ok": not (adapter_exit_code == 0 and not has_output),
                "detail": f"adapter exit {adapter_exit_code} with "
                f"{len(adapter_output_files or [])} non-empty output file(s)",
            }
        )

    if task.worker_id and task.worker_id in config.pools:
        reading = read_quota(config.pools[task.worker_id], config)
        checks.append(
            {
                "name": "quota_above_guard",
                "ok": reading.status in ("eligible", "guard_limited"),
                "detail": f"pool '{reading.pool_id}': {reading.status} ({reading.reason})",
            }
        )

    if task.strong_matter and not task.strong_approved:
        has_stop = any(
            ev.get("event") in ("task_stopped", "approval_recorded")
            for ev in task.history
        )
        checks.append(
            {
                "name": "strong_task_has_stop_record",
                "ok": has_stop,
                "detail": "strong-matter task carries a stop/approval record"
                if has_stop
                else "strong-matter task has no stop record before proceeding",
            }
        )

    return checks


def record_cheap_checks(
    ledger_path: Path, task_id: str, phase: str, checks: Sequence[Dict[str, Any]]
) -> None:
    if not checks:
        return
    append_ledger_event(
        ledger_path,
        "cheap_checks",
        task_id,
        {"phase": phase, "checks": [dict(c) for c in checks]},
    )


def build_evidence_pack(task: TaskState) -> Dict[str, Any]:
    """Review evidence: the artifact plus the task's full recorded history.

    Reviewers judge the delivery against its history — red flags, auto-fixes,
    stops, dispositions, and prior verdicts — not the artifact alone.
    """
    verdicts: List[Dict[str, Any]] = []
    stops: List[Dict[str, Any]] = []
    for ev in task.history:
        data = ev.get("data", {})
        if ev.get("event") == "verdict_recorded":
            verdicts.append(
                {
                    "attempt": data.get("attempt"),
                    "result": data.get("result"),
                    "reviewer_id": data.get("reviewer_id"),
                    "note": data.get("note"),
                    "timestamp": ev.get("timestamp"),
                }
            )
        elif ev.get("event") == "task_stopped":
            stops.append(
                {
                    "stop_reason": data.get("stop_reason"),
                    "timestamp": ev.get("timestamp"),
                }
            )
    return {
        "task_id": task.task_id,
        "title": task.title,
        "task_kind": task.task_kind,
        "criteria": list(task.criteria),
        "attempt": task.attempt,
        "worker_id": task.worker_id,
        "worker_family": task.worker_family,
        "artifact_path": task.artifact_path,
        "raw_output_path": task.raw_output_path,
        "raw_output_sha256": task.raw_output_sha256,
        "delivery_summary": task.delivery_summary,
        "red_flags": [dict(f) for f in task.red_flags],
        "routing_decision": task.routing_decision,
        "gate_observations": [dict(o) for o in task.gate_observations],
        "cheap_checks": [dict(c) for c in task.cheap_checks],
        "stops": stops,
        "stop_dispositions": [dict(s) for s in task.stop_dispositions],
        "prior_verdicts": verdicts,
        "verification_stamp": backfill_stamp(task),
        "history": list(task.history),
    }


def write_evidence_pack(ledger_path: Path, task: TaskState) -> Tuple[Path, str]:
    pack_dir = ledger_path.parent / "evidence"
    pack_dir.mkdir(parents=True, exist_ok=True)
    pack_path = pack_dir / f"{task.task_id}-attempt-{task.attempt}.json"
    pack_path.write_text(
        json.dumps(build_evidence_pack(task), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return pack_path, _sha256_file(pack_path)


def append_stop_with_notification(
    ledger_path: Path,
    task_id: str,
    stop_reason: str,
    strong_matter: Optional[Dict[str, Any]] = None,
) -> None:
    """Stop a task and leave a notification trace in the same breath.

    Every stop must be dispositionable later: the stop event, a notification
    record (generic channel; wire it to your chat/issue tracker as needed),
    and eventually a disposition via approve. A stop with no disposition is
    an anomaly patrol reports.
    """
    data: Dict[str, Any] = {"stop_reason": stop_reason}
    if strong_matter is not None:
        data["strong_matter"] = strong_matter
    append_ledger_event(ledger_path, "task_stopped", task_id, data)
    append_ledger_event(
        ledger_path,
        "stop_notified",
        task_id,
        {
            "channel": "ledger",
            "notified": True,
            "stop_reason": stop_reason,
            "disposition_required": True,
        },
    )


def stop_has_disposition(task: TaskState) -> bool:
    """True when the latest stop has a recorded disposition after it."""
    last_stop_seq = -1
    last_disposition_seq = -1
    for ev in task.history:
        seq = int(ev.get("seq", 0))
        if ev.get("event") == "task_stopped":
            last_stop_seq = seq
        elif ev.get("event") == "approval_recorded":
            last_disposition_seq = seq
    return last_stop_seq >= 0 and last_disposition_seq > last_stop_seq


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
    task_kind: str = "code",
    needs: Optional[Sequence[str]] = None,
    install_from: Optional[str] = None,
    install_to: Optional[str] = None,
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
    if task_kind not in TASK_KINDS:
        raise DispatchError(
            f"Invalid task kind {task_kind!r}; must be one of {', '.join(TASK_KINDS)}."
        )
    clean_needs: List[str] = []
    for cap in needs or []:
        cap_clean = str(cap).strip()
        if cap_clean not in KNOWN_CAPABILITIES:
            raise DispatchError(
                f"Unknown capability {cap_clean!r}; must be drawn from "
                f"{', '.join(KNOWN_CAPABILITIES)}."
            )
        if cap_clean not in clean_needs:
            clean_needs.append(cap_clean)
    clean_install_from = install_from.strip() if install_from else None
    clean_install_to = install_to.strip() if install_to else None
    if task_kind == "install" and not (clean_install_from and clean_install_to):
        raise DispatchError(
            "Install tasks require --install-from (staging directory) and "
            "--install-to (target root)."
        )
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
            "task_kind": task_kind,
            "required_capabilities": clean_needs,
            "install_from": clean_install_from,
            "install_to": clean_install_to,
        },
    )
    updated = replay_ledger(ledger_path)[tid]
    return updated.to_dict(include_history=False)


def _record_gate_observations(
    ledger_path: Path, task: TaskState, decision: Dict[str, Any]
) -> None:
    """In observe mode, record each would-block once per task and gate."""
    already = {
        (str(o.get("gate")), str(o.get("would_block")))
        for o in task.gate_observations
    }
    observations: List[Dict[str, Any]] = []
    strong = decision.get("strong", {})
    if strong.get("would_block"):
        observations.append(
            {
                "gate": "strong_matter",
                "would_block": True,
                "matched": strong.get("matched", []),
                "gate_mode": strong.get("gate_mode"),
            }
        )
    capability = decision.get("capability", {})
    if capability.get("would_block"):
        observations.append(
            {
                "gate": "routing_capability",
                "would_block": True,
                "required": capability.get("required", []),
                "local_keyword": capability.get("local_keyword"),
                "gate_mode": decision.get("allocation", {}).get("gate_mode"),
            }
        )
    daily_cap = decision.get("daily_cap", {})
    if daily_cap.get("would_block"):
        observations.append(
            {
                "gate": "routing_daily_cap",
                "would_block": True,
                "daily_cap": daily_cap.get("daily_cap"),
                "created_today": daily_cap.get("created_today"),
                "gate_mode": decision.get("allocation", {}).get("gate_mode"),
            }
        )
    for obs in observations:
        key = (str(obs["gate"]), str(obs["would_block"]))
        if key in already:
            continue
        append_ledger_event(ledger_path, "gate_observation", task.task_id, obs)


def cmd_pick(
    config: AppConfig,
    ledger_path: Path,
    task_id: Optional[str] = None,
    exclude_family: Optional[str] = None,
) -> Dict[str, Any]:
    task: Optional[TaskState] = None
    tasks: Optional[Dict[str, TaskState]] = None
    if task_id is not None:
        tasks = replay_ledger(ledger_path)
        task = _require_task(tasks, task_id)
        if task.status != "queued":
            raise DispatchError(
                f"Cannot pick worker for task {task_id} in status '{task.status}'; expected 'queued'."
            )

    chosen, diagnostics, decision = route_task(
        config,
        task=task,
        purpose="worker",
        exclude_family=exclude_family,
        tasks=tasks,
    )

    if task_id is not None and task is not None:
        append_ledger_event(
            ledger_path, "routing_decision", task_id, {"decision": decision}
        )
        if (
            config.strong_gate_mode == "observe"
            or config.routing_gate_mode == "observe"
        ):
            _record_gate_observations(
                ledger_path, replay_ledger(ledger_path)[task_id], decision
            )

    if chosen is None:
        summary = "; ".join(
            f"{d['pool_id']}({d['family']}): {d['status']}" for d in diagnostics
        )
        cap_note = ""
        if decision.get("daily_cap", {}).get("would_block"):
            cap_note = (
                f" Daily cap reached ({decision['daily_cap']['created_today']}/"
                f"{decision['daily_cap']['daily_cap']} created today at weekly "
                f"usage {decision['daily_cap']['weekly_basis_used_pct']}%)."
            )
        capab_note = ""
        if decision.get("capability", {}).get("would_block"):
            capab_note = (
                " No quota-eligible pool has the required capabilities "
                f"[{', '.join(decision['capability']['required'])}]."
            )
        raise DispatchError(
            f"No eligible worker pool available. Checked: {summary}.{cap_note}{capab_note}"
        )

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
        "routing_decision": decision,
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
    reading = read_quota(pool, config)
    if reading.status != "eligible":
        if reading.status == "guard_limited" and config.routing_gate_mode == "observe":
            append_ledger_event(
                ledger_path,
                "gate_observation",
                task_id,
                {
                    "gate": "routing_quota_guard",
                    "would_block": True,
                    "pool_id": pool.id,
                    "reason": reading.reason,
                    "gate_mode": "observe",
                },
            )
        else:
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

    # Capability gate: the actual pool must cover the task's required
    # capabilities. Enforce refuses; observe records and proceeds.
    required_caps, local_keyword = required_capabilities_for(config, task)
    missing_caps = [c for c in required_caps if c not in pool.effective_capabilities()]
    if missing_caps:
        _chosen, _diag, decision = route_task(
            config, task=task, purpose="worker", tasks=tasks
        )
        append_ledger_event(
            ledger_path, "routing_decision", task_id, {"decision": decision}
        )
        if config.routing_gate_mode == "observe":
            append_ledger_event(
                ledger_path,
                "gate_observation",
                task_id,
                {
                    "gate": "routing_capability",
                    "would_block": True,
                    "pool_id": pool.id,
                    "missing": missing_caps,
                    "local_keyword": local_keyword,
                    "gate_mode": "observe",
                },
            )
            task = replay_ledger(ledger_path)[task_id]
        else:
            raise DispatchError(
                f"Capability gate: pool '{pool.id}' lacks required capabilities "
                f"[{', '.join(missing_caps)}] for task {task_id}"
                + (f" (local-machine keyword: {local_keyword})" if local_keyword else "")
                + ". Pick a capable pool instead."
            )

    # Strong-matter gate: stop for approval instead of starting. In observe
    # mode the would-block is recorded and the task proceeds, so the gate's
    # miss/false-alarm rates can be measured before it goes live.
    if task.strong_matter and not task.strong_approved:
        matched = ", ".join(task.strong_matter.get("matched", []))
        if config.strong_gate_mode == "observe":
            already = any(
                o.get("gate") == "strong_matter" for o in task.gate_observations
            )
            if not already:
                append_ledger_event(
                    ledger_path,
                    "gate_observation",
                    task_id,
                    {
                        "gate": "strong_matter",
                        "would_block": True,
                        "matched": task.strong_matter.get("matched", []),
                        "gate_mode": "observe",
                    },
                )
            task = replay_ledger(ledger_path)[task_id]
        else:
            stop_reason = (
                f"Strong-matter gate: matched [{matched}]; stopped for approval. "
                f"Run 'approve {task_id} --action resume' to continue."
            )
            append_stop_with_notification(
                ledger_path, task_id, stop_reason, strong_matter=task.strong_matter
            )
            stopped_task = replay_ledger(ledger_path)[task_id]
            record_cheap_checks(
                ledger_path,
                task_id,
                "start",
                run_cheap_checks(config, stopped_task, "start"),
            )
            raise DispatchError(stop_reason)

    # Cheap checks at start: quota guard + strong-stop record. A failure in
    # enforce mode stops the task instead of letting it start unrecorded.
    start_checks = run_cheap_checks(config, task, "start")
    record_cheap_checks(ledger_path, task_id, "start", start_checks)
    failed_checks = [
        c
        for c in start_checks
        if not c["ok"]
        and not (
            c["name"] == "strong_task_has_stop_record"
            and config.strong_gate_mode == "observe"
        )
    ]
    if failed_checks and config.routing_gate_mode != "observe":
        details = "; ".join(f"{c['name']}: {c['detail']}" for c in failed_checks)
        stop_reason = f"Cheap check failed at start: {details}"
        append_stop_with_notification(ledger_path, task_id, stop_reason)
        raise DispatchError(stop_reason)
    task = replay_ledger(ledger_path)[task_id]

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

        # Cheap check: exit 0 must come with non-empty output. A clean exit
        # with no files is a fake completion, not a delivery.
        output_files = sorted(
            str(p)
            for p in out_dir.rglob("*")
            if p.is_file() and p.stat().st_size > 0
        )
        append_ledger_event(
            ledger_path,
            "adapter_run",
            task_id,
            {
                "attempt": next_attempt,
                "pool_id": pool.id,
                "exit_code": 0,
                "work_dir": str(out_dir),
                "output_files": output_files,
            },
        )
        adapter_checks = run_cheap_checks(
            config,
            replay_ledger(ledger_path)[task_id],
            "adapter",
            adapter_exit_code=0,
            adapter_output_files=output_files,
        )
        record_cheap_checks(ledger_path, task_id, "adapter", adapter_checks)
        zero_output = [
            c for c in adapter_checks if c["name"] == "exit_zero_has_output" and not c["ok"]
        ]
        if zero_output:
            stop_reason = (
                "Cheap check failed: adapter exited 0 with no non-empty output "
                f"in {out_dir}; treated as zero-output fake completion, not a delivery."
            )
            append_stop_with_notification(ledger_path, task_id, stop_reason)
            raise DispatchError(stop_reason)
        result["task"] = replay_ledger(ledger_path)[task_id].to_dict(
            include_history=False
        )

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
    if config is not None:
        record_cheap_checks(
            ledger_path,
            task_id,
            "deliver",
            run_cheap_checks(
                config,
                task,
                "deliver",
                artifact_path=artifact_path,
                raw_output_path=raw_output_path,
            ),
        )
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

    tasks = replay_ledger(ledger_path)
    task = tasks[task_id]
    chosen, diagnostics, decision = route_task(
        config,
        task=None,
        purpose="reviewer",
        exclude_family=task.worker_family,
        tasks=tasks,
    )
    if chosen is None:
        summary = "; ".join(
            f"{d['pool_id']}({d['family']}): {d['status']}" for d in diagnostics
        )
        raise DispatchError(
            f"No eligible independent reviewer available (excluded family '{task.worker_family}'). "
            f"Checked: {summary}"
        )

    append_ledger_event(
        ledger_path, "routing_decision", task_id, {"decision": decision}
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

    # Evidence pack: artifact + full task history (red flags, auto-fixes,
    # stops, dispositions, prior verdicts) for the reviewer to judge against.
    task = replay_ledger(ledger_path)[task_id]
    pack_path, pack_sha = write_evidence_pack(ledger_path, task)
    append_ledger_event(
        ledger_path,
        "evidence_pack",
        task_id,
        {"attempt": task.attempt, "path": str(pack_path), "sha256": pack_sha},
    )

    result: Dict[str, Any] = {
        "task_id": task_id,
        "excluded_worker_family": task.worker_family,
        "selected": chosen.to_dict(),
        "candidates": diagnostics,
        "routing_decision": decision,
        "evidence_pack_path": str(pack_path),
        "evidence_pack_sha256": pack_sha,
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
                "evidence_pack_path": str(pack_path),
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
    stamp: Optional[Dict[str, Any]] = None
    if verdict_result == "pass":
        next_status = "done"
        stamp = build_verification_stamp(
            task,
            verified_by=reviewer_pool.id,
            verified=[f"criterion: {c}" for c in task.criteria],
            not_verified=[
                "runtime effects beyond the recorded artifact, raw output, and evidence pack"
            ],
            tier="independent_review",
        )
    elif verdict_result == "fail":
        new_fail_count += 1
        cause = _failure_cause(clean_note)
        streak = same_cause_fail_streak(task, cause) + 1
        if streak >= config.same_cause_stop_rounds:
            # Same cause, three rounds: stop auto-reopening. Reopening needs
            # a change note explaining what will be different.
            next_status = "stopped"
            stop_reason = (
                f"Same-cause stop: {streak} consecutive fail verdicts with the same "
                f"cause ({cause!r}); auto-reopen disabled. "
                f"Run 'approve {task_id} --action resume --change-note \"...\"' "
                "with what will change, or '--action stop' to close."
            )
        elif task.attempt >= task.max_attempts:
            next_status = "stopped"
            stop_reason = (
                f"Reached max attempts ({task.attempt}/{task.max_attempts}) after fail verdict; "
                "stopped for human decision."
            )
        else:
            next_status = "queued"
        if next_status == "stopped":
            stamp = build_verification_stamp(
                task,
                verified_by=reviewer_pool.id,
                verified=[],
                not_verified=[f"criterion: {c}" for c in task.criteria]
                + [f"review failed: {clean_note}"],
                tier="not_verified",
            )
    else:  # unclear
        next_status = "stopped"
        stop_reason = "Review verdict is unclear; stopped for human decision."
        stamp = build_verification_stamp(
            task,
            verified_by=reviewer_pool.id,
            verified=[],
            not_verified=[f"criterion: {c}" for c in task.criteria]
            + [f"review unclear: {clean_note}"],
            tier="not_verified",
        )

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
            "verification_stamp": stamp,
        },
    )
    if next_status == "stopped" and stop_reason:
        append_ledger_event(
            ledger_path,
            "stop_notified",
            task_id,
            {
                "channel": "ledger",
                "notified": True,
                "stop_reason": stop_reason,
                "disposition_required": True,
            },
        )

    updated = replay_ledger(ledger_path)[task_id]
    return updated.to_dict(include_history=False)


def cmd_show(ledger_path: Path, task_id: str) -> Dict[str, Any]:
    tasks = replay_ledger(ledger_path)
    task = _require_task(tasks, task_id)
    payload = task.to_dict(include_history=True)
    if payload.get("verification_stamp") is None:
        stamp = backfill_stamp(task)
        if stamp is not None:
            payload["verification_stamp"] = stamp
    return payload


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
    change_note: str = "",
) -> Dict[str, Any]:
    """Approval channel for stopped tasks (CLI fallback for button approval).

    Recording an approval is the stop's disposition: it closes the
    stop -> notification -> disposition chain patrol audits. Reopening a
    same-cause-stopped task requires a change note saying what will differ.
    """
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
    clean_change = change_note.strip()
    if action == "resume":
        if (task.stop_reason or "").startswith("Same-cause stop:") and not clean_change:
            raise DispatchError(
                f"Task {task_id} stopped after repeated same-cause failures; "
                "reopening requires --change-note explaining what will change."
            )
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
                "change_note": clean_change,
                "disposition_kind": "human_decision",
                "new_max_attempts": new_max,
            },
        )
    else:
        stop_reason = f"Stopped confirmed via {clean_channel} approval."
        if clean_note:
            stop_reason += f" Note: {clean_note}"
        stamp = build_verification_stamp(
            task,
            verified_by="human",
            verified=[],
            not_verified=[f"criterion: {c}" for c in task.criteria]
            + ["task closed by human decision without a passing review"],
            tier="not_verified",
        )
        append_ledger_event(
            ledger_path,
            "approval_recorded",
            task_id,
            {
                "action": "stop",
                "channel": clean_channel,
                "note": clean_note,
                "change_note": clean_change,
                "disposition_kind": "human_decision",
                "stop_reason": stop_reason,
                "verification_stamp": stamp,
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
        anomalies: List[str] = []
        if task.status == "stopped" and not stop_has_disposition(task):
            anomalies.append(
                "stop_without_disposition: latest stop has a notification trace "
                "but no recorded disposition (self-heal or human decision)"
            )
        evidence = {
            "status": task.status,
            "attempt": task.attempt,
            "max_attempts": task.max_attempts,
            "fail_count": task.fail_count,
            "stop_reason": task.stop_reason,
            "red_flags": [dict(f) for f in flags],
            "strong_matter": dict(task.strong_matter) if task.strong_matter else None,
            "strong_approved": task.strong_approved,
            "gate_observations": [dict(o) for o in task.gate_observations],
            "stop_dispositions": [dict(s) for s in task.stop_dispositions],
            "verification_stamp": backfill_stamp(task),
        }

        if task.status == "stopped" and (task.stop_reason or "").startswith(
            "Same-cause stop:"
        ):
            diagnosis = "Same failure cause repeated to the stop threshold; auto-reopen disabled."
            suggestion = "reopen_with_change"
            action_text = (
                f"Reopen only with a change: 'approve {task.task_id} --action resume "
                "--change-note \"what will differ\"', or close with '--action stop'."
            )
        elif task.status == "stopped" and task.strong_matter and not task.strong_approved:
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
                "anomalies": anomalies,
                "evidence": evidence,
            }
        )
    return report


def cmd_gate_report(ledger_path: Path) -> Dict[str, Any]:
    """Observation-mode scoreboard: would-blocks vs eventual outcomes.

    A would-block task that later passes review is a candidate false alarm;
    a task no gate would have blocked that fails review is a candidate miss.
    Counts only — the promote-to-enforce decision stays human.
    """
    tasks = replay_ledger(ledger_path)
    per_gate: Dict[str, Dict[str, Any]] = {}
    for task in tasks.values():
        for obs in task.gate_observations:
            gate = str(obs.get("gate", "unknown"))
            bucket = per_gate.setdefault(
                gate,
                {
                    "would_block_tasks": [],
                    "would_block_then_passed": [],
                    "would_block_then_failed_or_stopped": [],
                },
            )
            if task.task_id not in bucket["would_block_tasks"]:
                bucket["would_block_tasks"].append(task.task_id)
                if task.status == "done":
                    bucket["would_block_then_passed"].append(task.task_id)
                elif task.status == "stopped" or task.fail_count > 0:
                    bucket["would_block_then_failed_or_stopped"].append(task.task_id)
    observed_ids = {
        tid for bucket in per_gate.values() for tid in bucket["would_block_tasks"]
    }
    unobserved_failed = [
        t.task_id
        for t in tasks.values()
        if t.task_id not in observed_ids and (t.fail_count > 0 or t.status == "stopped")
    ]
    return {
        "gates": {
            gate: {
                "would_block_count": len(bucket["would_block_tasks"]),
                "would_block_tasks": bucket["would_block_tasks"],
                "candidate_false_alarms": bucket["would_block_then_passed"],
                "would_block_then_failed_or_stopped": bucket[
                    "would_block_then_failed_or_stopped"
                ],
            }
            for gate, bucket in sorted(per_gate.items())
        },
        "candidate_misses_unobserved_failed": unobserved_failed,
    }


def cmd_install(
    config: AppConfig,
    ledger_path: Path,
    task_id: str,
    test_command: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Installer queue step: place a reviewed install task's files.

    Refuses tasks that have not passed review. Backs up every target file,
    copies the staged files into place, runs the formal-position test
    command, and rolls back to the backups when the test fails. Every
    outcome (installed / rolled_back / refused) is recorded in the ledger.
    Unattended worker lines must register both their output directory and
    this staging directory in their workspace, or their confirmation layer
    will abort the run before files land.
    """
    tasks = replay_ledger(ledger_path)
    task = _require_task(tasks, task_id)
    if task.task_kind != "install":
        raise DispatchError(
            f"Task {task_id} is kind '{task.task_kind}', not 'install'; nothing to install."
        )
    if task.status != "done":
        append_ledger_event(
            ledger_path,
            "install_refused",
            task_id,
            {
                "result": "refused",
                "reason": f"task status is '{task.status}'; installer only places reviewed, passed work",
            },
        )
        raise DispatchError(
            f"Install refused for {task_id}: status '{task.status}' has not passed review."
        )

    source_root = _resolve_config_relative(config, task.install_from or "")
    target_root = _resolve_config_relative(config, task.install_to or "")
    if not source_root.is_dir():
        raise DispatchError(f"Install source directory does not exist: {source_root}")
    staged = sorted(p for p in source_root.rglob("*") if p.is_file())
    if not staged:
        raise DispatchError(f"Install source directory is empty: {source_root}")

    if config.sandbox_allowed_write_roots:
        inside = any(
            target_root == root or root in target_root.parents
            for root in config.sandbox_allowed_write_roots
        )
        if not inside:
            roots_text = ", ".join(str(r) for r in config.sandbox_allowed_write_roots)
            raise DispatchError(
                f"Install target {target_root} is outside sandbox allowed write "
                f"roots [{roots_text}]."
            )

    stamp_suffix = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    backups: List[Dict[str, str]] = []
    placed: List[str] = []
    target_root.mkdir(parents=True, exist_ok=True)
    for src in staged:
        rel = src.relative_to(source_root)
        dest = target_root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        backup_path: Optional[Path] = None
        if dest.exists():
            backup_path = dest.with_name(dest.name + f".bak-{stamp_suffix}-{task_id}")
            backup_path.write_bytes(dest.read_bytes())
        dest.write_bytes(src.read_bytes())
        placed.append(str(dest))
        backups.append(
            {
                "target": str(dest),
                "backup": str(backup_path) if backup_path else "",
            }
        )

    command = list(test_command) if test_command else list(config.install_test_command)
    test_exit: Optional[int] = None
    test_output = ""
    if command:
        rendered = [
            part.format(task_id=task_id, target_root=str(target_root))
            for part in command
        ]
        proc = subprocess.run(
            rendered,
            cwd=str(target_root),
            env=build_safe_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        test_exit = proc.returncode
        test_output = (proc.stdout + proc.stderr).strip()[-2000:]

    if test_exit not in (None, 0):
        for entry in backups:
            target = Path(entry["target"])
            if entry["backup"]:
                target.write_bytes(Path(entry["backup"]).read_bytes())
            elif target.exists():
                target.unlink()
        append_ledger_event(
            ledger_path,
            "install_result",
            task_id,
            {
                "result": "rolled_back",
                "placed": placed,
                "backups": backups,
                "test_exit_code": test_exit,
                "test_output": test_output,
            },
        )
        raise DispatchError(
            f"Install rolled back for {task_id}: formal-position test exited "
            f"{test_exit}. Targets restored from backup."
        )

    append_ledger_event(
        ledger_path,
        "install_result",
        task_id,
        {
            "result": "installed",
            "placed": placed,
            "backups": backups,
            "test_exit_code": test_exit,
            "test_output": test_output,
        },
    )
    updated = replay_ledger(ledger_path)[task_id]
    return updated.to_dict(include_history=False)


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
    if task.get("task_kind") and task["task_kind"] != "code":
        lines.append(f"  Kind:     {task['task_kind']}")
    if task.get("evidence_pack_path"):
        lines.append(f"  Evidence: {task['evidence_pack_path']}")
    stamp = task.get("verification_stamp")
    if stamp:
        lines.append(
            f"  Stamp:    verified_by={stamp.get('verified_by')} "
            f"tier={stamp.get('tier')} "
            f"verified={len(stamp.get('verified', []))} "
            f"not_verified={len(stamp.get('not_verified', []))}"
        )
    install_result = task.get("install_result")
    if install_result:
        lines.append(f"  Install:  {install_result.get('result')}")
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
    p_new.add_argument(
        "--kind",
        dest="task_kind",
        default="code",
        choices=TASK_KINDS,
        help="Task kind: text (pure writing/research), code, or install.",
    )
    p_new.add_argument(
        "--needs",
        action="append",
        default=[],
        help="Required pool capability (text/code/local/install; repeatable).",
    )
    p_new.add_argument(
        "--install-from",
        default=None,
        help="Install tasks: staging directory holding files to place.",
    )
    p_new.add_argument(
        "--install-to",
        default=None,
        help="Install tasks: target root the files are placed into.",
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
    p_approve.add_argument(
        "--change-note",
        default="",
        help="What will change on reopen (required after a same-cause stop).",
    )

    p_install = sub.add_parser(
        "install",
        parents=[common],
        help="Place a reviewed install task's files (backup, test, rollback on failure).",
    )
    p_install.add_argument("task_id", help="Install task ID in done status.")
    p_install.add_argument(
        "--test-command",
        default=None,
        help="Formal-position test command (overrides config install.test_command).",
    )

    sub.add_parser(
        "gate-report",
        parents=[common],
        help="Observation-mode scoreboard: would-blocks vs eventual outcomes.",
    )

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
        "install",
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
                task_kind=args.task_kind,
                needs=args.needs,
                install_from=args.install_from,
                install_to=args.install_to,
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
                change_note=args.change_note,
            )
            if as_json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(_format_task_summary(payload))

        elif args.command == "install":
            assert config is not None
            import shlex

            test_command = (
                shlex.split(args.test_command) if args.test_command else None
            )
            payload = cmd_install(
                config=config,
                ledger_path=ledger_path,
                task_id=args.task_id,
                test_command=test_command,
            )
            if as_json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(_format_task_summary(payload))

        elif args.command == "gate-report":
            payload = cmd_gate_report(ledger_path=ledger_path)
            if as_json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                if not payload["gates"]:
                    print("Gate report: no observations recorded.")
                for gate, bucket in payload["gates"].items():
                    print(
                        f"{gate}: would_block={bucket['would_block_count']} "
                        f"false_alarm_candidates={len(bucket['candidate_false_alarms'])} "
                        f"failed_or_stopped={len(bucket['would_block_then_failed_or_stopped'])}"
                    )
                print(
                    "Candidate misses (failed/stopped, never observed): "
                    + (", ".join(payload["candidate_misses_unobserved_failed"]) or "none")
                )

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
