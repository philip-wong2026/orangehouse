"""Unit tests for Markdown, plain text, and JSON briefing formatters."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import unittest

from tools.daily_brief.analyzer import BlockerItem, BriefingData, WeeklyLedger
from tools.daily_brief.collector import WorkItem
from tools.daily_brief.formatter import render_briefing

TZ_CN = timezone(timedelta(hours=8))


class TestFormatter(unittest.TestCase):
    def _build_data(self, lang: str, with_weekly: bool = True, over_budget: bool = False) -> BriefingData:
        wl = None
        if with_weekly:
            wl = WeeklyLedger(
                start_date=date(2026, 3, 2),
                end_date=date(2026, 3, 8),
                completed_count=5,
                completed_by_project=(("Infra", 3), ("HomeOps", 2)),
                open_blockers_count=1,
                stale_blockers_count=1,
                decisions_resolved_count=2,
                decisions_pending_count=1,
                total_hours=12.5,
                total_expense=120.0 if over_budget else 80.0,
                total_income=0.0,
                net_amount=-120.0 if over_budget else -80.0,
                currency="CNY" if lang == "zh" else "USD",
                budget=100.0,
                budget_remaining=-20.0 if over_budget else 20.0,
                expense_by_category=(("API", 60.0), ("Cloud", 20.0)),
                hours_by_project=(("Infra", 8.5), ("HomeOps", 4.0)),
                prev_week_completed_count=4,
                prev_week_expense=70.0,
                prev_week_hours=10.0,
            )

        return BriefingData(
            title="每日早报" if lang == "zh" else "Daily Brief",
            lang=lang,
            generated_at=datetime(2026, 3, 8, 8, 30, tzinfo=TZ_CN),
            window_start=datetime(2026, 3, 7, 8, 30, tzinfo=TZ_CN),
            window_end=datetime(2026, 3, 8, 8, 30, tzinfo=TZ_CN),
            outputs=(
                WorkItem(
                    id="T-1",
                    title="发布备份脚本" if lang == "zh" else "Publish backup script",
                    status="done",
                    project="Infra",
                    owner="Alex",
                    summary="增加本地校验" if lang == "zh" else "Added local checksum",
                ),
            ),
            outputs_total=2,
            blockers=(
                BlockerItem(
                    item=WorkItem(
                        id="B-1",
                        title="传感器掉线" if lang == "zh" else "Sensor drops",
                        status="blocked",
                        project="HomeOps",
                        owner="Lin",
                        blocker_reason="数据线松动" if lang == "zh" else "Loose cable",
                    ),
                    days_blocked=3,
                    is_stale=True,
                ),
            ),
            blockers_total=1,
            decisions=(
                WorkItem(
                    id="D-1",
                    title="备份保留天数" if lang == "zh" else "Backup retention",
                    status="needs_decision",
                    project="Infra",
                    decision_prompt="选默认保留周期" if lang == "zh" else "Pick default retention",
                    decision_options=("14d", "30d"),
                    decision_deadline=date(2026, 3, 9),
                ),
            ),
            decisions_total=1,
            weekly_ledger=wl,
        )

    def test_render_chinese_markdown_with_weekly(self) -> None:
        out = render_briefing(self._build_data("zh", with_weekly=True, over_budget=True), "markdown")
        self.assertIn("# 每日早报 | 2026-03-08 (周日) 08:30", out)
        self.assertIn("## 1. 过去一天产出", out)
        self.assertIn("（其余 1 项已折叠）", out)
        self.assertIn("已卡 3 天 [超时]", out)
        self.assertIn("## 周账（2026-03-02 ~ 2026-03-08）", out)
        self.assertIn("超支 ¥20.00", out)

    def test_render_english_text_with_weekly(self) -> None:
        out = render_briefing(self._build_data("en", with_weekly=True, over_budget=False), "text")
        self.assertIn("Daily Brief | 2026-03-08 (Sun) 08:30", out)
        self.assertIn("[1. Past-Day Output]", out)
        self.assertIn("[STALE]", out)
        self.assertIn("[Weekly Ledger 2026-03-02 ~ 2026-03-08]", out)
        self.assertIn("$20.00 remaining", out)

    def test_render_json_valid(self) -> None:
        raw = render_briefing(self._build_data("en", with_weekly=True), "json")
        parsed = json.loads(raw)
        self.assertEqual(parsed["title"], "Daily Brief")
        self.assertEqual(parsed["outputs_total"], 2)
        self.assertEqual(parsed["weekly_ledger"]["completed_count"], 5)

    def test_render_empty_sections(self) -> None:
        empty = BriefingData(
            title="Daily Brief",
            lang="en",
            generated_at=datetime(2026, 3, 7, 8, 30, tzinfo=TZ_CN),
            window_start=datetime(2026, 3, 6, 8, 30, tzinfo=TZ_CN),
            window_end=datetime(2026, 3, 7, 8, 30, tzinfo=TZ_CN),
            outputs=(),
            outputs_total=0,
            blockers=(),
            blockers_total=0,
            decisions=(),
            decisions_total=0,
            weekly_ledger=None,
        )
        out = render_briefing(empty, "markdown")
        self.assertIn("No completed items recorded in this window.", out)
        self.assertIn("No active blockers.", out)
        self.assertIn("No pending decisions.", out)
        self.assertNotIn("Weekly Ledger", out)


if __name__ == "__main__":
    unittest.main()
