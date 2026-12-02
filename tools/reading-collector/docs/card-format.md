# Reading Card Format and Tier Specification

Every saved link is stored as a standalone UTF-8 Markdown file with YAML frontmatter. You can edit cards directly in any text editor or Markdown tool, and rebuild `index.json` at any time.

## Directory Layout

```text
~/your-space/reading/
├── index.json
└── cards/
    ├── inbox/       # 待读: newly saved links awaiting triage
    ├── read/        # 已读: read items kept for reference
    ├── featured/    # 精选: high-value evergreen references
    └── archive/     # 归档: low-priority or long-term archived items
```

## Tier Names and Aliases

| Canonical Tier | Folder | Chinese Alias | Other Accepted CLI Aliases |
| --- | --- | --- | --- |
| `inbox` | `cards/inbox/` | `待读` / `收件箱` | `unread`, `todo` |
| `read` | `cards/read/` | `已读` / `常规` | `done`, `normal` |
| `featured` | `cards/featured/` | `精选` / `精华` | `star`, `starred`, `highlight` |
| `archive` | `cards/archive/` | `归档` / `冷存` | `archived`, `cold` |

If you move a `.md` file between tier folders manually in your file manager, run `rebuild-index` to synchronize the frontmatter `tier` field and `index.json`.

## Card Schema

```markdown
---
id: "20261201-8f3a91c2"
title: "Designing Local-First Knowledge Tools"
url: "https://example.com/articles/local-first-tools"
normalized_url: "https://example.com/articles/local-first-tools"
domain: "example.com"
tier: "featured"
author: "Alex Lin"
published_at: "2026-11-10"
saved_at: "2026-12-01T10:30:00+08:00"
updated_at: "2026-12-01T11:15:00+08:00"
word_count: 640
reading_minutes: 3
summary: "A practical look at storing personal reading notes as plain Markdown files."
tags:
  - "local-first"
  - "reading"
---

# Designing Local-First Knowledge Tools

> Source: https://example.com/articles/local-first-tools

## Summary

A practical look at storing personal reading notes as plain Markdown files.

## Notes

Useful section on keeping folder structure human-readable.

## Excerpt

Extracted article text in clean Markdown...
```

## URL Normalization and Deduplication

Before saving a link, `reading_collector` normalizes the URL:

1. Validates that the scheme is `http` or `https`.
2. Lowercases the scheme and hostname, and removes default ports (`:80`, `:443`).
3. Strips URL fragments (`#section`) and trailing slashes on non-root paths.
4. Drops common tracking query parameters (`utm_*`, `fbclid`, `gclid`, `mc_cid`, `mc_eid`, `spm`, `from`, `isappinstalled`, `igshid`, `si`) and sorts remaining parameters.

Two links that resolve to the same `normalized_url` are treated as the same item. By default `add` rejects duplicates so you do not create redundant cards; pass `--skip-existing` to return the existing card or `--update` to refresh its extracted content.
