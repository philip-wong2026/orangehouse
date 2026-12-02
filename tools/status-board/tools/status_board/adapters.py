"""Pluggable chat-channel adapters and platform payload builders."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any, Callable, Optional
import urllib.error
import urllib.request

from .models import RenderedCard


class AdapterError(RuntimeError):
    """Base error raised by a chat channel adapter."""


class MessageNotFoundError(AdapterError):
    """Raised when an in-place edit targets a deleted or expired message."""


class DeleteNotSupportedError(AdapterError):
    """Raised when a channel does not allow deleting posted messages."""


def build_webhook_payload(card: RenderedCard) -> dict[str, Any]:
    """Build a platform-neutral JSON payload for generic webhook bridges."""
    return {
        "board_id": card.board_id,
        "title": card.title,
        "language": card.language,
        "collapsed": card.collapsed,
        "content_hash": card.content_hash,
        "updated_at": card.updated_at,
        "footer": card.footer,
        "markdown": card.markdown,
        "plain_text": card.plain_text,
        "sections": [
            {
                "key": section.key,
                "heading": section.heading,
                "count": section.count,
                "lines": list(section.lines),
            }
            for section in card.sections
        ],
    }


def build_slack_payload(card: RenderedCard, channel: str = "") -> dict[str, Any]:
    """Build a Slack Block Kit message payload from a RenderedCard."""
    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": card.title[:150]},
        }
    ]
    for section in card.sections:
        body = "\n".join(section.lines)
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*{section.heading}*\n{body}"[:3000],
                },
            }
        )
    if card.footer:
        blocks.append(
            {
                "type": "context",
                "elements": [{"type": "mrkdwn", "text": card.footer[:2000]}],
            }
        )
    payload: dict[str, Any] = {
        "text": card.plain_text,
        "blocks": blocks,
    }
    if channel:
        payload["channel"] = channel
    return payload


def build_feishu_card(card: RenderedCard) -> dict[str, Any]:
    """Build a Feishu/Lark interactive card JSON payload from a RenderedCard."""
    elements: list[dict[str, Any]] = []
    for idx, section in enumerate(card.sections):
        if idx > 0:
            elements.append({"tag": "hr"})
        elements.append(
            {
                "tag": "markdown",
                "content": f"**{section.heading}**\n" + "\n".join(section.lines),
            }
        )
    if card.footer:
        elements.append({"tag": "markdown", "content": f"*{card.footer}*"})

    return {
        "schema": "2.0",
        "header": {
            "title": {"tag": "plain_text", "content": card.title},
            "template": "grey" if card.collapsed else "blue",
        },
        "body": {
            "elements": elements,
        },
    }


def build_telegram_payload(card: RenderedCard, chat_id: str = "") -> dict[str, Any]:
    """Build a Telegram Bot API sendMessage / editMessageText JSON payload."""
    payload: dict[str, Any] = {
        "text": card.plain_text[:4096],
        "disable_web_page_preview": True,
    }
    if chat_id:
        payload["chat_id"] = chat_id
    return payload


class ChatAdapter(ABC):
    """Minimal transport interface for maintaining one live card in a chat channel."""

    @abstractmethod
    def post(self, card: RenderedCard) -> str:
        """Create a new message in the channel and return its message_id."""

    @abstractmethod
    def update(self, message_id: str, card: RenderedCard) -> None:
        """Replace an existing message in place.

        Must raise MessageNotFoundError if the target message no longer exists.
        """

    @abstractmethod
    def delete(self, message_id: str) -> None:
        """Remove an existing message from the channel.

        May raise DeleteNotSupportedError if the channel forbids deletion.
        """


@dataclass
class MemoryAdapter(ChatAdapter):
    """In-memory adapter for unit tests and local simulation."""

    allow_delete: bool = True
    messages: dict[str, RenderedCard] = field(default_factory=dict)
    history: list[tuple[str, str, str]] = field(default_factory=list)
    _seq: int = 0

    def post(self, card: RenderedCard) -> str:
        self._seq += 1
        message_id = f"msg-{self._seq}"
        self.messages[message_id] = card
        self.history.append(("post", message_id, card.content_hash))
        return message_id

    def update(self, message_id: str, card: RenderedCard) -> None:
        if message_id not in self.messages:
            raise MessageNotFoundError(f"Message {message_id!r} not found")
        self.messages[message_id] = card
        self.history.append(("update", message_id, card.content_hash))

    def delete(self, message_id: str) -> None:
        if not self.allow_delete:
            raise DeleteNotSupportedError("Delete disabled on MemoryAdapter")
        if message_id not in self.messages:
            raise MessageNotFoundError(f"Message {message_id!r} not found")
        del self.messages[message_id]
        self.history.append(("delete", message_id, ""))


class FilePreviewAdapter(ChatAdapter):
    """Write the single live card to a local file for zero-credential previews."""

    def __init__(self, preview_path: str | Path, format_name: str = "markdown") -> None:
        self.preview_path = Path(preview_path).expanduser()
        self.format_name = format_name

    def _serialize(self, card: RenderedCard) -> str:
        if self.format_name == "plain":
            return card.plain_text + "\n"
        if self.format_name == "json":
            return json.dumps(build_webhook_payload(card), ensure_ascii=False, indent=2) + "\n"
        return card.markdown + "\n"

    def post(self, card: RenderedCard) -> str:
        self.preview_path.parent.mkdir(parents=True, exist_ok=True)
        self.preview_path.write_text(self._serialize(card), encoding="utf-8")
        return f"file:{self.preview_path.name}"

    def update(self, message_id: str, card: RenderedCard) -> None:
        if not self.preview_path.exists():
            raise MessageNotFoundError(f"Preview file missing for {message_id}")
        self.preview_path.write_text(self._serialize(card), encoding="utf-8")

    def delete(self, message_id: str) -> None:
        if self.preview_path.exists():
            self.preview_path.unlink()


HttpSender = Callable[[str, str, Optional[dict[str, Any]], dict[str, str]], tuple[int, dict[str, Any]]]


def _default_http_sender(
    method: str,
    url: str,
    body: dict[str, Any] | None,
    headers: dict[str, str],
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url=url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8").strip()
            parsed = json.loads(raw) if raw else {}
            return resp.status, parsed if isinstance(parsed, dict) else {"raw": parsed}
    except urllib.error.HTTPError as exc:
        raw_err = exc.read().decode("utf-8", errors="replace").strip()
        try:
            parsed_err = json.loads(raw_err) if raw_err else {}
        except json.JSONDecodeError:
            parsed_err = {"error": raw_err}
        return exc.code, parsed_err if isinstance(parsed_err, dict) else {"error": raw_err}
    except urllib.error.URLError as exc:
        raise AdapterError(f"Network error calling {method} {url}: {exc}") from exc


class WebhookAdapter(ChatAdapter):
    """Generic HTTP JSON adapter using POST / PATCH / DELETE against a gateway URL.

    Expected endpoints:
    - POST   {base_url}               -> returns {"message_id": "..."}
    - PATCH  {base_url}/{message_id}  -> updates message in place (404 -> MessageNotFoundError)
    - DELETE {base_url}/{message_id}  -> deletes message (405 -> DeleteNotSupportedError)
    """

    def __init__(
        self,
        base_url: str,
        *,
        headers: dict[str, str] | None = None,
        payload_builder: Callable[[RenderedCard], dict[str, Any]] = build_webhook_payload,
        http_sender: HttpSender | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        if not self.base_url:
            raise ValueError("WebhookAdapter.base_url must not be empty")
        self.headers = {"Content-Type": "application/json", **(headers or {})}
        self.payload_builder = payload_builder
        self._send = http_sender or _default_http_sender

    def post(self, card: RenderedCard) -> str:
        status, data = self._send("POST", self.base_url, self.payload_builder(card), self.headers)
        if not (200 <= status < 300):
            raise AdapterError(f"POST {self.base_url} failed with HTTP {status}: {data}")
        message_id = data.get("message_id") or data.get("id")
        if not message_id:
            raise AdapterError(f"POST {self.base_url} response missing 'message_id': {data}")
        return str(message_id)

    def update(self, message_id: str, card: RenderedCard) -> None:
        url = f"{self.base_url}/{message_id}"
        status, data = self._send("PATCH", url, self.payload_builder(card), self.headers)
        if status == 404:
            raise MessageNotFoundError(f"Message {message_id!r} not found (HTTP 404)")
        if not (200 <= status < 300):
            raise AdapterError(f"PATCH {url} failed with HTTP {status}: {data}")

    def delete(self, message_id: str) -> None:
        url = f"{self.base_url}/{message_id}"
        status, data = self._send("DELETE", url, None, self.headers)
        if status == 405:
            raise DeleteNotSupportedError(f"DELETE not supported on {url} (HTTP 405)")
        if status == 404:
            return
        if not (200 <= status < 300):
            raise AdapterError(f"DELETE {url} failed with HTTP {status}: {data}")
