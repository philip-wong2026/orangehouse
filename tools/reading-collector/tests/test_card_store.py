"""Tests for CardStore persistence, tiering, deduplication, and index rebuilding."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from tools.reading_collector.card_store import (
    CardNotFoundError,
    CardStore,
    DuplicateCardError,
    parse_card_markdown,
    render_card_markdown,
)
from tools.reading_collector.fetcher import ContentFetcher
from tools.reading_collector.models import Tier, parse_tier


class TestCardStore(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = CardStore(self.root)
        self.fetcher = ContentFetcher()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_parse_tier_supports_english_and_chinese_aliases(self) -> None:
        self.assertEqual(parse_tier("inbox"), Tier.INBOX)
        self.assertEqual(parse_tier("待读"), Tier.INBOX)
        self.assertEqual(parse_tier("已读"), Tier.READ)
        self.assertEqual(parse_tier("精选"), Tier.FEATURED)
        self.assertEqual(parse_tier("归档"), Tier.ARCHIVE)
        with self.assertRaises(ValueError):
            parse_tier("unknown-tier")

    def test_create_card_and_roundtrip_markdown(self) -> None:
        fetched = self.fetcher.from_html(
            "https://example.com/guides/indexing",
            """
            <html><head>
              <title>Building a Local Index: "Fast" &amp; Simple</title>
              <meta name="author" content="Alex Lin" />
              <meta name="keywords" content="Search, Local First" />
            </head><body>
              <article><p>Keep cards in plain Markdown so any editor can open them.</p></article>
            </body></html>
            """,
        )
        card = self.store.create_card(
            fetched,
            tier="待读",
            tags=["reading", "search"],
            notes="Check section 2 later.",
        )

        self.assertEqual(card.tier, Tier.INBOX)
        self.assertIsNotNone(card.file_path)
        assert card.file_path is not None
        self.assertTrue(card.file_path.startswith("cards/inbox/"))
        disk_file = self.root / card.file_path
        self.assertTrue(disk_file.exists())

        parsed = parse_card_markdown(render_card_markdown(card), file_path=disk_file)
        self.assertEqual(parsed.card_id, card.card_id)
        self.assertEqual(parsed.title, card.title)
        self.assertEqual(parsed.author, "Alex Lin")
        self.assertEqual(parsed.tier, Tier.INBOX)
        self.assertEqual(parsed.tags, ["search", "local-first", "reading"])
        self.assertEqual(parsed.notes, "Check section 2 later.")
        self.assertIn("plain Markdown", parsed.excerpt)

        index_data = json.loads((self.root / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index_data["count"], 1)
        self.assertEqual(index_data["cards"][0]["id"], card.card_id)

    def test_deduplication_policies(self) -> None:
        first = self.fetcher.from_text(
            "https://example.com/essay?utm_source=newsletter",
            "# First Version\n\nOriginal content.",
        )
        card = self.store.create_card(first, tags=["essay"])

        duplicate = self.fetcher.from_text(
            "https://example.com/essay/",
            "# Updated Version\n\nRefreshed content.",
        )
        with self.assertRaises(DuplicateCardError):
            self.store.create_card(duplicate, on_duplicate="error")

        skipped = self.store.create_card(duplicate, on_duplicate="skip")
        self.assertEqual(skipped.card_id, card.card_id)
        self.assertEqual(skipped.title, "First Version")

        updated = self.store.create_card(
            duplicate,
            tier="featured",
            tags=["revised"],
            notes="Second reading note.",
            on_duplicate="update",
        )
        self.assertEqual(updated.card_id, card.card_id)
        self.assertEqual(updated.title, "Updated Version")
        self.assertEqual(updated.tier, Tier.FEATURED)
        self.assertEqual(updated.tags, ["essay", "revised"])
        self.assertIn("Second reading note.", updated.notes)
        self.assertEqual(len(self.store.load_all_cards()), 1)

    def test_set_tier_moves_file_between_folders(self) -> None:
        fetched = self.fetcher.from_text("https://example.com/a", "# Card A\n\nBody text.")
        card = self.store.create_card(fetched, tier=Tier.INBOX)
        assert card.file_path is not None
        old_path = self.root / card.file_path
        self.assertTrue(old_path.exists())

        moved = self.store.set_tier(card.card_id, "精选")
        assert moved.file_path is not None
        new_path = self.root / moved.file_path
        self.assertEqual(moved.tier, Tier.FEATURED)
        self.assertFalse(old_path.exists())
        self.assertTrue(new_path.exists())
        self.assertTrue(moved.file_path.startswith("cards/featured/"))

        reloaded = self.store.get_card(card.card_id[:12])
        self.assertEqual(reloaded.tier, Tier.FEATURED)

    def test_tags_notes_and_not_found(self) -> None:
        fetched = self.fetcher.from_text("https://example.com/b", "# Card B\n\nBody text.")
        card = self.store.create_card(fetched, tags=["alpha", "beta"])

        tagged = self.store.update_tags(card.card_id, add=["gamma", "Alpha"], remove=["beta"])
        self.assertEqual(tagged.tags, ["alpha", "gamma"])

        noted = self.store.update_notes(card.card_id, "First note.")
        noted = self.store.update_notes(card.card_id, "Second note.", append=True)
        self.assertEqual(noted.notes, "First note.\n\nSecond note.")

        replaced = self.store.update_notes(card.card_id, "Only note.", append=False)
        self.assertEqual(replaced.notes, "Only note.")

        with self.assertRaises(CardNotFoundError):
            self.store.get_card("does-not-exist")

    def test_rebuild_index_syncs_manually_moved_file(self) -> None:
        fetched = self.fetcher.from_text("https://example.com/manual", "# Manual Move\n\nContent.")
        card = self.store.create_card(fetched, tier=Tier.INBOX)
        assert card.file_path is not None
        src = self.root / card.file_path
        dst = self.root / "cards" / "archive" / src.name
        src.replace(dst)

        count = self.store.rebuild_index()
        self.assertEqual(count, 1)

        reloaded = parse_card_markdown(dst.read_text(encoding="utf-8"), file_path=dst)
        self.assertEqual(reloaded.tier, Tier.ARCHIVE)

        stats = self.store.stats()
        self.assertEqual(stats["total_cards"], 1)
        self.assertEqual(stats["by_tier"]["archive"], 1)


if __name__ == "__main__":
    unittest.main()
