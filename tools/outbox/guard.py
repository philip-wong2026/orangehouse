"""Bypass scanner for the unified outbox.

Scans a directory for code that calls chat API endpoints directly instead of
routing messages through outbox.py, reporting matching files and line numbers.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Set, Tuple, Union


DEFAULT_PATTERNS: Tuple[str, ...] = (
    "api.telegram.org",
    "hooks.slack.com",
    "slack.com/api/chat.postMessage",
    "discord.com/api/webhooks",
    "oapi.dingtalk.com/robot/send",
    "qyapi.weixin.qq.com/cgi-bin/webhook/send",
    "open.feishu.cn/open-apis/im",
    "open.feishu.cn/open-apis/bot",
    "open.larksuite.com/open-apis/im",
    "api.line.me/v2/bot/message",
)

DEFAULT_EXTENSIONS: Tuple[str, ...] = (
    ".py",
    ".sh",
    ".bash",
    ".zsh",
    ".js",
    ".ts",
    ".mjs",
    ".cjs",
    ".rb",
    ".go",
    ".java",
    ".rs",
    ".php",
    ".pl",
    ".yaml",
    ".yml",
    ".toml",
    ".json",
)

DEFAULT_EXCLUDES: Tuple[str, ...] = (
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
)

IGNORE_MARKER = "outbox-guard: ignore"


@dataclass
class Finding:
    """One direct-chat-endpoint match found in a source file."""

    file: str
    line: int
    pattern: str
    snippet: str

    def to_dict(self) -> dict:
        return {
            "file": self.file,
            "line": self.line,
            "pattern": self.pattern,
            "snippet": self.snippet,
        }


def load_patterns(
    *,
    patterns_file: Optional[Union[str, Path]] = None,
    extra_patterns: Optional[Iterable[str]] = None,
    include_defaults: bool = True,
) -> List[str]:
    """Load configurable pattern list from defaults, file (JSON or plain text), and CLI extras."""
    patterns: List[str] = []
    if include_defaults:
        patterns.extend(DEFAULT_PATTERNS)

    if patterns_file is not None:
        path = Path(patterns_file)
        text = path.read_text(encoding="utf-8")
        if path.suffix.lower() == ".json":
            raw = json.loads(text)
            if isinstance(raw, list):
                items = raw
            elif isinstance(raw, dict) and isinstance(raw.get("patterns"), list):
                items = raw["patterns"]
            else:
                raise ValueError("JSON patterns file must be a list of strings or {'patterns': [...]}")
            for item in items:
                s = str(item).strip()
                if s:
                    patterns.append(s)
        else:
            for line in text.splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                patterns.append(stripped)

    if extra_patterns:
        for item in extra_patterns:
            s = str(item).strip()
            if s:
                patterns.append(s)

    # Preserve order while deduplicating
    seen: Set[str] = set()
    unique: List[str] = []
    for pat in patterns:
        if pat not in seen:
            seen.add(pat)
            unique.append(pat)
    return unique


def _is_excluded(rel_path: Path, excludes: Sequence[str]) -> bool:
    rel_posix = rel_path.as_posix()
    for part in rel_path.parts:
        for rule in excludes:
            if fnmatch.fnmatch(part, rule):
                return True
    for rule in excludes:
        if fnmatch.fnmatch(rel_posix, rule):
            return True
    return False


def _looks_binary(data: bytes) -> bool:
    return b"\x00" in data[:4096]


def scan_file(
    file_path: Path,
    root_dir: Path,
    patterns: Sequence[str],
    *,
    case_sensitive: bool = False,
) -> List[Finding]:
    """Scan one text file for any configured chat-endpoint patterns."""
    raw = file_path.read_bytes()
    if _looks_binary(raw):
        return []
    text = raw.decode("utf-8", errors="replace")
    rel_name = file_path.relative_to(root_dir).as_posix()

    prepared = [(p, p if case_sensitive else p.lower()) for p in patterns]
    findings: List[Finding] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if IGNORE_MARKER in line:
            continue
        haystack = line if case_sensitive else line.lower()
        for original, needle in prepared:
            if needle in haystack:
                findings.append(
                    Finding(
                        file=rel_name,
                        line=lineno,
                        pattern=original,
                        snippet=line.strip()[:160],
                    )
                )
    return findings


def scan_directory(
    root: Union[str, Path],
    *,
    patterns: Optional[Sequence[str]] = None,
    extensions: Optional[Sequence[str]] = None,
    excludes: Optional[Sequence[str]] = None,
    case_sensitive: bool = False,
) -> List[Finding]:
    """Recursively scan root for direct chat-endpoint calls bypassing outbox."""
    root_path = Path(root).resolve()
    if not root_path.exists():
        raise FileNotFoundError(f"Path does not exist: {root}")

    active_patterns = list(patterns) if patterns is not None else list(DEFAULT_PATTERNS)
    if not active_patterns:
        return []

    active_exts = None
    if extensions is not None:
        active_exts = {e if e.startswith(".") else f".{e}" for e in extensions}
    else:
        active_exts = set(DEFAULT_EXTENSIONS)

    active_excludes = tuple(excludes) if excludes is not None else DEFAULT_EXCLUDES

    if root_path.is_file():
        return scan_file(root_path, root_path.parent, active_patterns, case_sensitive=case_sensitive)

    findings: List[Finding] = []
    for path in sorted(root_path.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root_path)
        if _is_excluded(rel, active_excludes):
            continue
        if active_exts and path.suffix.lower() not in active_exts:
            continue
        findings.extend(
            scan_file(path, root_path, active_patterns, case_sensitive=case_sensitive)
        )
    return findings


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="guard.py",
        description="Scan a directory for code that calls chat APIs directly instead of outbox.py.",
    )
    parser.add_argument("target", help="Directory or file to scan.")
    parser.add_argument(
        "--patterns-file",
        help="Optional JSON or plain-text file containing endpoint patterns (one per line).",
    )
    parser.add_argument(
        "--pattern",
        action="append",
        default=[],
        help="Add an extra pattern to scan for (repeatable).",
    )
    parser.add_argument(
        "--no-default-patterns",
        action="store_true",
        help="Ignore built-in default patterns and use only --patterns-file / --pattern.",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Exclude a directory, file name, or glob pattern (repeatable, added to defaults).",
    )
    parser.add_argument(
        "--ext",
        action="append",
        default=[],
        help="Limit scan to specific file extensions such as .py (repeatable).",
    )
    parser.add_argument(
        "--all-files",
        action="store_true",
        help="Scan all non-binary files regardless of extension.",
    )
    parser.add_argument(
        "--case-sensitive",
        action="store_true",
        help="Match patterns with case sensitivity.",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output findings as JSON.")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        patterns = load_patterns(
            patterns_file=args.patterns_file,
            extra_patterns=args.pattern,
            include_defaults=not args.no_default_patterns,
        )
    except Exception as exc:
        print(f"Pattern configuration error: {exc}", file=sys.stderr)
        return 2

    if args.all_files:
        extensions: Optional[Sequence[str]] = ()
    elif args.ext:
        extensions = args.ext
    else:
        extensions = None

    excludes = list(DEFAULT_EXCLUDES) + list(args.exclude)

    try:
        findings = scan_directory(
            args.target,
            patterns=patterns,
            extensions=extensions,
            excludes=excludes,
            case_sensitive=args.case_sensitive,
        )
    except Exception as exc:
        print(f"Scan error: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        payload = {
            "target": str(args.target),
            "pattern_count": len(patterns),
            "findings": [f.to_dict() for f in findings],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        if not findings:
            print(f"OK: no direct chat-endpoint calls found in {args.target}")
        else:
            print(f"FOUND {len(findings)} direct chat-endpoint call(s) in {args.target}:")
            for f in findings:
                print(f"  {f.file}:{f.line}: [{f.pattern}] {f.snippet}")

    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
