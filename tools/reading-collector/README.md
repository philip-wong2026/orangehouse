# Reading Collector

[中文说明](README.zh-CN.md)

`reading_collector` is a local Python tool that turns web links into tiered Markdown reading cards you can search from the command line or edit in any text editor.

Browser bookmarks pile up quickly and lose context once a page changes or disappears. This tool downloads the article text, writes a structured Markdown file with YAML frontmatter into a tier folder on your disk, updates a local `index.json`, and supports full-text search across English and Chinese notes.

## Requirements

- Python 3.9 or newer
- Standard library only (no third-party packages required)

## Quick Start

Run every command on this page from the `tools/reading-collector` folder of the repository:

```bash
cd tools/reading-collector
```

The `example.com` address in the first command is a placeholder and fetching it fails; use a real address, or try the local file method below first. Save a URL into `~/your-space/reading` (default tier is `inbox`):

```bash
python3 -m tools.reading_collector add "https://example.com/articles/local-first" \
  --root ~/your-space/reading \
  --tag architecture,reading \
  --note "Revisit the offline indexing section."
```

If you already downloaded an HTML page or plain text file, pass `--html-file` or `--text-file` instead of fetching over HTTP:

```bash
printf '%s' '<html><head><title>Local first</title></head><body><article><h1>Local first</h1><p>Offline indexing keeps notes searchable without a network.</p></article></body></html>' > saved-page.html
python3 -m tools.reading_collector add "https://example.com/articles/local-first" \
  --root ~/your-space/reading \
  --html-file ./saved-page.html
```

List saved cards or inspect one by its ID prefix:

The ID below is an example. Use the ID that `list` prints on your machine.

```bash
python3 -m tools.reading_collector list --root ~/your-space/reading
python3 -m tools.reading_collector show 20261201-8f3a --root ~/your-space/reading
```

Move a card to another tier (both English and Chinese tier names work):

```bash
python3 -m tools.reading_collector tier 20261201-8f3a featured --root ~/your-space/reading
```

Search by keywords, quoted phrases, tier, tag, domain, author, or date range:

```bash
python3 -m tools.reading_collector search "local first" indexing \
  --root ~/your-space/reading \
  --tier featured \
  --exclude-archive
```

Every subcommand accepts `--json` for scripts and downstream tools. You can also set the `READING_LIBRARY_DIR` environment variable to avoid repeating `--root`.

## Card Tiers

Cards live in four folders under `<library>/cards/`:

| Tier | Folder | Chinese Alias | Purpose |
| --- | --- | --- | --- |
| `inbox` | `cards/inbox/` | `待读` | Newly saved links waiting to be read or sorted |
| `read` | `cards/read/` | `已读` | Finished articles kept for general reference |
| `featured` | `cards/featured/` | `精选` | High-value references you want to revisit |
| `archive` | `cards/archive/` | `归档` | Older or lower-priority items kept out of daily view |

Moving a card with `tier` relocates its `.md` file into the matching folder, updates the frontmatter `tier` field, and refreshes `index.json`. If you move files manually in Finder or another editor, run `rebuild-index` to synchronize frontmatter and `index.json`.

## Commands

- `add <url>`: fetch a URL (or read `--html-file` / `--text-file`) and create a card; strips tracking query parameters (`utm_*`, `fbclid`, `gclid`, `spm`, and similar) before checking duplicates.
- `batch-add <file>`: import one URL per line from a text file, skipping blank lines and `#` comments.
- `list`: list cards, optionally filtered by `--tier`, `--tag`, `--domain`, and `--limit`.
- `show <card_id>`: display card metadata, summary, and notes, or pass `--raw` for raw Markdown.
- `search [query...]`: rank matches across title, tags, summary, notes, author, domain, URL, and excerpt, with contextual snippets.
- `tier <card_id> <new_tier>`: move a card between `inbox`, `read`, `featured`, and `archive`.
- `tag <card_id>`: add (`--add`) or remove (`--remove`) normalized tags.
- `note <card_id> <text>`: append a note or overwrite existing notes with `--replace`.
- `stats`: print card counts by tier, total reading minutes, top tags, and top domains.
- `rebuild-index`: scan all tier folders and regenerate `index.json`.

## Repository Layout

```text
.
├── README.md
├── README.zh-CN.md
├── docs/
│   ├── card-format.md
│   └── usage-examples.md
├── tools/
│   └── reading_collector/
│       ├── __init__.py
│       ├── __main__.py
│       ├── card_store.py
│       ├── cli.py
│       ├── fetcher.py
│       ├── models.py
│       └── search.py
└── tests/
    ├── test_card_store.py
    ├── test_cli.py
    ├── test_fetcher.py
    └── test_search.py
```

See [docs/card-format.md](docs/card-format.md) for the full Markdown schema and [docs/usage-examples.md](docs/usage-examples.md) for CLI and Python API examples.

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## Boundaries

- `fetcher.py` parses static HTML, Markdown, and plain text using Python's standard library. Pages that require browser JavaScript execution or login cookies will not render directly; save those pages from your browser first and import them with `--html-file` or `--text-file`.
- Excerpts are truncated at 8,000 characters by default so individual cards stay lightweight and fast to scan.
- Markdown files under `cards/` are the source of truth. `index.json` is a generated cache that you can rebuild at any time.
