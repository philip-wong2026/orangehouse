"""Configuration loading and defaults for daily_brief."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class BriefConfig:
    """Runtime settings for collecting, analyzing, and formatting a daily brief."""

    workspace: Path
    title: str = "Daily Brief"
    lang: str = "en"
    timezone_offset: str = "+08:00"
    send_time: str = "08:30"
    window_hours: int = 24
    weekly_day: int = 6  # 0=Monday .. 6=Sunday
    weekly_window_days: int = 7
    tasks_file: str = "tasks.json"
    logs_dir: str = "logs"
    ledger_file: str = "ledger.json"
    archive_dir: str = "briefs"
    state_file: str = ".daily_brief_state.json"
    currency: str = "USD"
    weekly_budget: float | None = None
    max_items_per_section: int = 10
    stale_blocker_days: int = 2
    tags_filter: tuple[str, ...] = field(default_factory=tuple)

    def resolve_path(self, relative_or_abs: str) -> Path:
        path = Path(relative_or_abs).expanduser()
        if path.is_absolute():
            return path
        return self.workspace / path


def load_config(workspace: str | Path, config_path: str | Path | None = None) -> BriefConfig:
    """Load BriefConfig from JSON if present, falling back to sensible defaults."""
    ws = Path(workspace).expanduser().resolve()
    cfg_file: Path | None = None
    if config_path is not None:
        candidate = Path(config_path).expanduser()
        cfg_file = candidate if candidate.is_absolute() else (ws / candidate)
        if not cfg_file.is_file():
            raise FileNotFoundError(f"Config file not found: {cfg_file}")
    else:
        default_candidate = ws / "brief.config.json"
        if default_candidate.is_file():
            cfg_file = default_candidate

    raw: dict[str, Any] = {}
    if cfg_file is not None:
        raw = json.loads(cfg_file.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Config file must contain a JSON object: {cfg_file}")

    lang = str(raw.get("lang", "en")).lower()
    if lang not in ("en", "zh"):
        raise ValueError(f"Unsupported lang '{lang}'; expected 'en' or 'zh'.")

    default_title = "每日早报" if lang == "zh" else "Daily Brief"
    weekly_day = int(raw.get("weekly_day", 6))
    if not 0 <= weekly_day <= 6:
        raise ValueError("weekly_day must be between 0 (Monday) and 6 (Sunday).")

    window_hours = int(raw.get("window_hours", 24))
    if window_hours <= 0:
        raise ValueError("window_hours must be positive.")

    weekly_window_days = int(raw.get("weekly_window_days", 7))
    if weekly_window_days <= 0:
        raise ValueError("weekly_window_days must be positive.")

    max_items = int(raw.get("max_items_per_section", 10))
    if max_items <= 0:
        raise ValueError("max_items_per_section must be positive.")

    weekly_budget_raw = raw.get("weekly_budget")
    weekly_budget = float(weekly_budget_raw) if weekly_budget_raw is not None else None

    tags_raw = raw.get("tags_filter", [])
    if not isinstance(tags_raw, list):
        raise ValueError("tags_filter must be a list of strings.")

    return BriefConfig(
        workspace=ws,
        title=str(raw.get("title", default_title)),
        lang=lang,
        timezone_offset=str(raw.get("timezone_offset", "+08:00")),
        send_time=str(raw.get("send_time", "08:30")),
        window_hours=window_hours,
        weekly_day=weekly_day,
        weekly_window_days=weekly_window_days,
        tasks_file=str(raw.get("tasks_file", "tasks.json")),
        logs_dir=str(raw.get("logs_dir", "logs")),
        ledger_file=str(raw.get("ledger_file", "ledger.json")),
        archive_dir=str(raw.get("archive_dir", "briefs")),
        state_file=str(raw.get("state_file", ".daily_brief_state.json")),
        currency=str(raw.get("currency", "USD")),
        weekly_budget=weekly_budget,
        max_items_per_section=max_items,
        stale_blocker_days=int(raw.get("stale_blocker_days", 2)),
        tags_filter=tuple(str(t) for t in tags_raw),
    )
