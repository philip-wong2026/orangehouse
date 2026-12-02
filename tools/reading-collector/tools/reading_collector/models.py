"""Data models and tier definitions for reading cards."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional


class Tier(str, Enum):
    """Supported shelf tiers for organizing reading cards."""

    INBOX = "inbox"
    READ = "read"
    FEATURED = "featured"
    ARCHIVE = "archive"


TIER_LABELS_ZH: Dict[Tier, str] = {
    Tier.INBOX: "待读",
    Tier.READ: "已读",
    Tier.FEATURED: "精选",
    Tier.ARCHIVE: "归档",
}

TIER_DESCRIPTIONS: Dict[Tier, str] = {
    Tier.INBOX: "Newly saved links waiting to be read or triaged",
    Tier.READ: "Finished items kept for general reference",
    Tier.FEATURED: "High-value references worth revisiting often",
    Tier.ARCHIVE: "Completed or lower-priority items stored out of active view",
}

_TIER_ALIASES: Dict[str, Tier] = {
    "inbox": Tier.INBOX,
    "unread": Tier.INBOX,
    "todo": Tier.INBOX,
    "待读": Tier.INBOX,
    "收件箱": Tier.INBOX,
    "read": Tier.READ,
    "done": Tier.READ,
    "normal": Tier.READ,
    "已读": Tier.READ,
    "常规": Tier.READ,
    "featured": Tier.FEATURED,
    "star": Tier.FEATURED,
    "starred": Tier.FEATURED,
    "highlight": Tier.FEATURED,
    "精选": Tier.FEATURED,
    "精华": Tier.FEATURED,
    "archive": Tier.ARCHIVE,
    "archived": Tier.ARCHIVE,
    "cold": Tier.ARCHIVE,
    "归档": Tier.ARCHIVE,
    "冷存": Tier.ARCHIVE,
}


def parse_tier(value: str | Tier) -> Tier:
    """Resolve an English or Chinese tier name into a canonical Tier enum."""
    if isinstance(value, Tier):
        return value
    key = str(value).strip().lower()
    if key in _TIER_ALIASES:
        return _TIER_ALIASES[key]
    valid = ", ".join(f"{t.value}/{TIER_LABELS_ZH[t]}" for t in Tier)
    raise ValueError(f"Unknown tier '{value}'. Valid tiers: {valid}")


@dataclass
class FetchResult:
    """Normalized content extracted from a URL or local document."""

    url: str
    normalized_url: str
    domain: str
    title: str
    content: str
    summary: str = ""
    author: str = ""
    published_at: str = ""
    keywords: List[str] = field(default_factory=list)
    word_count: int = 0
    reading_minutes: int = 1
    content_type: str = "text/html"
    status_code: int = 200


@dataclass
class ReadingCard:
    """A structured reading/bookmark card stored as a Markdown file."""

    card_id: str
    title: str
    url: str
    normalized_url: str
    domain: str
    tier: Tier
    saved_at: str
    updated_at: str
    summary: str = ""
    author: str = ""
    published_at: str = ""
    tags: List[str] = field(default_factory=list)
    notes: str = ""
    excerpt: str = ""
    word_count: int = 0
    reading_minutes: int = 1
    file_path: Optional[str] = None

    def to_index_entry(self) -> Dict[str, object]:
        """Serialize lightweight metadata plus searchable preview for index.json."""
        return {
            "id": self.card_id,
            "title": self.title,
            "url": self.url,
            "normalized_url": self.normalized_url,
            "domain": self.domain,
            "tier": self.tier.value,
            "saved_at": self.saved_at,
            "updated_at": self.updated_at,
            "summary": self.summary,
            "author": self.author,
            "published_at": self.published_at,
            "tags": list(self.tags),
            "notes": self.notes,
            "word_count": self.word_count,
            "reading_minutes": self.reading_minutes,
            "file_path": self.file_path or "",
        }

    def to_dict(self) -> Dict[str, object]:
        """Serialize the complete card, including excerpt, for JSON output."""
        data = self.to_index_entry()
        data["excerpt"] = self.excerpt
        return data


@dataclass
class SearchHit:
    """A matched card with relevance score, matched fields, and excerpt snippet."""

    card: ReadingCard
    score: float
    matched_fields: List[str] = field(default_factory=list)
    snippet: str = ""

    def to_dict(self) -> Dict[str, object]:
        """Serialize search hit for JSON output."""
        return {
            "id": self.card.card_id,
            "title": self.card.title,
            "url": self.card.url,
            "domain": self.card.domain,
            "tier": self.card.tier.value,
            "tags": list(self.card.tags),
            "saved_at": self.card.saved_at,
            "score": round(self.score, 2),
            "matched_fields": list(self.matched_fields),
            "snippet": self.snippet,
            "file_path": self.card.file_path or "",
        }
