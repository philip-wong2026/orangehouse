<p align="right"><b>English</b> · <a href="README.zh-CN.md">简体中文</a></p>

# writing-check

A small Python script that reads your draft and lists the stock phrases a reader will spot as machine-written. Run it on a README, a post or an announcement before you publish. It makes no network calls and needs only Python 3.9 or newer.

It checks two kinds of thing:

- **Phrases.** Two tab-separated lists, [`patterns/en.tsv`](patterns/en.tsv) and [`patterns/zh.tsv`](patterns/zh.tsv), hold regular expressions. Each one is marked `block` or `warn` and carries a one-line fix.
- **Counters.** Too many dashes, emoji or exclamation marks in one file gives a `warn`.

## Run it

```
python3 tools/writing-check/check.py README.md docs/post.md
```

Sample output for a draft with one bad line:

```
== draft.md: 1 block, 0 warn
  [block] line 3 "delve": AI vocabulary; say the plain verb | We delve into the details of the setup.
result: block hits found, fix and run again
```

| Exit code | Meaning |
|---|---|
| 0 | Pass. Any `warn` lines are hints; you decide. |
| 1 | Wrong usage, a file it cannot read, or a broken pattern list. |
| 2 | At least one `block` hit. Fix the text and run again. |

Options:

- `--json` prints the full report as JSON.
- `--lang zh` or `--lang en` forces one list for every line. The default picks a list for each line, so a file with both languages works.

## What it skips

Fenced code blocks, inline code, link targets, bare URLs, HTML tags and HTML comments are not checked. To skip one line on purpose, end it with this comment:

```
<!-- writing-check: allow -->
```

## Change the lists

Open a `.tsv` file and edit it. Each row has three columns separated by a tab:

```
regex<TAB>block or warn<TAB>what to do instead
```

Lines that start with `#` are comments. Matching ignores case. A row that has the wrong number of columns, or a regex that does not compile, stops the run with exit code 1 and names the file and line.

Use `block` for phrases that nearly always cost you a reader. Use `warn` for words that are fine when they are exact, such as `robust` in a test report.

## Limits

- A list catches clichés. It cannot tell you that a whole piece reads like a model answer. For that, read the guides below before you write, and again when you edit.
- It does not detect AI authorship and does not help anyone pass a detector. It marks phrases you may want to cut.
- English and Chinese only.

## The four guides it draws on

[`sources/`](sources/) holds the full text of four MIT-licensed writing guides, each with its original `LICENSE` and author credit. The phrase lists here are our own wording of ideas from them. See [NOTICE.md](NOTICE.md).

| Guide | Language | Read it for |
|---|---|---|
| [blader/humanizer](sources/blader_humanizer/SKILL.md) | English | A catalogue of AI patterns with before-and-after rewrites. |
| [hardikpandya/stop-slop](sources/hardikpandya_stop-slop/SKILL.md) | English | A short checklist to run while you write. |
| [op7418/Humanizer-zh](sources/op7418_Humanizer-zh/SKILL.md) | Chinese | The Chinese counterpart: patterns and rewrites. |
| [Lanqingsong/humanize-chinese-writing](sources/Lanqingsong_humanize-chinese-writing/SKILL.md) | Chinese | Decide who the reader is and what they should do next, then write. |

These guides quote the phrases they warn about, so the checker flags them. Run the checker on your own files, not on `sources/`.

## Tests

From the repository root:

```
python3 -m unittest discover -s tools/writing-check/tests -v
```

The tests cover list loading, both languages, every skip rule, the counters, the exit codes, JSON output, and the presence of each guide's license.
