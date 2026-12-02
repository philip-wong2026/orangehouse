"""Channel adapters for the unified outbox.

Only local adapters (console and file) ship by default. Connect a real chat
service by subclassing ChannelAdapter and implementing send().
"""

from __future__ import annotations

import json
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, TextIO, Union


class DeliveryError(RuntimeError):
    """Raised by a ChannelAdapter when a message cannot be delivered."""


@dataclass
class OutboxMessage:
    """Normalized message passed from Outbox to a ChannelAdapter."""

    message_id: str
    level: str
    text: str
    created_at: str
    key: Optional[str] = None
    title: Optional[str] = None
    source: Optional[str] = None
    meta: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "message_id": self.message_id,
            "level": self.level,
            "text": self.text,
            "created_at": self.created_at,
            "key": self.key,
            "title": self.title,
            "source": self.source,
            "meta": dict(self.meta),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "OutboxMessage":
        return cls(
            message_id=str(data["message_id"]),
            level=str(data["level"]),
            text=str(data["text"]),
            created_at=str(data["created_at"]),
            key=data.get("key"),
            title=data.get("title"),
            source=data.get("source"),
            meta=dict(data.get("meta") or {}),
        )


class ChannelAdapter(ABC):
    """Base interface for all outbound channels."""

    name: str = "base"

    @abstractmethod
    def send(self, message: OutboxMessage) -> None:
        """Deliver one message. Raise an exception (e.g. DeliveryError) on failure."""


class ConsoleAdapter(ChannelAdapter):
    """Print messages to a text stream (stdout by default)."""

    name: str = "console"

    def __init__(self, stream: Optional[TextIO] = None) -> None:
        self._stream = stream

    def send(self, message: OutboxMessage) -> None:
        stream = self._stream if self._stream is not None else sys.stdout
        header = f"[OUTBOX][{message.level}] {message.created_at}"
        if message.source:
            header += f" [{message.source}]"
        if message.title:
            body = f"{message.title}: {message.text}"
        else:
            body = message.text
        stream.write(f"{header} {body}\n")
        stream.flush()


class FileAdapter(ChannelAdapter):
    """Append delivered messages as JSONL lines to a local file."""

    name: str = "file"

    def __init__(self, path: Union[str, Path]) -> None:
        self.path = Path(path)

    def send(self, message: OutboxMessage) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "delivered_at": datetime.now(timezone.utc).isoformat(),
            "channel": self.name,
            "message": message.to_dict(),
        }
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
