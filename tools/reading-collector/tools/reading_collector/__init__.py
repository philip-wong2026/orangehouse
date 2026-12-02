"""Reading Collector: fetch URLs, build tiered Markdown cards, and search them locally."""

from .card_store import CardStore, DuplicateCardError, CardNotFoundError
from .fetcher import ContentFetcher, FetchError, extract_html_content, normalize_url
from .models import FetchResult, ReadingCard, SearchHit, Tier, parse_tier
from .search import SearchQuery, search_cards

__all__ = [
    "CardNotFoundError",
    "CardStore",
    "ContentFetcher",
    "DuplicateCardError",
    "FetchError",
    "FetchResult",
    "ReadingCard",
    "SearchHit",
    "SearchQuery",
    "Tier",
    "extract_html_content",
    "normalize_url",
    "parse_tier",
    "search_cards",
]
