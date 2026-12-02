# Usage Examples

All examples below use `~/your-space/reading` as the local library path. You can omit `--root` if you set `READING_LIBRARY_DIR`.

## Save a Link

```bash
python3 -m tools.reading_collector add "https://example.com/articles/local-first" \
  --root ~/your-space/reading \
  --tag architecture,reading \
  --note "Check the section on offline indexing."
```

Save an already-downloaded HTML file without making a network request:

```bash
python3 -m tools.reading_collector add "https://example.com/articles/offline-note" \
  --root ~/your-space/reading \
  --html-file ./saved-page.html \
  --tier read
```

## Batch Import URLs

Create a plain text file `urls.txt` (lines starting with `#` are ignored):

```text
# Weekend reading list
https://example.com/articles/plain-text-notes
https://example.org/guides/search-ranking
```

Import the list into `inbox`:

```bash
python3 -m tools.reading_collector batch-add ./urls.txt \
  --root ~/your-space/reading \
  --tag weekend
```

## Move Cards Between Tiers

Promote a card from `inbox` to `featured` (English or Chinese tier names both work):

```bash
python3 -m tools.reading_collector tier 20261201-8f3a91c2 featured --root ~/your-space/reading
python3 -m tools.reading_collector tier 20261201-8f3a91c2 精选 --root ~/your-space/reading
```

Move an older card to `archive`:

```bash
python3 -m tools.reading_collector tier 20261201-8f3a91c2 archive --root ~/your-space/reading
```

## Search and Filter

Search by keywords across title, tags, summary, notes, author, domain, and excerpt:

```bash
python3 -m tools.reading_collector search "local first" indexing --root ~/your-space/reading
```

Search within specific tiers and tags, excluding archived cards:

```bash
python3 -m tools.reading_collector search 索引 \
  --root ~/your-space/reading \
  --tier featured \
  --tag reading \
  --exclude-archive
```

Output JSON for downstream scripts:

```bash
python3 -m tools.reading_collector search architecture --root ~/your-space/reading --json
```

## Manage Tags, Notes, and Index

```bash
python3 -m tools.reading_collector tag 20261201-8f3a91c2 --add evergreen --remove weekend --root ~/your-space/reading
python3 -m tools.reading_collector note 20261201-8f3a91c2 "Key takeaway: store Markdown as source of truth." --root ~/your-space/reading
python3 -m tools.reading_collector stats --root ~/your-space/reading
python3 -m tools.reading_collector rebuild-index --root ~/your-space/reading
```

## Python API Example

```python
from tools.reading_collector import CardStore, ContentFetcher, SearchQuery, Tier, search_cards

fetcher = ContentFetcher()
result = fetcher.from_html(
    "https://example.com/articles/plain-text",
    "<html><head><title>Plain Text Notes</title></head><body><article><p>Markdown stays readable for decades.</p></article></body></html>",
)

store = CardStore("~/your-space/reading")
card = store.create_card(result, tier=Tier.INBOX, tags=["notes", "markdown"])
store.set_tier(card.card_id, Tier.FEATURED)

hits = search_cards(store.load_all_cards(), SearchQuery(text="markdown", tiers=[Tier.FEATURED]))
for hit in hits:
    print(hit.score, hit.card.title, hit.snippet)
```
