"""Unified outbound message gate (outbox).

All messages meant for the owner pass through this single gate so policies
such as urgency tiers, deduplication, daily caps, quiet hours, retry queues,
and JSONL audit logs are enforced by code instead of memory.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

try:
    from .adapters import (
        ChannelAdapter,
        ConsoleAdapter,
        DeliveryError,
        FileAdapter,
        OutboxMessage,
    )
except ImportError:
    from adapters import (  # type: ignore[no-redef]
        ChannelAdapter,
        ConsoleAdapter,
        DeliveryError,
        FileAdapter,
        OutboxMessage,
    )


VALID_LEVELS = ("now", "single", "digest", "log")


def _parse_hhmm(value: str) -> int:
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid HH:MM time: {value!r}")
    hour = int(parts[0])
    minute = int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Time out of range: {value!r}")
    return hour * 60 + minute


def _parse_iso_datetime(value: str) -> datetime:
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_dt(dt: Optional[datetime], clock: Callable[[], datetime]) -> datetime:
    current = dt if dt is not None else clock()
    if current.tzinfo is None:
        return current.replace(tzinfo=timezone.utc)
    return current


@dataclass
class QuietHours:
    """Quiet-hours window where non-urgent (non-now) outbound messages wait for digest."""

    enabled: bool = False
    start: str = "22:00"
    end: str = "08:00"

    def __post_init__(self) -> None:
        _parse_hhmm(self.start)
        _parse_hhmm(self.end)

    def contains(self, dt: datetime) -> bool:
        if not self.enabled:
            return False
        start_min = _parse_hhmm(self.start)
        end_min = _parse_hhmm(self.end)
        if start_min == end_min:
            return False
        current_min = dt.hour * 60 + dt.minute
        if start_min < end_min:
            return start_min <= current_min < end_min
        return current_min >= start_min or current_min < end_min

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "start": self.start,
            "end": self.end,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "QuietHours":
        return cls(
            enabled=bool(data.get("enabled", False)),
            start=str(data.get("start", "22:00")),
            end=str(data.get("end", "08:00")),
        )


@dataclass
class OutboxConfig:
    """Runtime policy configuration for Outbox."""

    state_dir: Path = field(default_factory=lambda: Path("outbox_state"))
    dedup_window_seconds: int = 3600
    daily_limit: int = 10
    max_retries: int = 3
    quiet_hours: QuietHours = field(default_factory=QuietHours)

    def __post_init__(self) -> None:
        self.state_dir = Path(self.state_dir)
        if self.dedup_window_seconds < 0:
            raise ValueError("dedup_window_seconds must be >= 0")
        if self.daily_limit < 0:
            raise ValueError("daily_limit must be >= 0")
        if self.max_retries < 0:
            raise ValueError("max_retries must be >= 0")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "state_dir": str(self.state_dir),
            "dedup_window_seconds": self.dedup_window_seconds,
            "daily_limit": self.daily_limit,
            "max_retries": self.max_retries,
            "quiet_hours": self.quiet_hours.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "OutboxConfig":
        qh_raw = data.get("quiet_hours") or {}
        return cls(
            state_dir=Path(data.get("state_dir", "outbox_state")),
            dedup_window_seconds=int(data.get("dedup_window_seconds", 3600)),
            daily_limit=int(data.get("daily_limit", 10)),
            max_retries=int(data.get("max_retries", 3)),
            quiet_hours=QuietHours.from_dict(qh_raw),
        )

    @classmethod
    def from_json_file(cls, path: Union[str, Path]) -> "OutboxConfig":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("Config file must contain a JSON object")
        return cls.from_dict(raw)


@dataclass
class Decision:
    """Structured result of one outbox evaluation or delivery attempt."""

    message_id: str
    requested_level: str
    action: str
    reason: str
    channel: str
    timestamp: str
    dry_run: bool = False
    key: Optional[str] = None
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "message_id": self.message_id,
            "requested_level": self.requested_level,
            "action": self.action,
            "reason": self.reason,
            "channel": self.channel,
            "timestamp": self.timestamp,
            "dry_run": self.dry_run,
            "key": self.key,
            "error": self.error,
        }


@dataclass
class FlushReport:
    """Summary of one retry-queue flush run."""

    attempted: int
    sent: int
    still_pending: int
    exhausted: int
    dry_run: bool
    results: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "attempted": self.attempted,
            "sent": self.sent,
            "still_pending": self.still_pending,
            "exhausted": self.exhausted,
            "dry_run": self.dry_run,
            "results": list(self.results),
        }


class Outbox:
    """Single outbound gate enforcing tier, dedup, daily cap, quiet hours, retry, and ledger."""

    def __init__(
        self,
        config: Optional[OutboxConfig] = None,
        adapter: Optional[ChannelAdapter] = None,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self.config = config if config is not None else OutboxConfig()
        self.adapter = adapter if adapter is not None else ConsoleAdapter()
        self._clock = clock

    @property
    def ledger_path(self) -> Path:
        return self.config.state_dir / "ledger.jsonl"

    @property
    def digest_path(self) -> Path:
        return self.config.state_dir / "digest.jsonl"

    @property
    def retry_queue_path(self) -> Path:
        return self.config.state_dir / "retry_queue.json"

    @property
    def state_path(self) -> Path:
        return self.config.state_dir / "state.json"

    def _ensure_state_dir(self) -> None:
        self.config.state_dir.mkdir(parents=True, exist_ok=True)

    def _load_state(self) -> Dict[str, Any]:
        if not self.state_path.exists():
            return {"dedup": {}, "daily_counts": {}}
        raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        return {
            "dedup": dict(raw.get("dedup") or {}),
            "daily_counts": dict(raw.get("daily_counts") or {}),
        }

    def _save_state(self, state: Dict[str, Any]) -> None:
        self._ensure_state_dir()
        self.state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _load_retry_queue(self) -> List[Dict[str, Any]]:
        if not self.retry_queue_path.exists():
            return []
        raw = json.loads(self.retry_queue_path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError("retry_queue.json must contain a JSON list")
        return list(raw)

    def _save_retry_queue(self, items: List[Dict[str, Any]]) -> None:
        self._ensure_state_dir()
        self.retry_queue_path.write_text(
            json.dumps(items, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _append_jsonl(self, path: Path, record: Dict[str, Any]) -> None:
        self._ensure_state_dir()
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _append_ledger(
        self,
        *,
        timestamp: str,
        message: OutboxMessage,
        action: str,
        reason: str,
        retries: int = 0,
        error: Optional[str] = None,
    ) -> None:
        entry = {
            "timestamp": timestamp,
            "message_id": message.message_id,
            "requested_level": message.level,
            "action": action,
            "reason": reason,
            "channel": self.adapter.name,
            "key": message.key,
            "title": message.title,
            "source": message.source,
            "text": message.text,
            "retries": retries,
            "error": error,
        }
        self._append_jsonl(self.ledger_path, entry)

    def _is_duplicate(self, state: Dict[str, Any], key: Optional[str], now_ts: float) -> bool:
        if not key or self.config.dedup_window_seconds <= 0:
            return False
        prev_ts = state["dedup"].get(key)
        if prev_ts is None:
            return False
        elapsed = now_ts - float(prev_ts)
        return 0 <= elapsed < self.config.dedup_window_seconds

    def _record_dedup(self, state: Dict[str, Any], key: Optional[str], now_ts: float) -> None:
        if key:
            state["dedup"][key] = now_ts

    def _decide(
        self,
        *,
        level: str,
        key: Optional[str],
        state: Dict[str, Any],
        now_dt: datetime,
    ) -> Tuple[str, str]:
        now_ts = now_dt.timestamp()
        if self._is_duplicate(state, key, now_ts):
            return "deduped", "duplicate_key"
        if level == "log":
            return "logged", "level_log"
        if level == "digest":
            return "queued_digest", "level_digest"
        if level == "single":
            if self.config.quiet_hours.contains(now_dt):
                return "queued_digest", "quiet_hours"
            day_key = now_dt.strftime("%Y-%m-%d")
            sent_today = int(state["daily_counts"].get(day_key, 0))
            if sent_today >= self.config.daily_limit:
                return "queued_digest", "daily_limit_exceeded"
            return "send_now", "ok"
        if level == "now":
            return "send_now", "ok"
        raise ValueError(f"Unsupported level: {level!r}. Expected one of {VALID_LEVELS}")

    def send(
        self,
        level: str,
        text: str,
        *,
        key: Optional[str] = None,
        title: Optional[str] = None,
        source: Optional[str] = None,
        meta: Optional[Dict[str, Any]] = None,
        dry_run: bool = False,
        now: Optional[datetime] = None,
    ) -> Decision:
        """Evaluate policies and route one message through the outbox."""
        if level not in VALID_LEVELS:
            raise ValueError(f"Unsupported level: {level!r}. Expected one of {VALID_LEVELS}")

        now_dt = _normalize_dt(now, self._clock)
        now_iso = now_dt.isoformat()
        now_ts = now_dt.timestamp()
        day_key = now_dt.strftime("%Y-%m-%d")

        message = OutboxMessage(
            message_id=uuid.uuid4().hex[:12],
            level=level,
            text=text,
            created_at=now_iso,
            key=key,
            title=title,
            source=source,
            meta=dict(meta or {}),
        )

        state = self._load_state()
        planned_action, reason = self._decide(
            level=level,
            key=key,
            state=state,
            now_dt=now_dt,
        )

        if dry_run:
            preview_action = "sent" if planned_action == "send_now" else planned_action
            return Decision(
                message_id=message.message_id,
                requested_level=level,
                action=preview_action,
                reason=reason,
                channel=self.adapter.name,
                timestamp=now_iso,
                dry_run=True,
                key=key,
            )

        if planned_action == "deduped":
            self._append_ledger(
                timestamp=now_iso,
                message=message,
                action="deduped",
                reason=reason,
            )
            return Decision(
                message_id=message.message_id,
                requested_level=level,
                action="deduped",
                reason=reason,
                channel=self.adapter.name,
                timestamp=now_iso,
                key=key,
            )

        if planned_action == "logged":
            self._record_dedup(state, key, now_ts)
            self._save_state(state)
            self._append_ledger(
                timestamp=now_iso,
                message=message,
                action="logged",
                reason=reason,
            )
            return Decision(
                message_id=message.message_id,
                requested_level=level,
                action="logged",
                reason=reason,
                channel=self.adapter.name,
                timestamp=now_iso,
                key=key,
            )

        if planned_action == "queued_digest":
            self._record_dedup(state, key, now_ts)
            self._save_state(state)
            self._append_jsonl(
                self.digest_path,
                {
                    "queued_at": now_iso,
                    "reason": reason,
                    "message": message.to_dict(),
                },
            )
            self._append_ledger(
                timestamp=now_iso,
                message=message,
                action="queued_digest",
                reason=reason,
            )
            return Decision(
                message_id=message.message_id,
                requested_level=level,
                action="queued_digest",
                reason=reason,
                channel=self.adapter.name,
                timestamp=now_iso,
                key=key,
            )

        # planned_action == "send_now"
        try:
            self.adapter.send(message)
        except Exception as exc:
            error_msg = str(exc) or exc.__class__.__name__
            self._record_dedup(state, key, now_ts)
            if level == "single":
                state["daily_counts"][day_key] = int(state["daily_counts"].get(day_key, 0)) + 1
            self._save_state(state)

            if self.config.max_retries > 0:
                queue = self._load_retry_queue()
                queue.append(
                    {
                        "queued_at": now_iso,
                        "retries": 0,
                        "max_retries": self.config.max_retries,
                        "last_error": error_msg,
                        "last_attempt_at": now_iso,
                        "message": message.to_dict(),
                    }
                )
                self._save_retry_queue(queue)
                self._append_ledger(
                    timestamp=now_iso,
                    message=message,
                    action="queued_retry",
                    reason="delivery_failed",
                    retries=0,
                    error=error_msg,
                )
                return Decision(
                    message_id=message.message_id,
                    requested_level=level,
                    action="queued_retry",
                    reason="delivery_failed",
                    channel=self.adapter.name,
                    timestamp=now_iso,
                    key=key,
                    error=error_msg,
                )

            self._append_ledger(
                timestamp=now_iso,
                message=message,
                action="retry_exhausted",
                reason="max_retries_reached",
                retries=0,
                error=error_msg,
            )
            return Decision(
                message_id=message.message_id,
                requested_level=level,
                action="retry_exhausted",
                reason="max_retries_reached",
                channel=self.adapter.name,
                timestamp=now_iso,
                key=key,
                error=error_msg,
            )

        self._record_dedup(state, key, now_ts)
        if level == "single":
            state["daily_counts"][day_key] = int(state["daily_counts"].get(day_key, 0)) + 1
        self._save_state(state)
        self._append_ledger(
            timestamp=now_iso,
            message=message,
            action="sent",
            reason="ok",
        )
        return Decision(
            message_id=message.message_id,
            requested_level=level,
            action="sent",
            reason="ok",
            channel=self.adapter.name,
            timestamp=now_iso,
            key=key,
        )

    def flush(
        self,
        *,
        dry_run: bool = False,
        now: Optional[datetime] = None,
    ) -> FlushReport:
        """Retry messages currently waiting in the retry queue."""
        now_dt = _normalize_dt(now, self._clock)
        now_iso = now_dt.isoformat()
        queue = self._load_retry_queue()

        if dry_run:
            preview = [
                {
                    "message_id": item["message"]["message_id"],
                    "retries": item["retries"],
                    "max_retries": item["max_retries"],
                    "action": "would_retry",
                }
                for item in queue
            ]
            return FlushReport(
                attempted=len(queue),
                sent=0,
                still_pending=len(queue),
                exhausted=0,
                dry_run=True,
                results=preview,
            )

        remaining: List[Dict[str, Any]] = []
        results: List[Dict[str, Any]] = []
        sent_count = 0
        exhausted_count = 0

        for item in queue:
            msg = OutboxMessage.from_dict(item["message"])
            next_retries = int(item.get("retries", 0)) + 1
            limit = int(item.get("max_retries", self.config.max_retries))
            try:
                self.adapter.send(msg)
            except Exception as exc:
                error_msg = str(exc) or exc.__class__.__name__
                if next_retries >= limit:
                    exhausted_count += 1
                    self._append_ledger(
                        timestamp=now_iso,
                        message=msg,
                        action="retry_exhausted",
                        reason="max_retries_reached",
                        retries=next_retries,
                        error=error_msg,
                    )
                    results.append(
                        {
                            "message_id": msg.message_id,
                            "action": "retry_exhausted",
                            "retries": next_retries,
                            "error": error_msg,
                        }
                    )
                else:
                    updated = dict(item)
                    updated["retries"] = next_retries
                    updated["last_error"] = error_msg
                    updated["last_attempt_at"] = now_iso
                    remaining.append(updated)
                    self._append_ledger(
                        timestamp=now_iso,
                        message=msg,
                        action="retry_failed",
                        reason="delivery_failed",
                        retries=next_retries,
                        error=error_msg,
                    )
                    results.append(
                        {
                            "message_id": msg.message_id,
                            "action": "retry_failed",
                            "retries": next_retries,
                            "error": error_msg,
                        }
                    )
            else:
                sent_count += 1
                self._append_ledger(
                    timestamp=now_iso,
                    message=msg,
                    action="flushed_sent",
                    reason="retry_succeeded",
                    retries=next_retries,
                )
                results.append(
                    {
                        "message_id": msg.message_id,
                        "action": "flushed_sent",
                        "retries": next_retries,
                    }
                )

        self._save_retry_queue(remaining)
        return FlushReport(
            attempted=len(queue),
            sent=sent_count,
            still_pending=len(remaining),
            exhausted=exhausted_count,
            dry_run=False,
            results=results,
        )

    def pending_retries(self) -> List[Dict[str, Any]]:
        """Return a copy of items currently in the retry queue."""
        return self._load_retry_queue()

    def pending_digest(self) -> List[Dict[str, Any]]:
        """Return all queued digest items."""
        if not self.digest_path.exists():
            return []
        items: List[Dict[str, Any]] = []
        for line in self.digest_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped:
                items.append(json.loads(stripped))
        return items

    def flush_digest(
        self,
        *,
        title: str = "Morning Digest",
        dry_run: bool = False,
        now: Optional[datetime] = None,
    ) -> Optional[Decision]:
        """Combine queued digest items into one message and send it via the adapter."""
        items = self.pending_digest()
        if not items:
            return None

        now_dt = _normalize_dt(now, self._clock)
        now_iso = now_dt.isoformat()
        lines = []
        for idx, entry in enumerate(items, 1):
            msg_data = entry["message"]
            item_title = msg_data.get("title")
            prefix = f"{item_title}: " if item_title else ""
            lines.append(f"{idx}. {prefix}{msg_data['text']}")
        body = "\n".join(lines)

        summary_msg = OutboxMessage(
            message_id=uuid.uuid4().hex[:12],
            level="digest",
            title=f"{title} ({len(items)} items)",
            text=body,
            created_at=now_iso,
            source="outbox.digest",
        )

        if dry_run:
            return Decision(
                message_id=summary_msg.message_id,
                requested_level="digest",
                action="digest_sent",
                reason="ok",
                channel=self.adapter.name,
                timestamp=now_iso,
                dry_run=True,
            )

        try:
            self.adapter.send(summary_msg)
        except Exception as exc:
            error_msg = str(exc) or exc.__class__.__name__
            self._append_ledger(
                timestamp=now_iso,
                message=summary_msg,
                action="digest_failed",
                reason="delivery_failed",
                error=error_msg,
            )
            return Decision(
                message_id=summary_msg.message_id,
                requested_level="digest",
                action="digest_failed",
                reason="delivery_failed",
                channel=self.adapter.name,
                timestamp=now_iso,
                error=error_msg,
            )

        self._ensure_state_dir()
        self.digest_path.write_text("", encoding="utf-8")
        self._append_ledger(
            timestamp=now_iso,
            message=summary_msg,
            action="digest_sent",
            reason="ok",
        )
        return Decision(
            message_id=summary_msg.message_id,
            requested_level="digest",
            action="digest_sent",
            reason="ok",
            channel=self.adapter.name,
            timestamp=now_iso,
        )

    def read_ledger(self) -> List[Dict[str, Any]]:
        """Read all JSONL ledger entries."""
        if not self.ledger_path.exists():
            return []
        entries: List[Dict[str, Any]] = []
        for line in self.ledger_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped:
                entries.append(json.loads(stripped))
        return entries


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="outbox.py",
        description="Unified outbound message gate with tiers, dedup, daily cap, quiet hours, retry, and JSONL ledger.",
    )
    parser.add_argument("--config", help="Path to a JSON config file.")
    parser.add_argument("--state-dir", help="Directory for ledger, digest queue, retry queue, and state.")
    parser.add_argument(
        "--adapter",
        choices=("console", "file"),
        default="console",
        help="Built-in delivery adapter (default: console).",
    )
    parser.add_argument(
        "--output-file",
        help="Target file when --adapter file is selected (default: <state-dir>/delivered.jsonl).",
    )
    parser.add_argument("--dedup-window", type=int, help="Dedup window in seconds.")
    parser.add_argument("--daily-limit", type=int, help="Max single-tier deliveries per day.")
    parser.add_argument("--max-retries", type=int, help="Max retry attempts for failed deliveries.")
    parser.add_argument(
        "--quiet-hours",
        help="Enable quiet hours as HH:MM-HH:MM (e.g. 22:00-08:00). Off by default.",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print machine-readable JSON.")

    sub = parser.add_subparsers(dest="command", required=True)

    p_send = sub.add_parser("send", help="Evaluate policies and route one message.")
    p_send.add_argument("--level", choices=VALID_LEVELS, required=True, help="Message tier.")
    p_send.add_argument("--text", required=True, help="Message body.")
    p_send.add_argument("--key", help="Optional dedup key.")
    p_send.add_argument("--title", help="Optional message title.")
    p_send.add_argument("--source", help="Optional caller/module name.")
    p_send.add_argument("--dry-run", action="store_true", help="Show the decision without writing state or sending.")
    p_send.add_argument("--now", help="Override timestamp in ISO-8601 format (for reproducible runs).")

    p_flush = sub.add_parser("flush", help="Retry pending failed deliveries.")
    p_flush.add_argument("--dry-run", action="store_true", help="Preview pending retries without sending.")
    p_flush.add_argument("--now", help="Override timestamp in ISO-8601 format.")

    p_digest = sub.add_parser("digest", help="Send all queued digest items as one summary message.")
    p_digest.add_argument("--title", default="Morning Digest", help="Summary title.")
    p_digest.add_argument("--dry-run", action="store_true", help="Preview without sending or clearing the queue.")
    p_digest.add_argument("--now", help="Override timestamp in ISO-8601 format.")

    sub.add_parser("status", help="Show counts of pending retries, digest items, and ledger rows.")

    return parser


def _build_outbox_from_args(args: argparse.Namespace) -> Outbox:
    config = OutboxConfig.from_json_file(args.config) if args.config else OutboxConfig()
    if args.state_dir is not None:
        config.state_dir = Path(args.state_dir)
    if args.dedup_window is not None:
        config.dedup_window_seconds = args.dedup_window
    if args.daily_limit is not None:
        config.daily_limit = args.daily_limit
    if args.max_retries is not None:
        config.max_retries = args.max_retries
    if args.quiet_hours:
        parts = args.quiet_hours.split("-")
        if len(parts) != 2:
            raise ValueError("--quiet-hours must look like HH:MM-HH:MM")
        config.quiet_hours = QuietHours(enabled=True, start=parts[0], end=parts[1])
    # Re-validate after overrides
    config = OutboxConfig(
        state_dir=config.state_dir,
        dedup_window_seconds=config.dedup_window_seconds,
        daily_limit=config.daily_limit,
        max_retries=config.max_retries,
        quiet_hours=config.quiet_hours,
    )

    if args.adapter == "file":
        target = Path(args.output_file) if args.output_file else (config.state_dir / "delivered.jsonl")
        adapter: ChannelAdapter = FileAdapter(target)
    else:
        adapter = ConsoleAdapter()

    return Outbox(config=config, adapter=adapter)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        box = _build_outbox_from_args(args)
    except Exception as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    now_dt = _parse_iso_datetime(args.now) if getattr(args, "now", None) else None

    if args.command == "send":
        decision = box.send(
            args.level,
            args.text,
            key=args.key,
            title=args.title,
            source=args.source,
            dry_run=args.dry_run,
            now=now_dt,
        )
        if args.as_json:
            print(json.dumps(decision.to_dict(), ensure_ascii=False))
        else:
            mode = " (dry-run)" if decision.dry_run else ""
            print(
                f"decision{mode}: action={decision.action} reason={decision.reason} "
                f"level={decision.requested_level} channel={decision.channel} id={decision.message_id}"
            )
        return 0

    if args.command == "flush":
        report = box.flush(dry_run=args.dry_run, now=now_dt)
        if args.as_json:
            print(json.dumps(report.to_dict(), ensure_ascii=False))
        else:
            mode = " (dry-run)" if report.dry_run else ""
            print(
                f"flush{mode}: attempted={report.attempted} sent={report.sent} "
                f"still_pending={report.still_pending} exhausted={report.exhausted}"
            )
        return 0

    if args.command == "digest":
        decision = box.flush_digest(title=args.title, dry_run=args.dry_run, now=now_dt)
        if decision is None:
            if args.as_json:
                print(json.dumps({"action": "noop", "reason": "digest_empty"}, ensure_ascii=False))
            else:
                print("digest: empty queue, nothing to send")
            return 0
        if args.as_json:
            print(json.dumps(decision.to_dict(), ensure_ascii=False))
        else:
            mode = " (dry-run)" if decision.dry_run else ""
            print(f"digest{mode}: action={decision.action} reason={decision.reason} id={decision.message_id}")
        return 0

    if args.command == "status":
        payload = {
            "state_dir": str(box.config.state_dir),
            "pending_retries": len(box.pending_retries()),
            "pending_digest": len(box.pending_digest()),
            "ledger_entries": len(box.read_ledger()),
        }
        if args.as_json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(
                f"status: pending_retries={payload['pending_retries']} "
                f"pending_digest={payload['pending_digest']} "
                f"ledger_entries={payload['ledger_entries']}"
            )
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
