#!/usr/bin/env python3
"""writing-check: catch stock phrases and AI tics in outward-facing text before you publish it.

Usage:
  python3 check.py FILE [FILE ...] [--json] [--lang zh|en|auto]

Exit codes:
  0  pass (there may be warnings)
  1  usage error, unreadable file, or a broken pattern list
  2  at least one "block" hit: fix the text and run again

What is skipped: fenced code blocks, inline code, link targets, bare URLs, HTML tags and
HTML comments. To skip one line on purpose (a fixed term you really need), end the line with:
  <!-- writing-check: allow -->

The pattern lists live in patterns/zh.tsv and patterns/en.tsv. Edit them freely: they are
clues, not law. The tool runs locally, needs only the Python standard library, and never
touches the network.
"""
import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PATTERN_DIR = HERE / "patterns"
ALLOW_MARK = "writing-check: allow"

CJK = re.compile(r"[一-鿿]")
LATIN_WORD = re.compile(r"[A-Za-z]+")
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")

# File-level limits for the style counters.
MAX_DASHES_PER_1000 = 3
MAX_EMOJI = 6
MAX_EXCLAMATIONS = 3


class PatternError(Exception):
    pass


def load_patterns(lang, directory=PATTERN_DIR):
    """Read patterns/<lang>.tsv into a list of (compiled regex, level, advice)."""
    path = Path(directory) / f"{lang}.tsv"
    rules = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as err:
        raise PatternError(f"cannot read {path}: {err}")
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        cols = line.split("\t")
        if len(cols) != 3 or cols[1] not in ("block", "warn"):
            raise PatternError(f"{path}:{number}: need 'regex<TAB>block|warn<TAB>advice'")
        try:
            rules.append((re.compile(cols[0], re.I), cols[1], cols[2]))
        except re.error as err:
            raise PatternError(f"{path}:{number}: bad regex: {err}")
    return rules


def strip_fenced_code(text):
    """Blank out ``` and ~~~ blocks but keep the line count, so line numbers stay true."""
    out, fence = [], None
    for line in text.split("\n"):
        marker = re.match(r"\s*(```+|~~~+)", line)
        if fence is None and marker:
            fence = marker.group(1)[0]
            out.append("")
        elif fence is not None:
            if marker and marker.group(1)[0] == fence:
                fence = None
            out.append("")
        else:
            out.append(line)
    return "\n".join(out)


def strip_comments(text):
    """Remove HTML comments. A comment that carries the allow mark is kept so the line is skipped."""
    def repl(match):
        block = match.group(0)
        if ALLOW_MARK in block:
            return block
        return "\n" * block.count("\n")
    return re.sub(r"<!--.*?-->", repl, text, flags=re.S)


def clean_line(line):
    line = re.sub(r"`[^`]*`", "", line)
    line = re.sub(r"\]\([^)]*\)", "]", line)
    line = re.sub(r"<[^>]+>", "", line)
    line = re.sub(r"https?://\S+", "", line)
    return line


def line_language(line, forced):
    if forced != "auto":
        return forced
    zh = len(CJK.findall(line))
    en = len(LATIN_WORD.findall(line))
    if zh == 0 and en == 0:
        return None
    return "zh" if zh >= en else "en"


def check_text(raw, lang="auto", rules=None):
    """Return a list of hits for one text. Each hit is a dict."""
    if rules is None:
        rules = {"zh": load_patterns("zh"), "en": load_patterns("en")}
    text = strip_comments(strip_fenced_code(raw))
    hits, bodies = [], []
    for number, line in enumerate(text.split("\n"), 1):
        if ALLOW_MARK in line:
            bodies.append("")
            continue
        body = clean_line(line)
        bodies.append(body)
        which = line_language(body, lang)
        if which is None:
            continue
        for regex, level, advice in rules[which]:
            for match in regex.finditer(body):
                hits.append({
                    "line": number,
                    "level": level,
                    "match": match.group(0),
                    "advice": advice,
                    "context": body.strip()[:80],
                })
    whole = "\n".join(bodies)
    size = max(len(whole), 1)
    dashes = len(re.findall(r"—+", whole))
    if dashes * 1000 / size > MAX_DASHES_PER_1000:
        hits.append({"line": 0, "level": "warn", "match": f"{dashes} dashes",
                     "advice": f"more than {MAX_DASHES_PER_1000} dashes per 1000 characters; use commas or full stops",
                     "context": ""})
    emoji = len(EMOJI.findall(whole))
    if emoji > MAX_EMOJI:
        hits.append({"line": 0, "level": "warn", "match": f"{emoji} emoji",
                     "advice": "many emoji read like a template", "context": ""})
    bangs = whole.count("!") + whole.count("！")
    if bangs > MAX_EXCLAMATIONS:
        hits.append({"line": 0, "level": "warn", "match": f"{bangs} exclamation marks",
                     "advice": "too many exclamation marks read like shouting", "context": ""})
    return hits


def main(argv=None):
    parser = argparse.ArgumentParser(description="Catch stock phrases in outward-facing text.")
    parser.add_argument("files", nargs="*")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    parser.add_argument("--lang", choices=["auto", "zh", "en"], default="auto",
                        help="force one pattern list for every line (default: pick per line)")
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return 1 if stop.code else 0
    if not args.files:
        parser.print_usage(sys.stderr)
        return 1
    try:
        rules = {"zh": load_patterns("zh"), "en": load_patterns("en")}
    except PatternError as err:
        print(f"pattern list error: {err}", file=sys.stderr)
        return 1

    exit_code, report = 0, {}
    for name in args.files:
        try:
            raw = Path(name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as err:
            print(f"cannot read {name}: {err}", file=sys.stderr)
            return 1
        hits = check_text(raw, args.lang, rules)
        report[name] = hits
        blocks = [h for h in hits if h["level"] == "block"]
        if blocks:
            exit_code = 2
        if not args.json:
            print(f"== {name}: {len(blocks)} block, {len(hits) - len(blocks)} warn")
            for h in hits:
                where = f"line {h['line']}" if h["line"] else "whole file"
                tail = f" | {h['context']}" if h["context"] else ""
                print(f"  [{h['level']}] {where} \"{h['match']}\": {h['advice']}{tail}")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print("result: " + ("block hits found, fix and run again" if exit_code else "pass"))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
