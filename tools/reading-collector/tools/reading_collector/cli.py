"""Command-line interface for the local reading collector."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Iterable, List, Optional, Sequence

from .card_store import CardNotFoundError, CardStore, CardStoreError, DuplicateCardError, render_card_markdown
from .fetcher import ContentFetcher, DEFAULT_TIMEOUT_SECONDS, FetchError
from .models import TIER_LABELS_ZH, ReadingCard, Tier, parse_tier
from .search import SearchQuery, search_cards


def _split_tags(raw_tags: Optional[Iterable[str]]) -> List[str]:
    result: List[str] = []
    for item in raw_tags or []:
        for part in item.split(","):
            cleaned = part.strip()
            if cleaned:
                result.append(cleaned)
    return result


def _format_card_row(card: ReadingCard) -> str:
    zh_label = TIER_LABELS_ZH[card.tier]
    tags_str = f" [{', '.join(card.tags)}]" if card.tags else ""
    return (
        f"{card.card_id}  [{card.tier.value}/{zh_label}]  "
        f"{card.title} ({card.domain}, ~{card.reading_minutes}m){tags_str}"
    )


def _print_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--root",
        default=argparse.SUPPRESS,
        help="Library directory path (defaults to $READING_LIBRARY_DIR or ./reading-library)",
    )
    shared.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Emit machine-readable JSON output",
    )

    parser = argparse.ArgumentParser(
        prog="reading-collector",
        parents=[shared],
        description="Save URLs as tiered Markdown reading cards and search them locally.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # add
    p_add = subparsers.add_parser("add", parents=[shared], help="Fetch a URL and save it as a card")
    p_add.add_argument("url", help="HTTP(S) URL of the article or page")
    p_add.add_argument("--tier", default="inbox", help="Target tier: inbox/read/featured/archive (or 待读/已读/精选/归档)")
    p_add.add_argument("--tag", action="append", default=[], help="Tag(s) to attach (repeatable or comma-separated)")
    p_add.add_argument("--note", default="", help="Initial reading note")
    p_add.add_argument("--title", default=None, help="Override extracted title")
    p_add.add_argument("--html-file", default=None, help="Read HTML from a local file instead of fetching over HTTP")
    p_add.add_argument("--text-file", default=None, help="Read Markdown/text from a local file instead of fetching over HTTP")
    p_add.add_argument("--update", action="store_true", help="Update existing card if URL is already saved")
    p_add.add_argument("--skip-existing", action="store_true", help="Return existing card instead of failing on duplicate URL")
    p_add.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS, help="HTTP timeout in seconds")

    # batch-add
    p_batch = subparsers.add_parser("batch-add", parents=[shared], help="Import multiple URLs from a text file")
    p_batch.add_argument("file", help="Path to a text file with one URL per line (# comments allowed)")
    p_batch.add_argument("--tier", default="inbox", help="Target tier for imported cards")
    p_batch.add_argument("--tag", action="append", default=[], help="Tag(s) to apply to all imported cards")
    p_batch.add_argument("--update", action="store_true", help="Update existing cards instead of skipping duplicates")
    p_batch.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS, help="HTTP timeout in seconds")

    # list
    p_list = subparsers.add_parser("list", parents=[shared], help="List saved cards")
    p_list.add_argument("--tier", default=None, help="Filter by tier")
    p_list.add_argument("--tag", default=None, help="Filter by tag")
    p_list.add_argument("--domain", default=None, help="Filter by domain substring")
    p_list.add_argument("--limit", type=int, default=None, help="Maximum number of cards to display")

    # show
    p_show = subparsers.add_parser("show", parents=[shared], help="Display a single card")
    p_show.add_argument("card_id", help="Full card ID or unique prefix")
    p_show.add_argument("--raw", action="store_true", help="Print the raw Markdown file content")

    # search
    p_search = subparsers.add_parser("search", parents=[shared], help="Search cards by keywords and filters")
    p_search.add_argument("query", nargs="*", help="Search terms (supports quoted phrases)")
    p_search.add_argument("--tier", action="append", default=[], help="Filter by tier (repeatable)")
    p_search.add_argument("--tag", action="append", default=[], help="Filter by tag (repeatable)")
    p_search.add_argument("--domain", default=None, help="Filter by domain substring")
    p_search.add_argument("--author", default=None, help="Filter by author substring")
    p_search.add_argument("--since", default=None, help="Only cards saved on or after YYYY-MM-DD")
    p_search.add_argument("--until", default=None, help="Only cards saved on or before YYYY-MM-DD")
    p_search.add_argument("--exclude-archive", action="store_true", help="Exclude cards in the archive tier")
    p_search.add_argument("--any", dest="match_any", action="store_true", help="Match any query term instead of all")
    p_search.add_argument("--limit", type=int, default=None, help="Maximum number of search results")

    # tier
    p_tier = subparsers.add_parser("tier", parents=[shared], help="Move a card to another tier")
    p_tier.add_argument("card_id", help="Full card ID or unique prefix")
    p_tier.add_argument("new_tier", help="Target tier: inbox/read/featured/archive (or 待读/已读/精选/归档)")

    # tag
    p_tag = subparsers.add_parser("tag", parents=[shared], help="Add or remove tags on a card")
    p_tag.add_argument("card_id", help="Full card ID or unique prefix")
    p_tag.add_argument("--add", action="append", default=[], help="Tag(s) to add")
    p_tag.add_argument("--remove", action="append", default=[], help="Tag(s) to remove")

    # note
    p_note = subparsers.add_parser("note", parents=[shared], help="Append or replace reading notes on a card")
    p_note.add_argument("card_id", help="Full card ID or unique prefix")
    p_note.add_argument("text", help="Note text")
    p_note.add_argument("--replace", action="store_true", help="Replace existing notes instead of appending")

    # stats
    subparsers.add_parser("stats", parents=[shared], help="Show library statistics")

    # rebuild-index
    subparsers.add_parser("rebuild-index", parents=[shared], help="Rebuild index.json from Markdown files")

    return parser


def _resolve_root(args: argparse.Namespace) -> Path:
    raw = getattr(args, "root", None) or os.environ.get("READING_LIBRARY_DIR") or "./reading-library"
    return Path(raw)


def _cmd_add(args: argparse.Namespace, store: CardStore, as_json: bool) -> int:
    if args.html_file and args.text_file:
        print("Error: use only one of --html-file or --text-file.", file=sys.stderr)
        return 2

    fetcher = ContentFetcher(timeout=args.timeout)
    if args.html_file:
        html_text = Path(args.html_file).read_text(encoding="utf-8")
        result = fetcher.from_html(args.url, html_text)
    elif args.text_file:
        plain_text = Path(args.text_file).read_text(encoding="utf-8")
        result = fetcher.from_text(args.url, plain_text, title=args.title)
    else:
        result = fetcher.fetch(args.url)

    policy = "update" if args.update else ("skip" if args.skip_existing else "error")
    card = store.create_card(
        result,
        tier=args.tier,
        tags=_split_tags(args.tag),
        notes=args.note,
        title_override=args.title,
        on_duplicate=policy,
    )

    if as_json:
        _print_json(card.to_dict())
    else:
        print(f"Saved: {_format_card_row(card)}")
        print(f"File:  {card.file_path}")
    return 0


def _cmd_batch_add(args: argparse.Namespace, store: CardStore, as_json: bool) -> int:
    source_path = Path(args.file)
    if not source_path.exists():
        print(f"Error: URL list file not found: {source_path}", file=sys.stderr)
        return 1

    urls = [
        line.strip()
        for line in source_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    fetcher = ContentFetcher(timeout=args.timeout)
    tags = _split_tags(args.tag)
    policy = "update" if args.update else "error"

    saved: List[dict] = []
    skipped: List[dict] = []
    failed: List[dict] = []

    for url in urls:
        try:
            existing = store.find_by_url(url)
            if existing is not None and not args.update:
                skipped.append({"url": url, "id": existing.card_id, "reason": "duplicate"})
                continue
            result = fetcher.fetch(url)
            card = store.create_card(result, tier=args.tier, tags=tags, on_duplicate=policy)
            saved.append({"url": url, "id": card.card_id, "title": card.title, "tier": card.tier.value})
        except (FetchError, CardStoreError, ValueError) as exc:
            failed.append({"url": url, "error": str(exc)})

    report = {
        "total": len(urls),
        "saved": saved,
        "skipped": skipped,
        "failed": failed,
    }
    if as_json:
        _print_json(report)
    else:
        print(f"Batch import complete: {len(saved)} saved, {len(skipped)} skipped, {len(failed)} failed.")
        for item in failed:
            print(f"  FAILED {item['url']}: {item['error']}", file=sys.stderr)
    return 0 if not failed else 1


def _cmd_list(args: argparse.Namespace, store: CardStore, as_json: bool) -> int:
    cards = store.list_cards(
        tier=args.tier,
        tag=args.tag,
        domain=args.domain,
        limit=args.limit,
    )
    if as_json:
        _print_json([c.to_index_entry() for c in cards])
    else:
        if not cards:
            print("No cards found.")
        for card in cards:
            print(_format_card_row(card))
    return 0


def _cmd_show(args: argparse.Namespace, store: CardStore, as_json: bool) -> int:
    card = store.get_card(args.card_id)
    if as_json:
        _print_json(card.to_dict())
        return 0
    if args.raw:
        print(render_card_markdown(card), end="")
        return 0

    zh_label = TIER_LABELS_ZH[card.tier]
    print(f"ID:      {card.card_id}")
    print(f"Title:   {card.title}")
    print(f"URL:     {card.url}")
    print(f"Tier:    {card.tier.value} ({zh_label})")
    if card.author:
        print(f"Author:  {card.author}")
    if card.tags:
        print(f"Tags:    {', '.join(card.tags)}")
    print(f"Saved:   {card.saved_at}")
    print(f"Length:  {card.word_count} words/chars (~{card.reading_minutes} min)")
    print(f"File:    {card.file_path}")
    if card.summary:
        print(f"\nSummary:\n{card.summary}")
    if card.notes:
        print(f"\nNotes:\n{card.notes}")
    return 0


def _cmd_search(args: argparse.Namespace, store: CardStore, as_json: bool) -> int:
    tiers = [parse_tier(t) for t in args.tier]
    query = SearchQuery(
        text=" ".join(args.query).strip(),
        tiers=tiers,
        tags=_split_tags(args.tag),
        domain=args.domain,
        author=args.author,
        since=args.since,
        until=args.until,
        exclude_archive=args.exclude_archive,
        match_any=args.match_any,
        limit=args.limit,
    )
    hits = search_cards(store.load_all_cards(), query)
    if as_json:
        _print_json([h.to_dict() for h in hits])
    else:
        if not hits:
            print("No matching cards.")
            return 0
        for hit in hits:
            print(f"[{hit.score:.1f}] {_format_card_row(hit.card)}")
            if hit.snippet:
                print(f"      {hit.snippet}")
    return 0


def _cmd_tier(args: argparse.Namespace, store: CardStore, as_json: bool) -> int:
    card = store.set_tier(args.card_id, args.new_tier)
    if as_json:
        _print_json(card.to_index_entry())
    else:
        print(f"Moved: {_format_card_row(card)}")
        print(f"File:  {card.file_path}")
    return 0


def _cmd_tag(args: argparse.Namespace, store: CardStore, as_json: bool) -> int:
    card = store.update_tags(
        args.card_id,
        add=_split_tags(args.add),
        remove=_split_tags(args.remove),
    )
    if as_json:
        _print_json(card.to_index_entry())
    else:
        print(f"Updated tags: {_format_card_row(card)}")
    return 0


def _cmd_note(args: argparse.Namespace, store: CardStore, as_json: bool) -> int:
    card = store.update_notes(args.card_id, args.text, append=not args.replace)
    if as_json:
        _print_json(card.to_dict())
    else:
        print(f"Updated notes on {card.card_id} ({card.title}).")
    return 0


def _cmd_stats(store: CardStore, as_json: bool) -> int:
    data = store.stats()
    if as_json:
        _print_json(data)
        return 0
    print(f"Total cards:     {data['total_cards']}")
    print(f"Reading minutes: {data['total_reading_minutes']}")
    by_tier = data["by_tier"]
    assert isinstance(by_tier, dict)
    print("By tier:")
    for tier in Tier:
        print(f"  - {tier.value} ({TIER_LABELS_ZH[tier]}): {by_tier[tier.value]}")
    top_tags = data["top_tags"]
    if top_tags:
        formatted = ", ".join(f"{tag} ({count})" for tag, count in top_tags)
        print(f"Top tags:        {formatted}")
    top_domains = data["top_domains"]
    if top_domains:
        formatted = ", ".join(f"{dom} ({count})" for dom, count in top_domains)
        print(f"Top domains:     {formatted}")
    return 0


def _cmd_rebuild_index(store: CardStore, as_json: bool) -> int:
    count = store.rebuild_index()
    if as_json:
        _print_json({"indexed_cards": count, "index_path": str(store.index_path)})
    else:
        print(f"Rebuilt index with {count} card(s) at {store.index_path}.")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point for the reading-collector CLI."""
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = bool(getattr(args, "json", False))
    store = CardStore(_resolve_root(args))

    try:
        if args.command == "add":
            return _cmd_add(args, store, as_json)
        if args.command == "batch-add":
            return _cmd_batch_add(args, store, as_json)
        if args.command == "list":
            return _cmd_list(args, store, as_json)
        if args.command == "show":
            return _cmd_show(args, store, as_json)
        if args.command == "search":
            return _cmd_search(args, store, as_json)
        if args.command == "tier":
            return _cmd_tier(args, store, as_json)
        if args.command == "tag":
            return _cmd_tag(args, store, as_json)
        if args.command == "note":
            return _cmd_note(args, store, as_json)
        if args.command == "stats":
            return _cmd_stats(store, as_json)
        if args.command == "rebuild-index":
            return _cmd_rebuild_index(store, as_json)
    except (FetchError, DuplicateCardError, CardNotFoundError, CardStoreError, ValueError, OSError) as exc:
        if as_json:
            _print_json({"error": str(exc)})
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
