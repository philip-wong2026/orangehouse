"""Generic single-message chat status board package."""

from .adapters import (
    AdapterError,
    ChatAdapter,
    DeleteNotSupportedError,
    FilePreviewAdapter,
    MemoryAdapter,
    MessageNotFoundError,
    WebhookAdapter,
    build_feishu_card,
    build_slack_payload,
    build_telegram_payload,
    build_webhook_payload,
)
from .board import StatusBoard, SyncResult
from .lifecycle import SweepResult, has_active_work, should_retire_card, sweep_state
from .models import (
    BoardConfig,
    BoardState,
    ChannelCursor,
    DecisionItem,
    QuotaItem,
    RenderedCard,
    RenderedSection,
    TaskItem,
)
from .renderer import render_card, render_collapsed_card
from .store import BoardStore, StoreError

__all__ = [
    "AdapterError",
    "BoardConfig",
    "BoardState",
    "BoardStore",
    "ChannelCursor",
    "ChatAdapter",
    "DecisionItem",
    "DeleteNotSupportedError",
    "FilePreviewAdapter",
    "MemoryAdapter",
    "MessageNotFoundError",
    "QuotaItem",
    "RenderedCard",
    "RenderedSection",
    "StatusBoard",
    "StoreError",
    "SweepResult",
    "SyncResult",
    "TaskItem",
    "WebhookAdapter",
    "build_feishu_card",
    "build_slack_payload",
    "build_telegram_payload",
    "build_webhook_payload",
    "has_active_work",
    "render_card",
    "render_collapsed_card",
    "should_retire_card",
    "sweep_state",
]
