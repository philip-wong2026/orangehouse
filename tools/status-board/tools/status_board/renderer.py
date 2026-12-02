"""Render BoardState into a compact, platform-neutral single status card."""

from __future__ import annotations

import hashlib
import json

from .models import BoardState, DecisionItem, QuotaItem, RenderedCard, RenderedSection, TaskItem

_STRINGS = {
    "zh": {
        "default_title": "实时状态看板",
        "section_tasks": "派活",
        "section_quotas": "额度",
        "section_decisions": "等你定的事",
        "empty_tasks": "暂无进行中任务",
        "empty_quotas": "未配置额度项",
        "empty_decisions": "暂无待定事项",
        "more_items": "… 另有 {count} 项未展开",
        "options_prefix": "选项：",
        "requester_prefix": "发起：",
        "due_prefix": "截止：",
        "reset_prefix": "重置：",
        "status_queued": "排队",
        "status_running": "进行中",
        "status_blocked": "卡住",
        "status_done": "完成",
        "status_failed": "失败",
        "status_cancelled": "已取消",
        "decision_pending": "待定",
        "decision_resolved": "已定",
        "decision_dismissed": "已忽略",
        "urgency_urgent": "急",
        "priority_high": "优先",
        "quota_ok": "正常",
        "quota_warn": "偏紧",
        "quota_critical": "告急",
        "quota_exhausted": "用尽",
        "collapsed_title": "看板已清空",
        "collapsed_body": "当前没有进行中的派活或待定事项，卡片已收起。",
        "footer": "更新：{updated_at} | 已归档：{archived}",
        "truncated_notice": "…（内容过长已截断）",
    },
    "en": {
        "default_title": "Live Status Board",
        "section_tasks": "Dispatched Tasks",
        "section_quotas": "Quotas",
        "section_decisions": "Pending Decisions",
        "empty_tasks": "No active tasks",
        "empty_quotas": "No quotas configured",
        "empty_decisions": "No pending decisions",
        "more_items": "... and {count} more",
        "options_prefix": "Options: ",
        "requester_prefix": "By: ",
        "due_prefix": "Due: ",
        "reset_prefix": "Reset: ",
        "status_queued": "queued",
        "status_running": "running",
        "status_blocked": "blocked",
        "status_done": "done",
        "status_failed": "failed",
        "status_cancelled": "cancelled",
        "decision_pending": "pending",
        "decision_resolved": "resolved",
        "decision_dismissed": "dismissed",
        "urgency_urgent": "URGENT",
        "priority_high": "HIGH",
        "quota_ok": "ok",
        "quota_warn": "warn",
        "quota_critical": "critical",
        "quota_exhausted": "exhausted",
        "collapsed_title": "All Clear",
        "collapsed_body": "No active tasks or pending decisions. Card collapsed.",
        "footer": "Updated: {updated_at} | Archived: {archived}",
        "truncated_notice": "... (truncated to fit channel limit)",
    },
}

_TASK_SORT_RANK = {
    "blocked": 0,
    "running": 1,
    "queued": 2,
    "failed": 3,
    "done": 4,
    "cancelled": 5,
}

_QUOTA_SORT_RANK = {
    "exhausted": 0,
    "critical": 1,
    "warn": 2,
    "ok": 3,
}


def _fmt_number(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _progress_bar(ratio: float, width: int = 10) -> str:
    clamped = max(0.0, min(ratio, 1.0))
    filled = round(clamped * width)
    return "[" + ("#" * filled) + ("-" * (width - filled)) + "]"


def _format_task_line(task: TaskItem, strings: dict[str, str]) -> str:
    status_label = strings[f"status_{task.status}"]
    tags = [status_label]
    if task.priority == "high" and not task.is_terminal:
        tags.append(strings["priority_high"])
    parts = [f"- [{ '/'.join(tags) }] {task.title}"]
    meta: list[str] = []
    if task.owner:
        meta.append(task.owner)
    if task.progress:
        meta.append(task.progress)
    if task.note:
        meta.append(task.note)
    if meta:
        parts.append(f" ({' | '.join(meta)})")
    return "".join(parts)


def _format_quota_line(quota: QuotaItem, strings: dict[str, str]) -> str:
    bar = _progress_bar(quota.ratio)
    pct = f"{min(quota.ratio * 100.0, 999.0):.0f}%"
    unit_suffix = f" {quota.unit}" if quota.unit else ""
    usage = f"{_fmt_number(quota.used)}/{_fmt_number(quota.limit)}{unit_suffix}"
    level_label = strings[f"quota_{quota.level}"]
    line = f"- {quota.label}: {bar} {pct} ({usage}, {level_label})"
    if quota.reset_at:
        line += f" | {strings['reset_prefix']}{quota.reset_at}"
    return line


def _format_decision_line(decision: DecisionItem, strings: dict[str, str]) -> str:
    tags: list[str] = []
    if decision.urgency == "urgent" and not decision.is_terminal:
        tags.append(strings["urgency_urgent"])
    tags.append(strings[f"decision_{decision.status}"])
    line = f"- [{'/'.join(tags)}] {decision.title}"
    details: list[str] = []
    if decision.summary:
        details.append(decision.summary)
    if decision.options and not decision.is_terminal:
        details.append(strings["options_prefix"] + " / ".join(decision.options))
    if decision.resolution and decision.is_terminal:
        details.append(decision.resolution)
    if decision.requester:
        details.append(f"{strings['requester_prefix']}{decision.requester}")
    if decision.due_at and not decision.is_terminal:
        details.append(f"{strings['due_prefix']}{decision.due_at}")
    if details:
        line += f" -- {' | '.join(details)}"
    return line


def _render_tasks_section(state: BoardState, strings: dict[str, str]) -> RenderedSection:
    ordered = sorted(
        state.tasks.values(),
        key=lambda t: (
            _TASK_SORT_RANK.get(t.status, 9),
            0 if t.priority == "high" else 1,
            t.updated_at,
            t.id,
        ),
    )
    limit = max(state.config.max_tasks_shown, 1)
    shown = ordered[:limit]
    overflow = len(ordered) - len(shown)
    if not shown:
        lines = [f"- {strings['empty_tasks']}"]
    else:
        lines = [_format_task_line(task, strings) for task in shown]
        if overflow > 0:
            lines.append(f"- {strings['more_items'].format(count=overflow)}")
    return RenderedSection(
        key="tasks",
        heading=f"{strings['section_tasks']} ({len(ordered)})",
        lines=tuple(lines),
        count=len(ordered),
    )


def _render_quotas_section(state: BoardState, strings: dict[str, str]) -> RenderedSection:
    ordered = sorted(
        state.quotas.values(),
        key=lambda q: (_QUOTA_SORT_RANK.get(q.level, 9), -q.ratio, q.id),
    )
    if not ordered:
        lines = [f"- {strings['empty_quotas']}"]
    else:
        lines = [_format_quota_line(quota, strings) for quota in ordered]
    return RenderedSection(
        key="quotas",
        heading=f"{strings['section_quotas']} ({len(ordered)})",
        lines=tuple(lines),
        count=len(ordered),
    )


def _render_decisions_section(state: BoardState, strings: dict[str, str]) -> RenderedSection:
    ordered = sorted(
        state.decisions.values(),
        key=lambda d: (
            0 if d.status == "pending" else 1,
            0 if d.urgency == "urgent" else 1,
            d.created_at,
            d.id,
        ),
    )
    limit = max(state.config.max_decisions_shown, 1)
    shown = ordered[:limit]
    overflow = len(ordered) - len(shown)
    if not shown:
        lines = [f"- {strings['empty_decisions']}"]
    else:
        lines = [_format_decision_line(item, strings) for item in shown]
        if overflow > 0:
            lines.append(f"- {strings['more_items'].format(count=overflow)}")
    return RenderedSection(
        key="decisions",
        heading=f"{strings['section_decisions']} ({len(ordered)})",
        lines=tuple(lines),
        count=len(ordered),
    )


def _compute_content_hash(
    *,
    board_id: str,
    title: str,
    language: str,
    collapsed: bool,
    sections: tuple[RenderedSection, ...],
) -> str:
    canonical = {
        "board_id": board_id,
        "title": title,
        "language": language,
        "collapsed": collapsed,
        "sections": [
            {"key": sec.key, "heading": sec.heading, "lines": list(sec.lines)}
            for sec in sections
        ],
    }
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def _clamp_text(text: str, max_chars: int, notice: str) -> str:
    if len(text) <= max_chars:
        return text
    keep = max(max_chars - len(notice) - 1, 0)
    return text[:keep].rstrip() + "\n" + notice


def _assemble_card(
    state: BoardState,
    title: str,
    sections: tuple[RenderedSection, ...],
    collapsed: bool,
    lang: str,
) -> RenderedCard:
    strings = _STRINGS[lang]
    footer = strings["footer"].format(
        updated_at=state.updated_at or "-",
        archived=state.archived_count,
    )

    md_parts = [f"**{title}**"]
    plain_parts = [title]
    for sec in sections:
        md_parts.append(f"\n### {sec.heading}\n" + "\n".join(sec.lines))
        plain_parts.append(f"\n[{sec.heading}]\n" + "\n".join(sec.lines))
    md_parts.append(f"\n_{footer}_")
    plain_parts.append(f"\n{footer}")

    markdown = _clamp_text("\n".join(md_parts), state.config.max_chars, strings["truncated_notice"])
    plain_text = _clamp_text("\n".join(plain_parts), state.config.max_chars, strings["truncated_notice"])
    content_hash = _compute_content_hash(
        board_id=state.config.board_id,
        title=title,
        language=lang,
        collapsed=collapsed,
        sections=sections,
    )

    return RenderedCard(
        board_id=state.config.board_id,
        title=title,
        language=lang,
        sections=sections,
        markdown=markdown,
        plain_text=plain_text,
        content_hash=content_hash,
        collapsed=collapsed,
        updated_at=state.updated_at,
        footer=footer,
    )


def render_card(state: BoardState, language: str | None = None) -> RenderedCard:
    """Render the active multi-section status board card."""
    lang = language or state.config.language
    if lang not in _STRINGS:
        raise ValueError(f"Unsupported language: {lang!r}")
    strings = _STRINGS[lang]
    title = state.config.title or strings["default_title"]

    builders = {
        "tasks": _render_tasks_section,
        "quotas": _render_quotas_section,
        "decisions": _render_decisions_section,
    }
    sections = tuple(builders[key](state, strings) for key in state.config.section_order)
    return _assemble_card(state, title=title, sections=sections, collapsed=False, lang=lang)


def render_collapsed_card(state: BoardState, language: str | None = None) -> RenderedCard:
    """Render a minimal collapsed card used when all work finishes in collapse mode."""
    lang = language or state.config.language
    if lang not in _STRINGS:
        raise ValueError(f"Unsupported language: {lang!r}")
    strings = _STRINGS[lang]
    base_title = state.config.title or strings["default_title"]
    title = f"{base_title} ({strings['collapsed_title']})"
    section = RenderedSection(
        key="summary",
        heading=strings["collapsed_title"],
        lines=(f"- {strings['collapsed_body']}",),
        count=0,
    )
    return _assemble_card(state, title=title, sections=(section,), collapsed=True, lang=lang)
