"""Unified outbound message gate (outbox) package."""

from __future__ import annotations

try:
    from .adapters import (
        ChannelAdapter,
        ConsoleAdapter,
        DeliveryError,
        FileAdapter,
        OutboxMessage,
    )
    from .guard import DEFAULT_PATTERNS, Finding, load_patterns, scan_directory
    from .outbox import Decision, FlushReport, Outbox, OutboxConfig, QuietHours, VALID_LEVELS
except ImportError:
    from adapters import (  # type: ignore[no-redef]
        ChannelAdapter,
        ConsoleAdapter,
        DeliveryError,
        FileAdapter,
        OutboxMessage,
    )
    from guard import DEFAULT_PATTERNS, Finding, load_patterns, scan_directory  # type: ignore[no-redef]
    from outbox import (  # type: ignore[no-redef]
        Decision,
        FlushReport,
        Outbox,
        OutboxConfig,
        QuietHours,
        VALID_LEVELS,
    )

__all__ = [
    "ChannelAdapter",
    "ConsoleAdapter",
    "DEFAULT_PATTERNS",
    "Decision",
    "DeliveryError",
    "FileAdapter",
    "Finding",
    "FlushReport",
    "Outbox",
    "OutboxConfig",
    "OutboxMessage",
    "QuietHours",
    "VALID_LEVELS",
    "load_patterns",
    "scan_directory",
]
