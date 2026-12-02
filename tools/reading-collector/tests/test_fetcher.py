"""Tests for URL normalization, HTML extraction, and HTTP fetching."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
from unittest import mock

from tools.reading_collector.fetcher import (
    ContentFetcher,
    FetchError,
    count_words_and_minutes,
    extract_html_content,
    extract_plain_text_content,
    normalize_url,
)


SAMPLE_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <title>Fallback Title</title>
  <meta property="og:title" content="本地优先阅读卡片设计" />
  <meta property="og:description" content="介绍如何把网页文章整理为可检索的本地 Markdown 卡片。" />
  <meta name="author" content="林川" />
  <meta name="keywords" content="阅读, 知识管理, Markdown" />
  <meta property="article:published_time" content="2026-11-18" />
  <style>body { color: #222; }</style>
</head>
<body>
  <header><nav>首页 分类 归档</nav></header>
  <article>
    <h1>本地优先阅读卡片设计</h1>
    <p>把收集到的链接转成结构化卡片后，可以按待读、已读、精选和归档四档管理。</p>
    <h2>核心原则</h2>
    <ul>
      <li>纯文本保存，不绑定单一软件</li>
      <li>支持关键词和标签快速检索</li>
    </ul>
    <blockquote>好的收藏系统让旧资料容易被再次找到。</blockquote>
    <script>console.log("ignore me");</script>
  </article>
  <footer>Copyright Example</footer>
</body>
</html>
"""


LOOPBACK = ".".join(("127", "0", "0", "1"))  # this machine only


class TestNormalizeUrl(unittest.TestCase):
    def test_strips_tracking_params_fragment_and_default_port(self) -> None:
        normalized, domain = normalize_url(
            "HTTPS://Example.COM:443/articles/demo/?utm_source=feed&b=2&fbclid=xyz&a=1#top"
        )
        self.assertEqual(normalized, "https://example.com/articles/demo?a=1&b=2")
        self.assertEqual(domain, "example.com")

    def test_keeps_non_default_port(self) -> None:
        normalized, domain = normalize_url("http://example.com:8080/notes/")
        self.assertEqual(normalized, "http://example.com:8080/notes")
        self.assertEqual(domain, "example.com")

    def test_rejects_invalid_schemes_and_empty_url(self) -> None:
        with self.assertRaises(FetchError):
            normalize_url("")
        with self.assertRaises(FetchError):
            normalize_url("javascript:alert(1)")
        with self.assertRaises(FetchError):
            normalize_url("ftp://example.com/file.txt")
        with self.assertRaises(FetchError):
            normalize_url("https:///missing-host")


class TestContentExtraction(unittest.TestCase):
    def test_extract_html_metadata_and_article_body(self) -> None:
        result = extract_html_content(SAMPLE_HTML, "https://example.com/posts/cards?utm_medium=rss")
        self.assertEqual(result.title, "本地优先阅读卡片设计")
        self.assertEqual(result.author, "林川")
        self.assertEqual(result.published_at, "2026-11-18")
        self.assertEqual(result.keywords, ["阅读", "知识管理", "Markdown"])
        self.assertEqual(result.domain, "example.com")
        self.assertEqual(result.normalized_url, "https://example.com/posts/cards")
        self.assertIn("介绍如何把网页文章整理为可检索的本地 Markdown 卡片。", result.summary)
        self.assertIn("## 核心原则", result.content)
        self.assertIn("- 纯文本保存，不绑定单一软件", result.content)
        self.assertIn("> 好的收藏系统让旧资料容易被再次找到。", result.content)
        # Navigation, footer, script, and style must be excluded.
        self.assertNotIn("首页 分类 归档", result.content)
        self.assertNotIn("Copyright Example", result.content)
        self.assertNotIn("ignore me", result.content)
        self.assertNotIn("color: #222", result.content)
        self.assertGreater(result.word_count, 30)
        self.assertGreaterEqual(result.reading_minutes, 1)

    def test_extract_html_falls_back_to_body_and_auto_summary(self) -> None:
        minimal = "<html><head><title>Plain Page</title></head><body><p>First paragraph of useful text.</p></body></html>"
        result = extract_html_content(minimal, "https://example.org/plain")
        self.assertEqual(result.title, "Plain Page")
        self.assertEqual(result.summary, "First paragraph of useful text.")
        self.assertIn("First paragraph of useful text.", result.content)

    def test_extract_plain_text_and_markdown(self) -> None:
        md = "# Local Search Notes\n\nPlain Markdown files work well with grep and scripts."
        result = extract_plain_text_content(md, "https://example.com/notes.md", content_type="text/markdown")
        self.assertEqual(result.title, "Local Search Notes")
        self.assertEqual(result.summary, "Plain Markdown files work well with grep and scripts.")
        self.assertGreater(result.word_count, 5)

    def test_word_count_handles_mixed_cjk_and_english(self) -> None:
        words, minutes = count_words_and_minutes("本地工具 supports local search")
        # 4 CJK chars + 3 English words = 7
        self.assertEqual(words, 7)
        self.assertEqual(minutes, 1)

    def test_fetcher_from_mocked_http_response(self) -> None:
        class _FakeHeaders(dict):
            def get_content_charset(self) -> str:
                return "utf-8"

        class _FakeResponse:
            status = 200
            headers = _FakeHeaders({"Content-Type": "text/html; charset=utf-8"})

            def __enter__(self) -> "_FakeResponse":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def geturl(self) -> str:
                return "https://example.com/posts/cards"

            def read(self, limit: int = -1) -> bytes:
                raw = SAMPLE_HTML.encode("utf-8")
                return raw[:limit] if limit >= 0 else raw

        fetcher = ContentFetcher()
        with mock.patch("tools.reading_collector.fetcher.urllib_request.urlopen", return_value=_FakeResponse()):
            result = fetcher.fetch("https://example.com/posts/cards")
        self.assertEqual(result.title, "本地优先阅读卡片设计")
        self.assertEqual(result.status_code, 200)


class TestLocalHttpFetch(unittest.TestCase):
    def test_live_fetch_from_loopback_server(self) -> None:
        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/article":
                    body = SAMPLE_HTML.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/plain":
                    body = b"# Plain Doc\n\nSimple text content."
                    self.send_response(200)
                    self.send_header("Content-Type", "text/markdown; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                return None

        try:
            server = ThreadingHTTPServer((LOOPBACK, 0), _Handler)
        except PermissionError:
            self.skipTest("Loopback socket binding is restricted in this environment.")
            return

        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            fetcher = ContentFetcher(timeout=5)

            html_res = fetcher.fetch(f"http://{LOOPBACK}:{port}/article")
            self.assertEqual(html_res.title, "本地优先阅读卡片设计")
            self.assertEqual(html_res.author, "林川")

            md_res = fetcher.fetch(f"http://{LOOPBACK}:{port}/plain")
            self.assertEqual(md_res.title, "Plain Doc")
            self.assertIn("Simple text content.", md_res.content)

            with self.assertRaises(FetchError):
                fetcher.fetch(f"http://{LOOPBACK}:{port}/missing")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
