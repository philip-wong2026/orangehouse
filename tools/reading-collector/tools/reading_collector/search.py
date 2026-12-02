"""Full-text and metadata search across local reading cards."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Iterable, List, Optional, Sequence, Tuple

from .models import ReadingCard, SearchHit, Tier, parse_tier

_TERM_RE = re.compile(r'"([^"]+)"|(\S+)')

_FIELD_WEIGHTS: Sequence[Tuple[str, float]] = (
    ("title", 6.0),
    ("tags", 5.0),
    ("summary", 3.5),
    ("notes", 3.5),
    ("author", 2.5),
    ("domain", 2.0),
    ("url", 1.5),
    ("excerpt", 1.5),
)


@dataclass
class SearchQuery:
    """Parameters controlling a reading library search."""

    text: str = ""
    tiers: List[Tier] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)
    domain: Optional[str] = None
    author: Optional[str] = None
    since: Optional[str] = None
    until: Optional[str] = None
    exclude_archive: bool = False
    match_any: bool = False
    limit: Optional[int] = None


def tokenize_query(text: str) -> List[str]:
    """Split a search string into lowercase terms, respecting quoted phrases."""
    terms: List[str] = []
    for match in _TERM_RE.finditer(text.strip()):
        token = (match.group(1) or match.group(2) or "").strip().lower()
        if token and token not in terms:
            terms.append(token)
    return terms


def _matches_filters(card: ReadingCard, query: SearchQuery) -> bool:
    if query.tiers:
        resolved = {parse_tier(t) for t in query.tiers}
        if card.tier not in resolved:
            return False
    elif query.exclude_archive and card.tier == Tier.ARCHIVE:
        return False

    if query.tags:
        required = {re.sub(r"\s+", "-", t.strip().lower()) for t in query.tags if t.strip()}
        if not required.issubset(set(card.tags)):
            return False

    if query.domain and query.domain.strip().lower() not in card.domain.lower():
        return False

    if query.author and query.author.strip().lower() not in card.author.lower():
        return False

    card_date = card.saved_at[:10]
    if query.since and card_date < query.since[:10]:
        return False
    if query.until and card_date > query.until[:10]:
        return False

    return True


def _build_snippet(card: ReadingCard, terms: Sequence[str], max_chars: int = 160) -> str:
    """Return a readable context snippet around the first matching term."""
    candidates = [card.summary, card.notes, card.excerpt]
    for source in candidates:
        cleaned = re.sub(r"\s+", " ", source).strip()
        if not cleaned:
            continue
        lowered = cleaned.lower()
        positions = [lowered.find(term) for term in terms if lowered.find(term) != -1]
        if positions:
            pos = min(positions)
            start = max(0, pos - 40)
            end = min(len(cleaned), start + max_chars)
            prefix = "…" if start > 0 else ""
            suffix = "…" if end < len(cleaned) else ""
            return f"{prefix}{cleaned[start:end].strip()}{suffix}"

    fallback = re.sub(r"\s+", " ", card.summary or card.excerpt).strip()
    if len(fallback) <= max_chars:
        return fallback
    return fallback[: max_chars - 1].rstrip() + "…"


def _field_values(card: ReadingCard) -> List[Tuple[str, str, float]]:
    return [
        ("title", card.title, 6.0),
        ("tags", " ".join(card.tags), 5.0),
        ("summary", card.summary, 3.5),
        ("notes", card.notes, 3.5),
        ("author", card.author, 2.5),
        ("domain", card.domain, 2.0),
        ("url", card.url, 1.5),
        ("excerpt", card.excerpt, 1.5),
    ]


def search_cards(cards: Iterable[ReadingCard], query: SearchQuery) -> List[SearchHit]:
    """Filter and rank cards by relevance to a SearchQuery."""
    terms = tokenize_query(query.text)
    hits: List[SearchHit] = []

    for card in cards:
        if not _matches_filters(card, query):
            continue

        if not terms:
            base_score = 1.3 if card.tier == Tier.FEATURED else 1.0
            hits.append(
                SearchHit(
                    card=card,
                    score=base_score,
                    matched_fields=[],
                    snippet=_build_snippet(card, []),
                )
            )
            continue

        fields = _field_values(card)
        term_hits = 0
        score = 0.0
        matched_fields: List[str] = []

        for term in terms:
            term_matched = False
            for field_name, raw_value, weight in fields:
                if not raw_value:
                    continue
                count = raw_value.lower().count(term)
                if count > 0:
                    term_matched = True
                    # Cap frequency multiplier so long bodies do not drown out title matches.
                    score += weight * (1.0 + min(count - 1, 4) * 0.25)
                    if field_name not in matched_fields:
                        matched_fields.append(field_name)
            if term_matched:
                term_hits += 1

        if query.match_any:
            if term_hits == 0:
                continue
        else:
            if term_hits < len(terms):
                continue

        if card.tier == Tier.FEATURED:
            score += 0.3

        hits.append(
            SearchHit(
                card=card,
                score=score,
                matched_fields=matched_fields,
                snippet=_build_snippet(card, terms),
            )
        )

    hits.sort(key=lambda h: (h.score, h.card.saved_at), reverse=True)
    if query.limit is not None and query.limit >= 0:
        hits = hits[: query.limit]
    return hits
