# schedule-check

AI assistants forget to check background jobs after they set them up; this script audits every registered launchd plist and crontab entry on the same checklist every week.

## Quick start

Run the demo and tests from `tools/schedule-check/` using Python 3.9+ (standard library only):

```bash
cd tools/schedule-check
python3 -B demo.py
```

Expected output (abbreviated to show the structure; the demo reads fictional configs in `examples/` and prints the exit code returned by `schedule_check.py`):

```markdown
# Scheduled Jobs Weekly Review

- Checked at: 2026-12-01 12:00 UTC
- Summary: 9 jobs total | 2 ok | 6 need attention | 1 disabled
- Verdict: ISSUES FOUND (exit code 1)

## Problems to Fix (6)

| Job | Source | Issue | Detail |
| --- | --- | --- | --- |
| `com.example.broken-config` | `launchd/com.example.broken-config.plist` | Config error | Cannot parse plist: mismatched tag: line 8, column 2 |
| `com.example.missing-sync` | `launchd/com.example.missing-sync.plist` | Missing target | scripts/missing_sync.py (not found) |
| `com.example.weekly-digest` | `launchd/com.example.weekly-digest.plist` | Overdue | Expected run at 2026-11-30 09:00 UTC, last ran 15d 2h ago |
| `cron:export-notes` | `crontab.txt:8` | Last run failed | 2026-12-01T07:30:19Z [FAILED] exit_code=1 target folder is read-only |
| `cron:archive-photos` | `crontab.txt:11` | Result unknown | no status or log record found (not assumed healthy) |
| `cron:daily_backup` | `crontab.txt:14` | Config error | Line 14: invalid cron schedule '99 25 * * *' (value out of range in '99') |

## All Registered Jobs (9)
...
[demo] schedule_check.py exit code: 1
```

Run the test suite:

```bash
python3 -B -m unittest discover -s tests -v
```

## What it checks

For every `.plist` file in `--launchd-dir` and every job line in `--crontab`, `schedule_check.py` checks four things:

1. Config syntax: parses launchd XML/binary plists (requiring `Label`, `Program` or `ProgramArguments`, and a valid schedule) and 5-field cron lines or `@hourly`/`@daily`/`@weekly`/`@monthly`/`@yearly`/`@reboot` macros.
2. Target program existence: resolves the script or binary path (handling `env` prefixes, common interpreters like `python3` or `sh`, and shell redirections) and verifies that a regular file exists at that path.
3. Last run outcome: reads user-supplied JSON status files (`--status-file`), per-job log files (`--log-dir`), or plist `StandardOutPath`/`StandardErrorPath`. When no record exists or a log contains no clear outcome marker, the tool reports `unknown` and flags it instead of assuming the job succeeded.
4. Missed runs: computes the latest expected trigger time from `StartInterval`, `StartCalendarInterval`, or the cron expression, applies `--grace-minutes` (default 30), and flags jobs whose `last_run` timestamp is older than that slot. Disabled launchd jobs (`Disabled: true`) are listed in the table without triggering failure alerts.

## Usage against your own files

Point the script at your workspace directories and status files explicitly:

```bash
python3 -B schedule_check.py \
  --launchd-dir ~/your-space/schedules/launchd \
  --crontab ~/your-space/schedules/crontab.txt \
  --status-file ~/your-space/state/schedule-status.json \
  --log-dir ~/your-space/logs \
  --base-dir ~/your-space \
  --output ~/your-space/reports/weekly-schedules.md
```

Common options:

- `--launchd-dir PATH`: directory of macOS `.plist` files (repeatable).
- `--crontab PATH`: crontab text file (repeatable). Add `# job: <name>` on the line above a cron entry to give it a stable ID.
- `--status-file PATH`: JSON status file keyed by job ID (repeatable).
- `--log-dir PATH`: directory containing `<job_id>.json`, `<job_id>.status.json`, or `<job_id>.log` files (repeatable).
- `--base-dir PATH`: root directory for resolving relative script and log paths (default: `.`).
- `--now ISO8601`: fix the reference timestamp for reproducible checks (default: current UTC time).
- `--grace-minutes N`: minutes to wait after a scheduled trigger before marking a job overdue (default: `30`).
- `--lang en|zh`: report language (`en` by default, `zh` for Chinese).
- `--format markdown|json`: output format (`markdown` by default).
- `--output PATH`: write the report to a file instead of stdout.

## Exit codes

- `0`: all active jobs passed every check.
- `1`: one or more problems found (parse error, missing target, failed run, overdue schedule, or unknown last result).
- `2`: invalid CLI flags or unreadable input paths.

## Status file and log format

JSON status file example:

```json
{
  "com.example.daily-backup": {
    "last_run": "2026-12-01T08:02:00Z",
    "status": "ok",
    "exit_code": 0,
    "message": "backed up 18 files"
  }
}
```

Plain text log lines that `schedule_check.py` recognizes include an ISO-8601 timestamp plus an explicit outcome such as `exit_code=0`, `status=failed`, `[OK]`, `[FAILED]`, or a Python `Traceback (most recent call last):` line. Logs without those markers are reported as `unknown`.

## Boundaries

- Reads only the directories and files passed via CLI arguments.
- Does not call `launchctl`, does not touch `~/Library/LaunchAgents` unless you pass that path, and does not modify or delete any files.
- Requires Python 3.9+ standard library only, with no network access and no third-party packages.

Chinese documentation is in [README.zh-CN.md](README.zh-CN.md).
