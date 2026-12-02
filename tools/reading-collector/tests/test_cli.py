"""End-to-end tests for the reading_collector CLI."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from tools.reading_collector.cli import main
from tools.reading_collector.models import FetchResult


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class TestCLI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.lib_dir = self.tmp_path / "library"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_full_workflow_add_tier_tag_note_search_stats(self) -> None:
        html_file = self.tmp_path / "sample.html"
        html_file.write_text(
            """<html><head>
            <title>Reading Systems That Scale</title>
            <meta name="author" content="Alex Lin" />
            <meta name="description" content="Practical guide to personal reading cards." />
            </head><body><article>
            <p>Organize reading cards by inbox, read, featured, and archive.</p>
            </article></body></html>""",
            encoding="utf-8",
        )

        # 1. Add card from local HTML file
        code, stdout, stderr = _run_cli([
            "--root", str(self.lib_dir),
            "add", "https://example.com/reading-systems",
            "--html-file", str(html_file),
            "--tag", "reading,workflow",
            "--note", "Initial note.",
            "--json",
        ])
        self.assertEqual(code, 0, msg=stderr)
        added = json.loads(stdout)
        card_id = added["id"]
        self.assertEqual(added["tier"], "inbox")
        self.assertEqual(added["tags"], ["reading", "workflow"])

        # 2. Duplicate add fails by default, succeeds with --skip-existing
        code_dup, _, err_dup = _run_cli([
            "--root", str(self.lib_dir),
            "add", "https://example.com/reading-systems/",
            "--html-file", str(html_file),
        ])
        self.assertEqual(code_dup, 1)
        self.assertIn("already saved", err_dup)

        code_skip, out_skip, _ = _run_cli([
            "--root", str(self.lib_dir),
            "add", "https://example.com/reading-systems/",
            "--html-file", str(html_file),
            "--skip-existing",
            "--json",
        ])
        self.assertEqual(code_skip, 0)
        self.assertEqual(json.loads(out_skip)["id"], card_id)

        # 3. Promote tier using Chinese alias
        code_tier, out_tier, _ = _run_cli([
            "--root", str(self.lib_dir),
            "tier", card_id, "精选",
            "--json",
        ])
        self.assertEqual(code_tier, 0)
        moved = json.loads(out_tier)
        self.assertEqual(moved["tier"], "featured")
        self.assertTrue(moved["file_path"].startswith("cards/featured/"))

        # 4. Update tags and append note
        code_tag, out_tag, _ = _run_cli([
            "--root", str(self.lib_dir),
            "tag", card_id,
            "--add", "evergreen",
            "--remove", "workflow",
            "--json",
        ])
        self.assertEqual(code_tag, 0)
        self.assertEqual(json.loads(out_tag)["tags"], ["reading", "evergreen"])

        code_note, out_note, _ = _run_cli([
            "--root", str(self.lib_dir),
            "note", card_id, "Second note after reading.",
            "--json",
        ])
        self.assertEqual(code_note, 0)
        self.assertIn("Initial note.", json.loads(out_note)["notes"])
        self.assertIn("Second note after reading.", json.loads(out_note)["notes"])

        # 5. Show and search
        code_show, out_show, _ = _run_cli(["--root", str(self.lib_dir), "show", card_id[:10]])
        self.assertEqual(code_show, 0)
        self.assertIn("Reading Systems That Scale", out_show)
        self.assertIn("featured (精选)", out_show)

        code_search, out_search, _ = _run_cli([
            "--root", str(self.lib_dir),
            "search", "reading", "cards",
            "--tier", "精选",
            "--tag", "evergreen",
            "--json",
        ])
        self.assertEqual(code_search, 0)
        hits = json.loads(out_search)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["id"], card_id)

        # 6. Stats & rebuild-index
        code_stats, out_stats, _ = _run_cli(["--root", str(self.lib_dir), "stats", "--json"])
        self.assertEqual(code_stats, 0)
        stats = json.loads(out_stats)
        self.assertEqual(stats["total_cards"], 1)
        self.assertEqual(stats["by_tier"]["featured"], 1)

        code_rebuild, out_rebuild, _ = _run_cli([
            "--root", str(self.lib_dir),
            "rebuild-index",
            "--json",
        ])
        self.assertEqual(code_rebuild, 0)
        self.assertEqual(json.loads(out_rebuild)["indexed_cards"], 1)

    def test_batch_add_imports_and_skips_duplicates(self) -> None:
        url_file = self.tmp_path / "urls.txt"
        url_file.write_text(
            "# Sample list\nhttps://example.com/one\nhttps://example.com/two\nhttps://example.com/one\n",
            encoding="utf-8",
        )

        def _fake_fetch(self_fetcher: object, url: str) -> FetchResult:
            slug = url.rsplit("/", 1)[-1]
            return FetchResult(
                url=url,
                normalized_url=url,
                domain="example.com",
                title=f"Article {slug}",
                content=f"Body for {slug}.",
                summary=f"Summary for {slug}.",
                word_count=10,
                reading_minutes=1,
            )

        with mock.patch("tools.reading_collector.cli.ContentFetcher.fetch", autospec=True, side_effect=_fake_fetch):
            code, stdout, stderr = _run_cli([
                "--root", str(self.lib_dir),
                "batch-add", str(url_file),
                "--tier", "read",
                "--tag", "batch",
                "--json",
            ])

        self.assertEqual(code, 0, msg=stderr)
        report = json.loads(stdout)
        self.assertEqual(report["total"], 3)
        self.assertEqual(len(report["saved"]), 2)
        self.assertEqual(len(report["skipped"]), 1)
        self.assertEqual(len(report["failed"]), 0)

        code_list, out_list, _ = _run_cli(["list", "--root", str(self.lib_dir), "--tier", "已读", "--json"])
        self.assertEqual(code_list, 0)
        self.assertEqual(len(json.loads(out_list)), 2)

        # Also verify --root works when passed before the subcommand
        code_stats, out_stats, _ = _run_cli(["--root", str(self.lib_dir), "stats", "--json"])
        self.assertEqual(code_stats, 0)
        self.assertEqual(json.loads(out_stats)["total_cards"], 2)


if __name__ == "__main__":
    unittest.main()
