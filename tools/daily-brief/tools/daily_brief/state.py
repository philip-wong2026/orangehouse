"""Idempotent state tracking and archive writing for scheduled runs."""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
from typing import Any


def load_state(state_path: Path) -> dict[str, Any]:
    """Load run state JSON, returning an empty state dict if absent."""
    if not state_path.is_file():
        return {"runs": {}}
    raw = json.loads(state_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return {"runs": {}}
    runs = raw.get("runs")
    if not isinstance(runs, dict):
        raw["runs"] = {}
    return raw


def already_generated(state_path: Path, run_date_str: str) -> bool:
    """Return True if a brief has already been recorded for `run_date_str`."""
    state = load_state(state_path)
    return run_date_str in state.get("runs", {})


def record_run(
    state_path: Path,
    run_date_str: str,
    generated_at: datetime,
    content: str,
    archive_path: Path | None,
) -> None:
    """Record a completed run in state JSON."""
    state = load_state(state_path)
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
    state.setdefault("runs", {})[run_date_str] = {
        "generated_at": generated_at.isoformat(),
        "sha256_prefix": digest,
        "archive": str(archive_path) if archive_path else None,
    }
    state["last_run_date"] = run_date_str
    state["last_run_at"] = generated_at.isoformat()
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_archive(archive_dir: Path, run_date_str: str, content: str, ext: str) -> Path:
    """Write rendered brief to archive_dir/YYYY-MM-DD.<ext>."""
    archive_dir.mkdir(parents=True, exist_ok=True)
    out_path = archive_dir / f"{run_date_str}.{ext}"
    out_path.write_text(content, encoding="utf-8")
    return out_path
