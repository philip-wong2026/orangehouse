# Daily Brief (`daily-brief`)

[中文说明](README.zh-CN.md)

`daily-brief` generates one morning summary from local files in your workspace at a fixed time each day. Every briefing covers three things: what shipped in the past 24 hours, what is currently blocked, and what needs a decision. On Sundays, it appends a 7-day weekly ledger covering completed items, open blockers, logged hours, spend against budget, and week-over-week changes.

The tool runs on Python 3 standard library alone, makes zero network requests, and writes dated archives so repeated triggers on the same morning do not double-send.

## Quick Start

Run every command on this page from the `tools/daily-brief` folder of the repository:

```bash
cd tools/daily-brief
```

Requires Python 3.9 or newer. No `pip install` needed.

Run a dry run against the included sample workspace (`examples/sample_workspace`) for a Sunday morning (`2026-03-08`):

```bash
python3 -m tools.daily_brief --workspace examples/sample_workspace --as-of 2026-03-08 --dry-run
```

Sample output:

```markdown
# Daily Brief | 2026-03-08 (Sun) 08:30
Summary: 2 shipped | 2 blockers | 2 decisions needed

## 1. Past-Day Output
- [Docs] Update local setup notes @Sam
- [Infra] Publish v0.2 backup script @Alex: Added checksum check and local rotation

## 2. Active Blockers
- [HomeOps] Sync sensor data from living room node @Lin (3d stalled [STALE]): USB serial cable drops connection after sleep
- [Docs] Confirm icon license for diagram export @Lin (1d stalled): Waiting on upstream license file

## 3. Decisions Needed
- [Infra] Choose backup retention window (due 2026-03-09): Pick default retention before turning on nightly snapshots | options: 14 days / 30 days / 90 days
- [HomeOps] Move weekly sync to Sunday evening: Pick 19:00 or 20:00

## Weekly Ledger (2026-03-02 ~ 2026-03-08)
- Completed: 4 (+3 vs last week)
  - By project: HomeOps 2, Docs 1, Infra 1
- Flow health: 2 open blockers (1 stale), 1 decision resolved, 2 pending
- Time logged: 8.5h (+3.5h vs last week)
  - By project: Infra 7h, HomeOps 1.5h
- Spend: $74.90 (+$45.90 vs last week); budget $200.00 ($125.10 remaining)
  - By category: API $32.40, Hardware $24.00, Cloud $18.50
```

Run the same workspace on a Saturday (`2026-03-07`) and the weekly ledger stays off until Sunday:

```bash
python3 -m tools.daily_brief --workspace examples/sample_workspace --as-of 2026-03-07T20:00:00+08:00 --dry-run
```

## Pointing It at Your Workspace

Create a directory such as `~/your-space` with any combination of these files (missing files are skipped):

- `brief.config.json`: language (`en` or `zh`), timezone offset, send time, currency, weekly budget, and section caps.
- `tasks.json`: structured task records with status (`done`, `blocked`, `needs_decision`, `in_progress`, `todo`), timestamps, owners, and decision options.
- `logs/YYYY-MM-DD.md`: daily Markdown notes using `- [x]` (done), `- [!]` (blocked), and `- [?]` (decision), or plain bullets under `Done`, `Blockers`, and `Decisions` headings.
- `ledger.json`: dated time and cost records summed in the Sunday weekly ledger.

Full field reference: [docs/data-format.md](docs/data-format.md).

## Common Commands

Generate and archive today's briefing in Markdown (writes `~/your-space/briefs/YYYY-MM-DD.md` and records the date in `.daily_brief_state.json`):

```bash
python3 -m tools.daily_brief --workspace ~/your-space
```

Render a compact plain-text message in Chinese for piping into a local notifier:

```bash
python3 -m tools.daily_brief --workspace ~/your-space --lang zh --format text
```

Output structured JSON for downstream scripts, forcing regeneration even if today already ran:

```bash
python3 -m tools.daily_brief --workspace ~/your-space --format json --force
```

Attach or suppress the weekly ledger manually on any day:

```bash
python3 -m tools.daily_brief --workspace ~/your-space --include-weekly --dry-run
python3 -m tools.daily_brief --workspace ~/your-space --no-weekly --dry-run
```

## Fixed-Time Scheduling

Ready-to-edit `cron`, macOS `launchd`, and Linux `systemd` timer templates live in [docs/scheduling.md](docs/scheduling.md). Because each run logs its date in `.daily_brief_state.json`, a wake-from-sleep retry or accidental double trigger on the same morning exits cleanly with code `0` and produces no duplicate message.

## Repository Layout

```text
tools/
  daily_brief/
    cli.py         # Argument parsing, dry-run, dedup guard, output routing
    config.py      # Config defaults and validation
    collector.py   # JSON tasks, Markdown daily logs, and ledger readers
    analyzer.py    # 24h output window, blocker aging, decision sorting, Sunday weekly rollup
    formatter.py   # Markdown, compact text, and JSON renderers (en / zh)
    state.py       # Per-date state tracking and archive writing
examples/
  sample_workspace/
docs/
  data-format.md
  scheduling.md
tests/
  test_collector.py
  test_analyzer.py
  test_formatter.py
  test_cli.py
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## Scope and Limits

- Reads local files only. Sending the rendered text to chat apps, email, or webhooks stays outside this package so you keep control of credentials and network calls.
- Uses a fixed UTC offset (`timezone_offset`) instead of an external timezone database to avoid third-party dependencies.
- Deduplicates completed items across `tasks.json` and `logs/YYYY-MM-DD.md` by matching project name and title (case-insensitive).
