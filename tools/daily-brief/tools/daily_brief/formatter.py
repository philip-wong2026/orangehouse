"""Render BriefingData into Markdown, compact plain text, or JSON."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime
import json
from typing import Any

from .analyzer import BlockerItem, BriefingData, WeeklyLedger
from .collector import WorkItem

WEEKDAYS_EN = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
WEEKDAYS_ZH = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def _fmt_date_label(dt: datetime, lang: str) -> str:
    wd = WEEKDAYS_ZH[dt.weekday()] if lang == "zh" else WEEKDAYS_EN[dt.weekday()]
    return f"{dt.strftime('%Y-%m-%d')} ({wd}) {dt.strftime('%H:%M')}"


def _fmt_money(amount: float, currency: str) -> str:
    if currency in ("CNY", "RMB", "¥"):
        return f"¥{amount:,.2f}"
    if currency in ("USD", "$"):
        return f"${amount:,.2f}"
    return f"{amount:,.2f} {currency}"


def _fmt_money_delta(current: float, previous: float, currency: str, lang: str) -> str:
    diff = round(current - previous, 2)
    if diff == 0:
        return "持平上周" if lang == "zh" else "flat vs last week"
    sign = "+" if diff > 0 else "-"
    money = _fmt_money(abs(diff), currency)
    if lang == "zh":
        return f"较上周 {sign}{money}"
    return f"{sign}{money} vs last week"


def _plural(count: int, singular: str, plural: str) -> str:
    return f"{count} {singular if count == 1 else plural}"


def _fmt_delta(current: float, previous: float, unit: str = "", lang: str = "en") -> str:
    diff = round(current - previous, 2)
    if diff == 0:
        return "持平上周" if lang == "zh" else "flat vs last week"
    sign = "+" if diff > 0 else ""
    num = f"{diff:g}"
    if lang == "zh":
        return f"较上周 {sign}{num}{unit}"
    return f"{sign}{num}{unit} vs last week"


def _fmt_output_line(item: WorkItem, lang: str) -> str:
    parts = [f"[{item.project}] {item.title}"]
    if item.owner:
        parts.append(f"@{item.owner}")
    if item.summary:
        sep = "：" if lang == "zh" else ": "
        parts.append(f"{sep}{item.summary}")
    return " ".join(parts).replace(" ：", "：").replace(" : ", ": ")


def _fmt_blocker_line(blocker: BlockerItem, lang: str) -> str:
    item = blocker.item
    if lang == "zh":
        age = f"已卡 {blocker.days_blocked} 天" if blocker.days_blocked > 0 else "今日新增"
        stale_mark = " [超时]" if blocker.is_stale else ""
        detail = f"：{item.blocker_reason}" if item.blocker_reason else ""
        owner = f" @{item.owner}" if item.owner else ""
        return f"[{item.project}] {item.title}{owner}（{age}{stale_mark}）{detail}"
    age = f"{blocker.days_blocked}d stalled" if blocker.days_blocked > 0 else "new today"
    stale_mark = " [STALE]" if blocker.is_stale else ""
    detail = f": {item.blocker_reason}" if item.blocker_reason else ""
    owner = f" @{item.owner}" if item.owner else ""
    return f"[{item.project}] {item.title}{owner} ({age}{stale_mark}){detail}"


def _fmt_decision_line(item: WorkItem, lang: str) -> str:
    prompt = item.decision_prompt or item.summary
    options = " / ".join(item.decision_options)
    if lang == "zh":
        parts = [f"[{item.project}] {item.title}"]
        if item.decision_deadline:
            parts.append(f"（截止 {item.decision_deadline.isoformat()}）")
        if prompt:
            parts.append(f"：{prompt}")
        if options:
            parts.append(f"｜选项：{options}")
        return "".join(parts)
    parts = [f"[{item.project}] {item.title}"]
    if item.decision_deadline:
        parts.append(f" (due {item.decision_deadline.isoformat()})")
    if prompt:
        parts.append(f": {prompt}")
    if options:
        parts.append(f" | options: {options}")
    return "".join(parts)


def _render_weekly_lines(ledger: WeeklyLedger, lang: str, markdown: bool) -> list[str]:
    lines: list[str] = []
    span = f"{ledger.start_date.isoformat()} ~ {ledger.end_date.isoformat()}"
    if lang == "zh":
        lines.append(f"## 周账（{span}）" if markdown else f"[周账 {span}]")
        delta_done = _fmt_delta(ledger.completed_count, ledger.prev_week_completed_count, " 项", "zh")
        lines.append(f"- 本周产出：{ledger.completed_count} 项（{delta_done}）")
        if ledger.completed_by_project:
            breakdown = "，".join(f"{proj} {cnt}" for proj, cnt in ledger.completed_by_project)
            lines.append(f"  - 按项目：{breakdown}")
        lines.append(
            f"- 卡点与拍板：当前卡点 {ledger.open_blockers_count} 项"
            f"（超时 {ledger.stale_blockers_count} 项），"
            f"本周已拍板 {ledger.decisions_resolved_count} 项，待拍板 {ledger.decisions_pending_count} 项"
        )
        if ledger.total_hours > 0 or ledger.prev_week_hours > 0:
            delta_h = _fmt_delta(ledger.total_hours, ledger.prev_week_hours, "h", "zh")
            lines.append(f"- 投入工时：{ledger.total_hours:g} 小时（{delta_h}）")
            if ledger.hours_by_project:
                h_str = "，".join(f"{proj} {hrs:g}h" for proj, hrs in ledger.hours_by_project)
                lines.append(f"  - 工时分布：{h_str}")
        if ledger.total_expense > 0 or ledger.total_income > 0 or ledger.budget is not None:
            exp_s = _fmt_money(ledger.total_expense, ledger.currency)
            delta_e = _fmt_money_delta(ledger.total_expense, ledger.prev_week_expense, ledger.currency, "zh")
            budget_part = ""
            if ledger.budget is not None and ledger.budget_remaining is not None:
                rem_s = _fmt_money(abs(ledger.budget_remaining), ledger.currency)
                status = f"剩余 {rem_s}" if ledger.budget_remaining >= 0 else f"超支 {rem_s}"
                budget_part = f"；预算 {_fmt_money(ledger.budget, ledger.currency)}（{status}）"
            income_part = (
                f"；收入 {_fmt_money(ledger.total_income, ledger.currency)}"
                if ledger.total_income > 0
                else ""
            )
            lines.append(f"- 本周支出：{exp_s}（{delta_e}）{income_part}{budget_part}")
            if ledger.expense_by_category:
                c_str = "，".join(
                    f"{cat} {_fmt_money(amt, ledger.currency)}"
                    for cat, amt in ledger.expense_by_category
                )
                lines.append(f"  - 支出分类：{c_str}")
    else:
        lines.append(f"## Weekly Ledger ({span})" if markdown else f"[Weekly Ledger {span}]")
        delta_done = _fmt_delta(ledger.completed_count, ledger.prev_week_completed_count, "", "en")
        lines.append(f"- Completed: {ledger.completed_count} ({delta_done})")
        if ledger.completed_by_project:
            breakdown = ", ".join(f"{proj} {cnt}" for proj, cnt in ledger.completed_by_project)
            lines.append(f"  - By project: {breakdown}")
        lines.append(
            f"- Flow health: {_plural(ledger.open_blockers_count, 'open blocker', 'open blockers')} "
            f"({ledger.stale_blockers_count} stale), "
            f"{_plural(ledger.decisions_resolved_count, 'decision', 'decisions')} resolved, "
            f"{ledger.decisions_pending_count} pending"
        )
        if ledger.total_hours > 0 or ledger.prev_week_hours > 0:
            delta_h = _fmt_delta(ledger.total_hours, ledger.prev_week_hours, "h", "en")
            lines.append(f"- Time logged: {ledger.total_hours:g}h ({delta_h})")
            if ledger.hours_by_project:
                h_str = ", ".join(f"{proj} {hrs:g}h" for proj, hrs in ledger.hours_by_project)
                lines.append(f"  - By project: {h_str}")
        if ledger.total_expense > 0 or ledger.total_income > 0 or ledger.budget is not None:
            exp_s = _fmt_money(ledger.total_expense, ledger.currency)
            delta_e = _fmt_money_delta(ledger.total_expense, ledger.prev_week_expense, ledger.currency, "en")
            budget_part = ""
            if ledger.budget is not None and ledger.budget_remaining is not None:
                rem_s = _fmt_money(abs(ledger.budget_remaining), ledger.currency)
                status = f"{rem_s} remaining" if ledger.budget_remaining >= 0 else f"{rem_s} over budget"
                budget_part = f"; budget {_fmt_money(ledger.budget, ledger.currency)} ({status})"
            income_part = (
                f"; income {_fmt_money(ledger.total_income, ledger.currency)}"
                if ledger.total_income > 0
                else ""
            )
            lines.append(f"- Spend: {exp_s} ({delta_e}){income_part}{budget_part}")
            if ledger.expense_by_category:
                c_str = ", ".join(
                    f"{cat} {_fmt_money(amt, ledger.currency)}"
                    for cat, amt in ledger.expense_by_category
                )
                lines.append(f"  - By category: {c_str}")
    return lines


def _json_default(obj: Any) -> Any:
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def render_briefing(data: BriefingData, fmt: str = "markdown") -> str:
    """Render BriefingData as 'markdown', 'text', or 'json'."""
    fmt_norm = fmt.strip().lower()
    if fmt_norm == "json":
        return json.dumps(asdict(data), ensure_ascii=False, indent=2, default=_json_default) + "\n"
    if fmt_norm not in ("markdown", "text"):
        raise ValueError(f"Unsupported format '{fmt}'; expected 'markdown', 'text', or 'json'.")

    markdown = fmt_norm == "markdown"
    lang = data.lang
    date_label = _fmt_date_label(data.generated_at, lang)
    lines: list[str] = []

    if markdown:
        lines.append(f"# {data.title} | {date_label}")
    else:
        lines.append(f"{data.title} | {date_label}")

    if lang == "zh":
        summary_line = (
            f"概览：过去产出 {data.outputs_total} 项｜"
            f"卡点 {data.blockers_total} 项｜"
            f"待拍板 {data.decisions_total} 项"
        )
    else:
        summary_line = (
            f"Summary: {data.outputs_total} shipped | "
            f"{data.blockers_total} blockers | "
            f"{data.decisions_total} decisions needed"
        )
    lines.append(summary_line)
    lines.append("")

    # Section 1: Outputs
    if lang == "zh":
        lines.append("## 1. 过去一天产出" if markdown else "[1. 过去一天产出]")
    else:
        lines.append("## 1. Past-Day Output" if markdown else "[1. Past-Day Output]")

    if data.outputs:
        for item in data.outputs:
            lines.append(f"- {_fmt_output_line(item, lang)}")
        if data.outputs_total > len(data.outputs):
            extra = data.outputs_total - len(data.outputs)
            lines.append(f"- （其余 {extra} 项已折叠）" if lang == "zh" else f"- ({extra} more omitted)")
    else:
        lines.append("- 无记录产出。" if lang == "zh" else "- No completed items recorded in this window.")
    lines.append("")

    # Section 2: Blockers
    if lang == "zh":
        lines.append("## 2. 当前卡点" if markdown else "[2. 当前卡点]")
    else:
        lines.append("## 2. Active Blockers" if markdown else "[2. Active Blockers]")

    if data.blockers:
        for blocker in data.blockers:
            lines.append(f"- {_fmt_blocker_line(blocker, lang)}")
        if data.blockers_total > len(data.blockers):
            extra = data.blockers_total - len(data.blockers)
            lines.append(f"- （其余 {extra} 项已折叠）" if lang == "zh" else f"- ({extra} more omitted)")
    else:
        lines.append("- 无卡点。" if lang == "zh" else "- No active blockers.")
    lines.append("")

    # Section 3: Decisions
    if lang == "zh":
        lines.append("## 3. 要拍板的事" if markdown else "[3. 要拍板的事]")
    else:
        lines.append("## 3. Decisions Needed" if markdown else "[3. Decisions Needed]")

    if data.decisions:
        for item in data.decisions:
            lines.append(f"- {_fmt_decision_line(item, lang)}")
        if data.decisions_total > len(data.decisions):
            extra = data.decisions_total - len(data.decisions)
            lines.append(f"- （其余 {extra} 项已折叠）" if lang == "zh" else f"- ({extra} more omitted)")
    else:
        lines.append("- 暂无待拍板事项。" if lang == "zh" else "- No pending decisions.")

    # Section 4: Sunday Weekly Ledger
    if data.weekly_ledger is not None:
        lines.append("")
        lines.extend(_render_weekly_lines(data.weekly_ledger, lang, markdown))

    return "\n".join(lines).rstrip() + "\n"
