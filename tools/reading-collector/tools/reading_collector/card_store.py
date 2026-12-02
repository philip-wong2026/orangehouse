"""Markdown card storage, tiering (分档), deduplication, and JSON indexing."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Dict, Iterable, List, Optional

from .fetcher import normalize_url
from .models import FetchResult, ReadingCard, Tier, parse_tier

_SLUG_UNSAFE_RE = re.compile(r"[^\w\u3400-\u9fff-]+")
_MULTI_DASH_RE = re.compile(r"-{2,}")


class CardStoreError(RuntimeError):
    """Base error for card store operations."""


class DuplicateCardError(CardStoreError):
    """Raised when saving a URL that already exists in the library."""

    def __init__(self, existing: ReadingCard) -> None:
        self.existing = existing
        super().__init__(
            f"URL already saved as card '{existing.card_id}' in tier '{existing.tier.value}'."
        )


class CardNotFoundError(CardStoreError):
    """Raised when a requested card ID cannot be found or is ambiguous."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _normalize_tags(tags: Iterable[str]) -> List[str]:
    seen = set()
    result: List[str] = []
    for raw in tags:
        cleaned = re.sub(r"\s+", "-", raw.strip().lower())
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _slugify(text: str, max_len: int = 48) -> str:
    slug = _SLUG_UNSAFE_RE.sub("-", text.strip().lower())
    slug = _MULTI_DASH_RE.sub("-", slug).strip("-_")
    if not slug:
        return "card"
    return slug[:max_len].rstrip("-_") or "card"


def _make_card_id(normalized_url: str, saved_at: str) -> str:
    date_part = saved_at[:10].replace("-", "")
    if len(date_part) != 8 or not date_part.isdigit():
        date_part = datetime.now(timezone.utc).strftime("%Y%m%d")
    digest = hashlib.sha256(normalized_url.encode("utf-8")).hexdigest()[:8]
    return f"{date_part}-{digest}"


def _yaml_quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _parse_yaml_scalar(raw: str) -> object:
    val = raw.strip()
    if not val:
        return ""
    if val.startswith('"') and val.endswith('"'):
        try:
            return json.loads(val)
        except json.JSONDecodeError:
            return val[1:-1]
    if val.startswith("'") and val.endswith("'"):
        return val[1:-1].replace("''", "'")
    if re.fullmatch(r"-?\d+", val):
        return int(val)
    return val


def render_card_markdown(card: ReadingCard) -> str:
    """Render a ReadingCard to a YAML-frontmatter Markdown document."""
    fm_lines = [
        "---",
        f"id: {_yaml_quote(card.card_id)}",
        f"title: {_yaml_quote(card.title)}",
        f"url: {_yaml_quote(card.url)}",
        f"normalized_url: {_yaml_quote(card.normalized_url)}",
        f"domain: {_yaml_quote(card.domain)}",
        f"tier: {_yaml_quote(card.tier.value)}",
        f"author: {_yaml_quote(card.author)}",
        f"published_at: {_yaml_quote(card.published_at)}",
        f"saved_at: {_yaml_quote(card.saved_at)}",
        f"updated_at: {_yaml_quote(card.updated_at)}",
        f"word_count: {card.word_count}",
        f"reading_minutes: {card.reading_minutes}",
        f"summary: {_yaml_quote(card.summary)}",
    ]
    if card.tags:
        fm_lines.append("tags:")
        for tag in card.tags:
            fm_lines.append(f"  - {_yaml_quote(tag)}")
    else:
        fm_lines.append("tags: []")
    fm_lines.append("---")

    body_parts = [
        f"# {card.title}",
        "",
        f"> Source: {card.url}",
        "",
        "## Summary",
        "",
        card.summary or "(No summary available.)",
        "",
        "## Notes",
        "",
        card.notes.strip() if card.notes.strip() else "",
        "",
        "## Excerpt",
        "",
        card.excerpt.strip() if card.excerpt.strip() else "",
        "",
    ]
    return "\n".join(fm_lines) + "\n\n" + "\n".join(body_parts)


def parse_card_markdown(text: str, file_path: Optional[Path] = None) -> ReadingCard:
    """Parse a Markdown card file back into a ReadingCard instance."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise CardStoreError(f"Card file is missing YAML frontmatter: {file_path or '<memory>'}")

    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        raise CardStoreError(f"Card file has unterminated YAML frontmatter: {file_path or '<memory>'}")

    meta: Dict[str, object] = {}
    current_list_key: Optional[str] = None
    for line in lines[1:end_idx]:
        if not line.strip():
            continue
        if line.startswith("  - ") or line.startswith("- "):
            if current_list_key is not None:
                item = line.split("- ", 1)[1]
                meta.setdefault(current_list_key, [])
                assert isinstance(meta[current_list_key], list)
                meta[current_list_key].append(str(_parse_yaml_scalar(item)))
            continue
        if ":" in line:
            key, rest = line.split(":", 1)
            key = key.strip()
            rest_stripped = rest.strip()
            if rest_stripped == "[]":
                meta[key] = []
                current_list_key = None
            elif rest_stripped == "":
                meta[key] = []
                current_list_key = key
            else:
                meta[key] = _parse_yaml_scalar(rest_stripped)
                current_list_key = None

    body = "\n".join(lines[end_idx + 1 :])
    sections = _extract_sections(body)

    summary = str(meta.get("summary") or "").strip()
    if not summary:
        sec_summary = sections.get("summary", "").strip()
        if sec_summary and sec_summary != "(No summary available.)":
            summary = sec_summary

    notes = sections.get("notes", "").strip()
    excerpt = sections.get("excerpt", "").strip()

    tier_raw = str(meta.get("tier") or Tier.INBOX.value)
    tier = parse_tier(tier_raw)

    raw_tags = meta.get("tags")
    tags = _normalize_tags(raw_tags) if isinstance(raw_tags, list) else []

    url = str(meta.get("url") or "")
    normalized_url = str(meta.get("normalized_url") or "")
    domain = str(meta.get("domain") or "")
    if url and (not normalized_url or not domain):
        normalized_url, domain = normalize_url(url)

    return ReadingCard(
        card_id=str(meta.get("id") or ""),
        title=str(meta.get("title") or ""),
        url=url,
        normalized_url=normalized_url,
        domain=domain,
        tier=tier,
        saved_at=str(meta.get("saved_at") or ""),
        updated_at=str(meta.get("updated_at") or ""),
        summary=summary,
        author=str(meta.get("author") or ""),
        published_at=str(meta.get("published_at") or ""),
        tags=tags,
        notes=notes,
        excerpt=excerpt,
        word_count=int(meta.get("word_count") or 0),
        reading_minutes=int(meta.get("reading_minutes") or 1),
        file_path=str(file_path) if file_path is not None else None,
    )


def _extract_sections(body: str) -> Dict[str, str]:
    """Split top-level ## sections from a card's Markdown body."""
    sections: Dict[str, List[str]] = {}
    current_name: Optional[str] = None
    for line in body.splitlines():
        if line.startswith("## "):
            heading = line[3:].strip().lower()
            if heading in {"summary", "notes", "excerpt"}:
                current_name = heading
                sections[current_name] = []
                continue
        if current_name is not None:
            sections[current_name].append(line)
    return {k: "\n".join(v).strip() for k, v in sections.items()}


class CardStore:
    """Local filesystem store for tiered reading cards and their JSON index."""

    def __init__(self, root_dir: str | Path) -> None:
        self.root_dir = Path(root_dir).expanduser().resolve()
        self.cards_dir = self.root_dir / "cards"
        self.index_path = self.root_dir / "index.json"
        self.ensure_layout()

    def ensure_layout(self) -> None:
        """Create the library directory and all four tier folders."""
        self.root_dir.mkdir(parents=True, exist_ok=True)
        for tier in Tier:
            (self.cards_dir / tier.value).mkdir(parents=True, exist_ok=True)

    def tier_dir(self, tier: Tier) -> Path:
        return self.cards_dir / tier.value

    def _relative_card_path(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.root_dir).as_posix()
        except ValueError:
            return path.as_posix()

    def _resolve_card_path(self, stored_path: str) -> Path:
        candidate = Path(stored_path)
        if candidate.is_absolute():
            return candidate
        return self.root_dir / candidate

    def _card_filename(self, card_id: str, title: str) -> str:
        date_prefix, short_hash = (card_id.split("-", 1) + ["00000000"])[:2]
        slug = _slugify(title)
        return f"{date_prefix}-{slug}-{short_hash}.md"

    def _write_card_file(self, card: ReadingCard, target_path: Path) -> None:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(render_card_markdown(card), encoding="utf-8")
        card.file_path = self._relative_card_path(target_path)

    def _save_index(self, cards: List[ReadingCard]) -> None:
        ordered = sorted(cards, key=lambda c: c.saved_at, reverse=True)
        payload = {
            "version": 1,
            "updated_at": _now_iso(),
            "count": len(ordered),
            "cards": [c.to_index_entry() for c in ordered],
        }
        self.index_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def load_all_cards(self) -> List[ReadingCard]:
        """Load every Markdown card across all tier folders."""
        cards: List[ReadingCard] = []
        for tier in Tier:
            folder = self.tier_dir(tier)
            if not folder.exists():
                continue
            for md_file in sorted(folder.glob("*.md")):
                card = parse_card_markdown(md_file.read_text(encoding="utf-8"), file_path=md_file)
                card.file_path = self._relative_card_path(md_file)
                # Folder location is authoritative if the user moved the file manually.
                card.tier = tier
                cards.append(card)
        cards.sort(key=lambda c: c.saved_at, reverse=True)
        return cards

    def rebuild_index(self) -> int:
        """Scan all tier directories, sync folder tiers if needed, and rewrite index.json."""
        cards = self.load_all_cards()
        for card in cards:
            assert card.file_path is not None
            disk_path = self._resolve_card_path(card.file_path)
            raw_on_disk = parse_card_markdown(disk_path.read_text(encoding="utf-8"), file_path=disk_path)
            if raw_on_disk.tier != card.tier:
                card.updated_at = _now_iso()
                self._write_card_file(card, disk_path)
        self._save_index(cards)
        return len(cards)

    def find_by_url(self, url: str) -> Optional[ReadingCard]:
        """Find an existing card matching the normalized URL."""
        normalized, _ = normalize_url(url)
        for card in self.load_all_cards():
            if card.normalized_url == normalized:
                return card
        return None

    def get_card(self, card_id: str) -> ReadingCard:
        """Look up a card by exact ID or unique prefix."""
        query = card_id.strip()
        if not query:
            raise CardNotFoundError("Card ID cannot be empty.")
        cards = self.load_all_cards()
        for card in cards:
            if card.card_id == query:
                return card
        matches = [c for c in cards if c.card_id.startswith(query)]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            ids = ", ".join(c.card_id for c in matches[:5])
            raise CardNotFoundError(f"Ambiguous card ID prefix '{query}': matches {ids}")
        raise CardNotFoundError(f"Card not found: '{query}'")

    def create_card(
        self,
        fetch_result: FetchResult,
        tier: str | Tier = Tier.INBOX,
        tags: Optional[Iterable[str]] = None,
        notes: str = "",
        title_override: Optional[str] = None,
        on_duplicate: str = "error",
    ) -> ReadingCard:
        """Create and persist a new reading card, handling duplicates according to policy."""
        resolved_tier = parse_tier(tier)
        existing = self.find_by_url(fetch_result.normalized_url)
        now = _now_iso()

        merged_tags = _normalize_tags(list(fetch_result.keywords) + list(tags or []))

        if existing is not None:
            if on_duplicate == "skip":
                return existing
            if on_duplicate != "update":
                raise DuplicateCardError(existing)

            existing.title = (title_override or fetch_result.title).strip()
            existing.summary = fetch_result.summary
            existing.author = fetch_result.author or existing.author
            existing.published_at = fetch_result.published_at or existing.published_at
            existing.excerpt = fetch_result.content
            existing.word_count = fetch_result.word_count
            existing.reading_minutes = fetch_result.reading_minutes
            existing.tags = _normalize_tags(existing.tags + merged_tags)
            if notes.strip():
                existing.notes = (
                    f"{existing.notes.strip()}\n\n{notes.strip()}".strip()
                    if existing.notes.strip()
                    else notes.strip()
                )
            existing.updated_at = now

            assert existing.file_path is not None
            current_path = self._resolve_card_path(existing.file_path)
            if existing.tier != resolved_tier:
                existing.tier = resolved_tier
                new_path = self.tier_dir(resolved_tier) / current_path.name
                self._write_card_file(existing, new_path)
                if current_path != new_path and current_path.exists():
                    current_path.unlink()
            else:
                self._write_card_file(existing, current_path)

            self._save_index(self.load_all_cards())
            return existing

        card_id = _make_card_id(fetch_result.normalized_url, now)
        title = (title_override or fetch_result.title).strip()
        card = ReadingCard(
            card_id=card_id,
            title=title,
            url=fetch_result.url,
            normalized_url=fetch_result.normalized_url,
            domain=fetch_result.domain,
            tier=resolved_tier,
            saved_at=now,
            updated_at=now,
            summary=fetch_result.summary,
            author=fetch_result.author,
            published_at=fetch_result.published_at,
            tags=merged_tags,
            notes=notes.strip(),
            excerpt=fetch_result.content,
            word_count=fetch_result.word_count,
            reading_minutes=fetch_result.reading_minutes,
        )

        filename = self._card_filename(card.card_id, card.title)
        target_path = self.tier_dir(resolved_tier) / filename
        self._write_card_file(card, target_path)
        self._save_index(self.load_all_cards())
        return card

    def set_tier(self, card_id: str, new_tier: str | Tier) -> ReadingCard:
        """Move a card to a new shelf tier and relocate its Markdown file."""
        target_tier = parse_tier(new_tier)
        card = self.get_card(card_id)
        if card.tier == target_tier:
            return card

        assert card.file_path is not None
        old_path = self._resolve_card_path(card.file_path)
        new_path = self.tier_dir(target_tier) / old_path.name

        card.tier = target_tier
        card.updated_at = _now_iso()
        self._write_card_file(card, new_path)
        if old_path != new_path and old_path.exists():
            old_path.unlink()

        self._save_index(self.load_all_cards())
        return card

    def update_tags(
        self,
        card_id: str,
        add: Optional[Iterable[str]] = None,
        remove: Optional[Iterable[str]] = None,
    ) -> ReadingCard:
        """Add or remove tags on an existing card."""
        card = self.get_card(card_id)
        to_remove = set(_normalize_tags(remove or []))
        updated = [t for t in card.tags if t not in to_remove]
        updated = _normalize_tags(updated + list(add or []))

        card.tags = updated
        card.updated_at = _now_iso()
        assert card.file_path is not None
        self._write_card_file(card, self._resolve_card_path(card.file_path))
        self._save_index(self.load_all_cards())
        return card

    def update_notes(self, card_id: str, text: str, append: bool = True) -> ReadingCard:
        """Append to or replace a card's reading notes."""
        card = self.get_card(card_id)
        cleaned = text.strip()
        if append and card.notes.strip():
            card.notes = f"{card.notes.strip()}\n\n{cleaned}" if cleaned else card.notes.strip()
        else:
            card.notes = cleaned

        card.updated_at = _now_iso()
        assert card.file_path is not None
        self._write_card_file(card, self._resolve_card_path(card.file_path))
        self._save_index(self.load_all_cards())
        return card

    def list_cards(
        self,
        tier: Optional[str | Tier] = None,
        tag: Optional[str] = None,
        domain: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> List[ReadingCard]:
        """List cards with optional tier, tag, and domain filters."""
        cards = self.load_all_cards()
        if tier is not None:
            resolved_tier = parse_tier(tier)
            cards = [c for c in cards if c.tier == resolved_tier]
        if tag:
            target_tag = _normalize_tags([tag])
            if target_tag:
                cards = [c for c in cards if target_tag[0] in c.tags]
        if domain:
            dom = domain.strip().lower()
            cards = [c for c in cards if dom in c.domain.lower()]
        if limit is not None and limit >= 0:
            cards = cards[:limit]
        return cards

    def stats(self) -> Dict[str, object]:
        """Compute summary statistics for the library."""
        cards = self.load_all_cards()
        tier_counts = {t.value: 0 for t in Tier}
        tag_counter: Counter[str] = Counter()
        domain_counter: Counter[str] = Counter()
        total_words = 0
        total_minutes = 0

        for card in cards:
            tier_counts[card.tier.value] += 1
            tag_counter.update(card.tags)
            domain_counter[card.domain] += 1
            total_words += card.word_count
            total_minutes += card.reading_minutes

        return {
            "total_cards": len(cards),
            "by_tier": tier_counts,
            "total_words": total_words,
            "total_reading_minutes": total_minutes,
            "top_tags": tag_counter.most_common(10),
            "top_domains": domain_counter.most_common(10),
        }
