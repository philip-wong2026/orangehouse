"""URL normalization, HTTP fetching, and HTML/text content extraction."""

from __future__ import annotations

from html.parser import HTMLParser
import math
import re
from typing import Dict, List, Optional, Tuple
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from .models import FetchResult

DEFAULT_USER_AGENT = "ReadingCollector/1.0 (+https://example.com/reading-collector)"
DEFAULT_TIMEOUT_SECONDS = 15
DEFAULT_MAX_BYTES = 2 * 1024 * 1024  # 2 MiB

_TRACKING_PARAMS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "spm",
    "from",
    "isappinstalled",
    "igshid",
    "si",
}

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
_META_CHARSET_RE = re.compile(
    br'<meta[^>]+charset=["\']?\s*([A-Za-z0-9._-]+)',
    re.IGNORECASE,
)


class FetchError(RuntimeError):
    """Raised when a URL is invalid or cannot be fetched."""


def normalize_url(raw_url: str) -> Tuple[str, str]:
    """Validate and canonicalize an HTTP(S) URL.

    Returns (normalized_url, domain).
    """
    cleaned = raw_url.strip()
    if not cleaned:
        raise FetchError("URL cannot be empty.")

    parsed = urllib_parse.urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise FetchError(f"Unsupported URL scheme '{parsed.scheme or 'none'}'. Use http or https.")
    if not parsed.netloc or not parsed.hostname:
        raise FetchError(f"URL is missing a host: '{raw_url}'.")

    hostname = parsed.hostname.lower()
    port = parsed.port
    default_port = 80 if scheme == "http" else 443
    netloc = hostname if (port is None or port == default_port) else f"{hostname}:{port}"

    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    query_pairs = urllib_parse.parse_qsl(parsed.query, keep_blank_values=False)
    filtered_pairs = [
        (k, v)
        for k, v in query_pairs
        if not (k.lower().startswith("utm_") or k.lower() in _TRACKING_PARAMS)
    ]
    filtered_pairs.sort(key=lambda pair: (pair[0], pair[1]))
    normalized_query = urllib_parse.urlencode(filtered_pairs, doseq=True)

    normalized = urllib_parse.urlunsplit((scheme, netloc, path, normalized_query, ""))
    return normalized, hostname


def count_words_and_minutes(text: str) -> Tuple[int, int]:
    """Count combined CJK characters and Latin words, and estimate reading minutes."""
    cjk_count = len(_CJK_RE.findall(text))
    latin_count = len(_LATIN_WORD_RE.findall(text))
    total = cjk_count + latin_count
    minutes = max(1, math.ceil(total / 250)) if total > 0 else 1
    return total, minutes


def _collapse_inline_whitespace(text: str) -> str:
    return re.sub(r"[ \t\r\f\v]+", " ", text).strip()


def _clean_markdown_blocks(blocks: List[str]) -> str:
    cleaned: List[str] = []
    for block in blocks:
        lines = [line.rstrip() for line in block.splitlines()]
        text = "\n".join(lines).strip()
        if text:
            cleaned.append(text)
    return "\n\n".join(cleaned)


def _auto_summary(content: str, max_chars: int = 220) -> str:
    """Build a short summary from the first non-heading content paragraph."""
    paragraphs = [p.strip() for p in content.split("\n\n") if p.strip()]
    chosen = ""
    for para in paragraphs:
        if para.startswith("#"):
            continue
        chosen = re.sub(r"\s+", " ", para).strip()
        if chosen:
            break
    if not chosen and paragraphs:
        chosen = re.sub(r"^#+\s*", "", paragraphs[0]).strip()
    if len(chosen) <= max_chars:
        return chosen
    return chosen[: max_chars - 1].rstrip() + "…"


class _ArticleHTMLParser(HTMLParser):
    """Lightweight standard-library HTML parser for metadata and clean Markdown extraction."""

    _SKIP_TAGS = {"script", "style", "noscript", "svg", "template", "iframe", "object"}
    _CHROME_TAGS = {"nav", "header", "footer", "aside", "form"}
    _BLOCK_TAGS = {
        "p",
        "div",
        "section",
        "article",
        "main",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "blockquote",
        "pre",
        "tr",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: Dict[str, str] = {}
        self.keywords: List[str] = []
        self.title_parts: List[str] = []
        self.h1_parts: List[str] = []
        self.published_time: str = ""

        self._in_title = False
        self._in_h1 = False
        self._h1_captured = False
        self._in_body = False
        self._skip_depth = 0
        self._chrome_depth = 0
        self._main_depth = 0
        self._pre_depth = 0
        self._blockquote_depth = 0

        self._current_block_tag: Optional[str] = None
        self._buffer: List[str] = []
        self.main_blocks: List[str] = []
        self.body_blocks: List[str] = []

    def _flush_buffer(self) -> None:
        if not self._buffer:
            return
        raw = "".join(self._buffer)
        self._buffer.clear()

        if self._pre_depth > 0:
            code_body = raw.strip("\n")
            if not code_body.strip():
                return
            formatted = f"```\n{code_body}\n```"
        else:
            text = _collapse_inline_whitespace(raw)
            if not text:
                return
            tag = self._current_block_tag or "p"
            if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
                level = int(tag[1])
                formatted = f"{'#' * min(level, 6)} {text}"
            elif tag == "li":
                formatted = f"- {text}"
            elif self._blockquote_depth > 0 or tag == "blockquote":
                formatted = f"> {text}"
            else:
                formatted = text

        if self._main_depth > 0 and self._chrome_depth == 0:
            self.main_blocks.append(formatted)
        if self._in_body and self._chrome_depth == 0:
            self.body_blocks.append(formatted)

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if tag in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return

        if tag == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").strip().lower()
            content = attr_map.get("content", "").strip()
            if key and content:
                if key in {"keywords", "article:tag"}:
                    for item in content.split(","):
                        cleaned = item.strip()
                        if cleaned and cleaned not in self.keywords:
                            self.keywords.append(cleaned)
                elif key not in self.meta:
                    self.meta[key] = content
            return

        if tag == "time" and not self.published_time:
            dt = attr_map.get("datetime", "").strip()
            if dt:
                self.published_time = dt

        if tag == "title":
            self._in_title = True
            return

        if tag == "body":
            self._in_body = True
            return

        if tag in {"article", "main"}:
            self._flush_buffer()
            self._main_depth += 1
            return

        if tag in self._CHROME_TAGS:
            self._flush_buffer()
            self._chrome_depth += 1
            return

        if tag == "h1" and not self._h1_captured:
            self._in_h1 = True

        if tag == "blockquote":
            self._flush_buffer()
            self._blockquote_depth += 1
            self._current_block_tag = "blockquote"
            return

        if tag == "pre":
            self._flush_buffer()
            self._pre_depth += 1
            self._current_block_tag = "pre"
            return

        if tag == "br":
            if self._pre_depth > 0:
                self._buffer.append("\n")
            else:
                self._buffer.append(" ")
            return

        if tag in self._BLOCK_TAGS:
            self._flush_buffer()
            self._current_block_tag = tag

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in self._SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return

        if tag == "title":
            self._in_title = False
            return

        if tag == "h1" and self._in_h1:
            self._in_h1 = False
            self._h1_captured = True

        if tag == "body":
            self._flush_buffer()
            self._in_body = False
            return

        if tag in {"article", "main"}:
            self._flush_buffer()
            if self._main_depth > 0:
                self._main_depth -= 1
            return

        if tag in self._CHROME_TAGS:
            self._flush_buffer()
            if self._chrome_depth > 0:
                self._chrome_depth -= 1
            return

        if tag == "blockquote":
            self._flush_buffer()
            if self._blockquote_depth > 0:
                self._blockquote_depth -= 1
            self._current_block_tag = None
            return

        if tag == "pre":
            self._flush_buffer()
            if self._pre_depth > 0:
                self._pre_depth -= 1
            self._current_block_tag = None
            return

        if tag in self._BLOCK_TAGS:
            self._flush_buffer()
            self._current_block_tag = None

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._in_h1:
            self.h1_parts.append(data)
        if self._in_body and self._chrome_depth == 0:
            self._buffer.append(data)


def extract_html_content(
    html_text: str,
    url: str,
    status_code: int = 200,
    max_excerpt_chars: int = 8000,
) -> FetchResult:
    """Parse HTML text into a structured FetchResult."""
    normalized_url, domain = normalize_url(url)
    parser = _ArticleHTMLParser()
    parser.feed(html_text)
    parser.close()
    parser._flush_buffer()

    title = (
        parser.meta.get("og:title")
        or parser.meta.get("twitter:title")
        or _collapse_inline_whitespace("".join(parser.title_parts))
        or _collapse_inline_whitespace("".join(parser.h1_parts))
        or domain
    )

    author = (
        parser.meta.get("author")
        or parser.meta.get("article:author")
        or parser.meta.get("og:site_name")
        or ""
    )

    published_at = (
        parser.meta.get("article:published_time")
        or parser.meta.get("date")
        or parser.meta.get("pubdate")
        or parser.published_time
        or ""
    )

    blocks = parser.main_blocks if parser.main_blocks else parser.body_blocks
    full_content = _clean_markdown_blocks(blocks)
    if not full_content:
        # Fallback: strip tags crudely if document lacked <body>
        plain = re.sub(r"<[^>]+>", " ", html_text)
        full_content = _collapse_inline_whitespace(plain)

    word_count, reading_minutes = count_words_and_minutes(full_content)
    excerpt = full_content
    if len(excerpt) > max_excerpt_chars:
        excerpt = excerpt[: max_excerpt_chars - 1].rstrip() + "…"

    summary = (
        parser.meta.get("og:description")
        or parser.meta.get("description")
        or parser.meta.get("twitter:description")
        or _auto_summary(full_content)
    )
    summary = _collapse_inline_whitespace(summary)

    return FetchResult(
        url=url.strip(),
        normalized_url=normalized_url,
        domain=domain,
        title=title,
        content=excerpt,
        summary=summary,
        author=author,
        published_at=published_at,
        keywords=parser.keywords,
        word_count=word_count,
        reading_minutes=reading_minutes,
        content_type="text/html",
        status_code=status_code,
    )


def extract_plain_text_content(
    text: str,
    url: str,
    title: Optional[str] = None,
    content_type: str = "text/plain",
    status_code: int = 200,
    max_excerpt_chars: int = 8000,
) -> FetchResult:
    """Wrap Markdown or plain-text content into a FetchResult."""
    normalized_url, domain = normalize_url(url)
    cleaned = text.strip()

    inferred_title = title.strip() if title else ""
    if not inferred_title:
        for line in cleaned.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                inferred_title = stripped.lstrip("#").strip()
                break
            if stripped:
                inferred_title = stripped[:80]
                break
    if not inferred_title:
        inferred_title = domain

    word_count, reading_minutes = count_words_and_minutes(cleaned)
    excerpt = cleaned
    if len(excerpt) > max_excerpt_chars:
        excerpt = excerpt[: max_excerpt_chars - 1].rstrip() + "…"

    return FetchResult(
        url=url.strip(),
        normalized_url=normalized_url,
        domain=domain,
        title=inferred_title,
        content=excerpt,
        summary=_auto_summary(cleaned),
        word_count=word_count,
        reading_minutes=reading_minutes,
        content_type=content_type,
        status_code=status_code,
    )


def _decode_bytes(raw: bytes, header_charset: Optional[str]) -> str:
    candidates: List[str] = []
    if header_charset:
        candidates.append(header_charset)
    meta_match = _META_CHARSET_RE.search(raw[:4096])
    if meta_match:
        candidates.append(meta_match.group(1).decode("ascii", errors="ignore"))
    candidates.extend(["utf-8", "gb18030", "latin-1"])

    for enc in candidates:
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


class ContentFetcher:
    """HTTP fetcher that downloads a URL and extracts structured reading content."""

    def __init__(
        self,
        timeout: int = DEFAULT_TIMEOUT_SECONDS,
        max_bytes: int = DEFAULT_MAX_BYTES,
        user_agent: str = DEFAULT_USER_AGENT,
        max_excerpt_chars: int = 8000,
    ) -> None:
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.user_agent = user_agent
        self.max_excerpt_chars = max_excerpt_chars

    def fetch(self, url: str) -> FetchResult:
        """Download the given HTTP(S) URL and extract its title, summary, and text."""
        normalized_url, _ = normalize_url(url)
        req = urllib_request.Request(
            url.strip(),
            headers={
                "User-Agent": self.user_agent,
                "Accept": "text/html, text/markdown, text/plain;q=0.9, */*;q=0.1",
            },
        )
        try:
            with urllib_request.urlopen(req, timeout=self.timeout) as resp:
                status_code = getattr(resp, "status", 200) or 200
                final_url = resp.geturl() or normalized_url
                content_type_header = resp.headers.get("Content-Type", "text/html")
                header_charset = resp.headers.get_content_charset()
                raw = resp.read(self.max_bytes + 1)
        except urllib_error.HTTPError as exc:
            code, reason = exc.code, exc.reason
            exc.close()
            raise FetchError(f"HTTP {code} while fetching {url}: {reason}") from exc
        except urllib_error.URLError as exc:
            raise FetchError(f"Network error while fetching {url}: {exc.reason}") from exc
        except TimeoutError as exc:
            raise FetchError(f"Timed out after {self.timeout}s while fetching {url}") from exc

        if len(raw) > self.max_bytes:
            raw = raw[: self.max_bytes]

        mime = content_type_header.split(";")[0].strip().lower()
        decoded = _decode_bytes(raw, header_charset)

        if mime in {"text/plain", "text/markdown"}:
            return extract_plain_text_content(
                decoded,
                url=final_url,
                content_type=mime,
                status_code=status_code,
                max_excerpt_chars=self.max_excerpt_chars,
            )

        return extract_html_content(
            decoded,
            url=final_url,
            status_code=status_code,
            max_excerpt_chars=self.max_excerpt_chars,
        )

    def from_html(self, url: str, html_text: str) -> FetchResult:
        """Extract content from local or pre-downloaded HTML."""
        return extract_html_content(
            html_text,
            url=url,
            max_excerpt_chars=self.max_excerpt_chars,
        )

    def from_text(self, url: str, text: str, title: Optional[str] = None) -> FetchResult:
        """Extract content from local Markdown or plain text."""
        return extract_plain_text_content(
            text,
            url=url,
            title=title,
            max_excerpt_chars=self.max_excerpt_chars,
        )
