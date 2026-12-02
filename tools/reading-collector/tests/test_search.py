"""Tests for full-text search, relevance ranking, and metadata filtering."""

from __future__ import annotations

import unittest

from tools.reading_collector.models import ReadingCard, Tier
from tools.reading_collector.search import SearchQuery, search_cards, tokenize_query


def _sample_cards() -> list[ReadingCard]:
    return [
        ReadingCard(
            card_id="20261110-11111111",
            title="Local-First Reading Workflows",
            url="https://example.com/local-first-reading",
            normalized_url="https://example.com/local-first-reading",
            domain="example.com",
            tier=Tier.FEATURED,
            saved_at="2026-11-10T09:00:00+08:00",
            updated_at="2026-11-10T09:00:00+08:00",
            summary="How to organize reading cards with plain Markdown and simple search.",
            author="Alex Lin",
            tags=["local-first", "reading"],
            notes="Great framing for card tiers.",
            excerpt="A local-first reading workflow stores every note on your own disk.",
        ),
        ReadingCard(
            card_id="20261120-22222222",
            title="笔记系统里的卡片分档实践",
            url="https://notes.example.org/card-tiers",
            normalized_url="https://notes.example.org/card-tiers",
            domain="notes.example.org",
            tier=Tier.READ,
            saved_at="2026-11-20T14:00:00+08:00",
            updated_at="2026-11-20T14:00:00+08:00",
            summary="把文章按待读、已读、精选和归档四档管理，检索更快。",
            author="林川",
            tags=["知识管理", "分档"],
            notes="可以和全文搜索配合。",
            excerpt="如果所有收藏都堆在一个文件夹里，几个月后就很难找到重点。",
        ),
        ReadingCard(
            card_id="20261005-33333333",
            title="Old Bookmark Dump",
            url="https://archive.example.net/old-links",
            normalized_url="https://archive.example.net/old-links",
            domain="archive.example.net",
            tier=Tier.ARCHIVE,
            saved_at="2026-10-05T08:00:00+08:00",
            updated_at="2026-10-05T08:00:00+08:00",
            summary="Archived list mentioning reading tools briefly.",
            author="Sam Wu",
            tags=["legacy"],
            notes="",
            excerpt="Contains a passing reference to local-first reading tools.",
        ),
    ]


class TestSearch(unittest.TestCase):
    def test_tokenize_respects_quoted_phrases(self) -> None:
        self.assertEqual(
            tokenize_query('"local-first reading"   markdown  "plain text"'),
            ["local-first reading", "markdown", "plain text"],
        )

    def test_title_match_outranks_body_only_match(self) -> None:
        cards = _sample_cards()
        hits = search_cards(cards, SearchQuery(text="reading"))
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[0].card.card_id, "20261110-11111111")
        self.assertIn("title", hits[0].matched_fields)
        self.assertGreater(hits[0].score, hits[1].score)

    def test_cjk_search_and_snippet(self) -> None:
        cards = _sample_cards()
        hits = search_cards(cards, SearchQuery(text="分档 检索"))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].card.card_id, "20261120-22222222")
        self.assertIn("title", hits[0].matched_fields)
        self.assertIn("summary", hits[0].matched_fields)
        self.assertIn("检索", hits[0].snippet)

    def test_match_any_vs_match_all(self) -> None:
        cards = _sample_cards()
        strict_hits = search_cards(cards, SearchQuery(text="分档 markdown"))
        self.assertEqual(strict_hits, [])

        any_hits = search_cards(cards, SearchQuery(text="分档 markdown", match_any=True))
        self.assertEqual(len(any_hits), 2)

    def test_filters_tier_tag_domain_author_date_and_archive(self) -> None:
        cards = _sample_cards()

        no_archive = search_cards(cards, SearchQuery(text="reading", exclude_archive=True))
        self.assertEqual([h.card.card_id for h in no_archive], ["20261110-11111111"])

        by_tier_and_tag = search_cards(
            cards,
            SearchQuery(tiers=[Tier.READ], tags=["分档"]),
        )
        self.assertEqual([h.card.card_id for h in by_tier_and_tag], ["20261120-22222222"])

        by_date = search_cards(
            cards,
            SearchQuery(since="2026-11-01", until="2026-11-15"),
        )
        self.assertEqual([h.card.card_id for h in by_date], ["20261110-11111111"])

        by_author_and_domain = search_cards(
            cards,
            SearchQuery(author="林川", domain="example.org"),
        )
        self.assertEqual([h.card.card_id for h in by_author_and_domain], ["20261120-22222222"])

    def test_limit_caps_results(self) -> None:
        cards = _sample_cards()
        hits = search_cards(cards, SearchQuery(limit=2))
        self.assertEqual(len(hits), 2)


if __name__ == "__main__":
    unittest.main()
