# Data Formats

`daily_brief` reads plain files from your workspace (for example, `~/your-space`). All three input sources are optional; missing files produce empty sections rather than errors.

## 1. Configuration (`brief.config.json`)

Place `brief.config.json` at the root of your workspace, or pass `--config path/to/config.json`.

| Field | Default | Meaning |
| --- | --- | --- |
| `title` | `Daily Brief` / `每日早报` | Heading shown on the first line |
| `lang` | `en` | Output language: `en` or `zh` |
| `timezone_offset` | `+08:00` | Fixed UTC offset (`+HH:MM`, `-HH:MM`, or `UTC`) |
| `send_time` | `08:30` | Default reference clock time when `--as-of` passes a date without time |
| `window_hours` | `24` | Lookback window for past-day completed items |
| `weekly_day` | `6` | Weekday to attach the weekly ledger (`0` = Monday, `6` = Sunday) |
| `weekly_window_days` | `7` | Number of days covered by the weekly ledger |
| `tasks_file` | `tasks.json` | Relative or absolute path to structured task file |
| `logs_dir` | `logs` | Directory containing `YYYY-MM-DD.md` daily notes |
| `ledger_file` | `ledger.json` | Relative or absolute path to time and cost entries |
| `archive_dir` | `briefs` | Output directory for dated archives (`YYYY-MM-DD.md`) |
| `state_file` | `.daily_brief_state.json` | State file used to prevent duplicate runs on the same date |
| `currency` | `USD` | Currency label (`USD`, `CNY`, or any 3-letter code) |
| `weekly_budget` | `null` | Optional weekly spending cap for budget comparison |
| `max_items_per_section` | `10` | Cap per section; overflow shows an omitted count |
| `stale_blocker_days` | `2` | Blockers older than or equal to this count are marked stale |
| `tags_filter` | `[]` | If non-empty, only items matching at least one tag are included |

## 2. Structured Tasks (`tasks.json`)

Accepts a JSON array or an object with a `tasks` array.

```json
{
  "tasks": [
    {
      "id": "T-101",
      "title": "Publish v0.2 backup script",
      "status": "done",
      "project": "Infra",
      "owner": "Alex",
      "completed_at": "2026-03-07T16:40:00+08:00",
      "summary": "Added checksum check and local rotation"
    },
    {
      "id": "T-104",
      "title": "Sync sensor data from living room node",
      "status": "blocked",
      "project": "HomeOps",
      "owner": "Lin",
      "blocked_since": "2026-03-05T10:00:00+08:00",
      "blocker_reason": "USB serial cable drops connection after sleep"
    },
    {
      "id": "T-105",
      "title": "Choose backup retention window",
      "status": "needs_decision",
      "project": "Infra",
      "owner": "Alex",
      "decision_prompt": "Pick default retention before turning on nightly snapshots",
      "decision_options": ["14 days", "30 days", "90 days"],
      "decision_deadline": "2026-03-09"
    }
  ]
}
```

Supported `status` values: `done`, `in_progress`, `blocked`, `needs_decision`, `todo`, `cancelled`.

## 3. Daily Markdown Logs (`logs/YYYY-MM-DD.md`)

Files named `YYYY-MM-DD.md` inside `logs_dir` are parsed line by line.

Checkbox markers work anywhere in the file:

- `- [x] [Project] Shipped item @Alex #tag` -> `done`
- `- [!] [Project] Stuck item @Lin | Reason it is blocked` -> `blocked`
- `- [?] [Project] Choice needed @Sam | Option A or Option B` -> `needs_decision`

Plain bullets (`- ...`) under headings containing `Done` / `产出`, `Blockers` / `卡点`, or `Decisions` / `待拍板` are mapped to the matching status automatically.

## 4. Weekly Ledger (`ledger.json`)

Accepts a JSON array or an object with an `entries` array. Used on Sunday (or with `--include-weekly`) to total 7-day hours, expenses, income, and week-over-week deltas.

```json
{
  "entries": [
    {
      "date": "2026-03-06",
      "category": "API",
      "description": "Weekly model tokens",
      "amount": 32.4,
      "hours": 4.0,
      "project": "Infra",
      "kind": "expense"
    }
  ]
}
```

`kind` accepts `expense`, `income`, or `time`.
