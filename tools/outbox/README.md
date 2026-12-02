# Unified Outbox (`tools/outbox`)

An AI assistant forgets message frequency rules across sessions, while a single code gate enforces them on every outbound call.

`tools/outbox` routes every message meant for the owner through `outbox.py` with four urgency tiers, key deduplication, daily caps, quiet hours, retry queues, and a JSONL ledger. It runs on Python 3.9+ standard library only, makes no network calls, and ships with `guard.py` to catch scripts that bypass the gate.

## Quick Start

Enter `tools/outbox/` and run the demo and test suite:

```bash
cd tools/outbox
python3 -B demo.py
python3 -B -m unittest discover -s tests -v
```

Expected output from `python3 -B demo.py` (temporary path and message IDs change on each run):

```text
Demo temp directory (kept for inspection): /tmp/outbox-demo-xxxxxxxx

=== 1. Dry-run, four tiers, dedup, daily limit, quiet hours ===
dry-run decision : action=sent reason=ok ledger_rows=0
[OUTBOX][now] 2026-12-01T09:00:00+08:00 [monitor] Alert: Server disk usage reached 95%.
tier now         : action=sent reason=ok
[OUTBOX][single] 2026-12-01T09:01:00+08:00 [backup] Daily backup finished.
tier single #1   : action=sent reason=ok
dedup same key   : action=deduped reason=duplicate_key
[OUTBOX][single] 2026-12-01T09:10:00+08:00 [weather] Weather report ready.
tier single #2   : action=sent reason=ok
over daily cap   : action=queued_digest reason=daily_limit_exceeded
tier digest      : action=queued_digest reason=level_digest
tier log         : action=logged reason=level_log
quiet hours single: action=queued_digest reason=quiet_hours
[OUTBOX][now] 2026-12-02T23:30:00+08:00 [home] Smoke sensor triggered in kitchen.
quiet hours now  : action=sent reason=ok

=== 2. Flush digest queue via FileAdapter ===
pending digest items before flush: 3
digest flush     : action=digest_sent file=delivered.jsonl
file lines written: 1

=== 3. Failure retry queue and flush retry cap ===
initial send     : recover-msg=queued_retry, always-fail=queued_retry, queue=2
flush #1         : attempted=2 sent=0 still_pending=2 exhausted=0
  [flaky_demo delivered] level=now key=recover-msg text=Transient outage alert.
flush #2         : attempted=2 sent=1 still_pending=0 exhausted=1

=== 4. JSONL ledger sample ===
main ledger total lines: 10
  {"timestamp": "2026-12-01T09:00:00+08:00", "message_id": "...", "requested_level": "now", "action": "sent", "reason": "ok", "channel": "console", "key": "disk-95", "title": "Alert", "source": "monitor", "text": "Server disk usage reached 95%.", "retries": 0, "error": null}
  ...

=== 5. Bypass scan (guard.py) ===
scanned sample_scripts: 1 bypass(es) found
  rogue_worker.py:2: [hooks.slack.com] URL = "https://hooks.slack.com/services/T000/B000/DEMO"
```

Expected tail of `python3 -B -m unittest discover -s tests -v`:

```text
----------------------------------------------------------------------
Ran 18 tests in 0.23s

OK
```

## Four Tiers and Routing Rules

Every call passes a tier to `outbox.py`:

| Tier | Behavior | Affected by quiet hours | Affected by daily cap |
| :--- | :--- | :--- | :--- |
| `now` | Send immediately through the adapter | No | No |
| `single` | Send as an individual message | Yes (queued into digest) | Yes (queued into digest) |
| `digest` | Append to the morning digest queue | Already in digest | Already in digest |
| `log` | Write to `ledger.jsonl` only | No (never sent) | No (never sent) |

Policy order on each `send()` call:

1. **Key deduplication.** If `key` was handled within `dedup_window_seconds` (default `3600`), the gate returns `action=deduped` and skips sending. Calls without a `key` bypass deduplication.
2. **Tier check (`log` and `digest`).** `log` writes only to the ledger. `digest` appends to `digest.jsonl`.
3. **Quiet hours (off by default).** When enabled (`QuietHours(enabled=True, start="22:00", end="08:00")` or `--quiet-hours 22:00-08:00`), any `single` message arriving inside the window moves to `digest.jsonl` with `reason=quiet_hours`. Both cross-midnight windows (`22:00-08:00`) and same-day windows (`13:00-15:00`) are supported. `now` still sends immediately.
4. **Daily cap.** `OutboxConfig.daily_limit` (default `10`) limits `single` messages per calendar day. Once the cap is reached, additional `single` messages move to `digest.jsonl` with `reason=daily_limit_exceeded`.
5. **Retry queue and `flush`.** If an adapter raises an exception, the message enters `retry_queue.json` (when `max_retries > 0`). Running `flush` retries pending entries. Each failure increments `retries`; reaching `max_retries` drops the item from the active queue and logs `action=retry_exhausted`.
6. **JSONL ledger.** Every real evaluation writes one JSON line to `<state_dir>/ledger.jsonl` with timestamp, message ID, requested tier, actual action, reason, channel, retry count, and error text.
7. **Dry run.** Passing `--dry-run` (CLI) or `dry_run=True` (Python) prints the decision without calling the adapter or modifying any file.

## CLI Examples

Preview a decision without touching state:

```bash
python3 -B outbox.py --state-dir ./tmp_state --quiet-hours 22:00-08:00 \
  send --level single --text "Backup complete" --key backup-daily --dry-run
```

Send to a local JSONL file instead of stdout:

```bash
python3 -B outbox.py --state-dir ./tmp_state --adapter file \
  --output-file ./tmp_state/delivered.jsonl \
  send --level single --text "Backup complete" --key backup-daily
```

Retry failed messages, send the accumulated digest, or check queue counts:

```bash
python3 -B outbox.py --state-dir ./tmp_state flush
python3 -B outbox.py --state-dir ./tmp_state digest --title "Morning Briefing"
python3 -B outbox.py --state-dir ./tmp_state status
```

## Writing Your Own Channel Adapter

This package ships only two local adapters: `ConsoleAdapter` (prints to stdout) and `FileAdapter` (appends JSONL to a file). No real chat client or webhook integration is bundled.

To connect your own chat service, subclass `ChannelAdapter` in your own project file and raise `DeliveryError` when the remote call fails so the retry queue picks it up:

```python
import json
import urllib.error
import urllib.request

from adapters import ChannelAdapter, DeliveryError, OutboxMessage
from outbox import Outbox, OutboxConfig


class MyChatAdapter(ChannelAdapter):
    name = "my_chat"

    def __init__(self, endpoint: str, token: str) -> None:
        self.endpoint = endpoint
        self.token = token

    def send(self, message: OutboxMessage) -> None:
        payload = json.dumps({"title": message.title, "text": message.text}).encode("utf-8")
        req = urllib.request.Request(
            self.endpoint,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.token}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status >= 400:
                    raise DeliveryError(f"HTTP {resp.status}")
        except urllib.error.URLError as exc:
            raise DeliveryError(str(exc)) from exc


# Load the real endpoint and token from environment variables or a secret store.
adapter = MyChatAdapter(endpoint="https://chat.example.invalid/send", token="replace-me")
box = Outbox(config=OutboxConfig(state_dir="./outbox_state"), adapter=adapter)
```

Keep real credentials outside source files and pass your adapter file path to `--exclude` when running `guard.py`.

## Scanning for Bypasses (`guard.py`)

`guard.py` walks a directory and reports files and line numbers that reference chat API endpoints directly instead of calling `outbox.py`.

```bash
python3 -B guard.py ~/your-space/scripts
python3 -B guard.py ~/your-space/scripts --patterns-file ./custom_patterns.txt
python3 -B guard.py ~/your-space/scripts --pattern "chat.example.invalid/send" --exclude my_chat_adapter.py
```

Exit codes:

- `0`: no matches found.
- `1`: one or more direct endpoint matches found.
- `2`: invalid path or pattern file.

Pattern files support plain text (one pattern per line, `#` comments ignored) or JSON (`["pattern1", ...]` or `{"patterns": [...]}`). Add `# outbox-guard: ignore` to a line that intentionally holds an adapter URL.

## Files

- `outbox.py`: core gate, state storage, retry and digest flushing, CLI.
- `adapters.py`: `ChannelAdapter` base class, `ConsoleAdapter`, `FileAdapter`, `OutboxMessage`, `DeliveryError`.
- `guard.py`: configurable bypass scanner and CLI.
- `demo.py`: runnable demonstration using a fresh temporary directory.
- `tests/`: unit tests for `outbox.py`, `adapters.py`, and `guard.py`.
