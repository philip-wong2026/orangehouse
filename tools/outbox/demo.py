"""Runnable end-to-end demo for tools/outbox.

Creates a fresh temporary workspace (never deletes existing directories) and
walks through every policy: dry-run, four tiers, key deduplication, daily cap,
quiet hours, failure retry queue + flush cap, digest summary, file adapter,
JSONL ledger inspection, and bypass scanning with guard.py.
"""

from __future__ import annotations

import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from adapters import ChannelAdapter, ConsoleAdapter, DeliveryError, FileAdapter, OutboxMessage
from guard import scan_directory
from outbox import Outbox, OutboxConfig, QuietHours


class FlakyDemoAdapter(ChannelAdapter):
    """Demo adapter that fails a fixed number of times per message key before succeeding."""

    name = "flaky_demo"

    def __init__(self, fail_plan: dict) -> None:
        self._remaining_failures = dict(fail_plan)
        self.delivered = []

    def send(self, message: OutboxMessage) -> None:
        tag = message.key or message.message_id
        left = self._remaining_failures.get(tag, 0)
        if left > 0:
            self._remaining_failures[tag] = left - 1
            raise DeliveryError(f"simulated network timeout for {tag}")
        self.delivered.append(message)
        print(f"  [flaky_demo delivered] level={message.level} key={tag} text={message.text}")


def main() -> None:
    work_dir = Path(tempfile.mkdtemp(prefix="outbox-demo-"))
    print(f"Demo temp directory (kept for inspection): {work_dir}")
    print()

    base_time = datetime(2026, 12, 1, 9, 0, 0, tzinfo=timezone(timedelta(hours=8)))

    # 1. Dry-run + four tiers + dedup + daily limit + quiet hours
    print("=== 1. Dry-run, four tiers, dedup, daily limit, quiet hours ===")
    config = OutboxConfig(
        state_dir=work_dir / "state_main",
        dedup_window_seconds=1800,
        daily_limit=2,
        max_retries=2,
        quiet_hours=QuietHours(enabled=True, start="22:00", end="08:00"),
    )
    box = Outbox(config=config, adapter=ConsoleAdapter())

    d0 = box.send("single", "Preview only, should not write ledger.", key="preview", dry_run=True, now=base_time)
    print(f"dry-run decision : action={d0.action} reason={d0.reason} ledger_rows={len(box.read_ledger())}")

    d1 = box.send("now", "Server disk usage reached 95%.", key="disk-95", title="Alert", source="monitor", now=base_time)
    print(f"tier now         : action={d1.action} reason={d1.reason}")

    d2 = box.send("single", "Daily backup finished.", key="backup-ok", source="backup", now=base_time + timedelta(minutes=1))
    print(f"tier single #1   : action={d2.action} reason={d2.reason}")

    d3 = box.send("single", "Daily backup finished.", key="backup-ok", source="backup", now=base_time + timedelta(minutes=5))
    print(f"dedup same key   : action={d3.action} reason={d3.reason}")

    d4 = box.send("single", "Weather report ready.", key="weather-am", source="weather", now=base_time + timedelta(minutes=10))
    print(f"tier single #2   : action={d4.action} reason={d4.reason}")

    d5 = box.send("single", "Calendar sync finished.", key="cal-sync", source="calendar", now=base_time + timedelta(minutes=15))
    print(f"over daily cap   : action={d5.action} reason={d5.reason}")

    d6 = box.send("digest", "Weekly reading list updated.", key="reading", source="notes", now=base_time + timedelta(minutes=20))
    print(f"tier digest      : action={d6.action} reason={d6.reason}")

    d7 = box.send("log", "Heartbeat check passed.", key="hb-0900", source="health", now=base_time + timedelta(minutes=25))
    print(f"tier log         : action={d7.action} reason={d7.reason}")

    # Quiet hours check on the next day at 23:30 (fresh daily cap)
    late_night = datetime(2026, 12, 2, 23, 30, 0, tzinfo=timezone(timedelta(hours=8)))
    d8 = box.send("single", "Package arrived at front desk.", key="pkg-1", source="home", now=late_night)
    print(f"quiet hours single: action={d8.action} reason={d8.reason}")

    d9 = box.send("now", "Smoke sensor triggered in kitchen.", key="smoke-1", source="home", now=late_night)
    print(f"quiet hours now  : action={d9.action} reason={d9.reason}")
    print()

    # 2. Digest flush to FileAdapter
    print("=== 2. Flush digest queue via FileAdapter ===")
    delivered_file = work_dir / "delivered.jsonl"
    file_box = Outbox(config=config, adapter=FileAdapter(delivered_file))
    print(f"pending digest items before flush: {len(file_box.pending_digest())}")
    d_digest = file_box.flush_digest(title="Morning Briefing", now=late_night + timedelta(hours=9))
    print(f"digest flush     : action={d_digest.action if d_digest else 'none'} file={delivered_file.name}")
    print(f"file lines written: {len(delivered_file.read_text(encoding='utf-8').splitlines())}")
    print()

    # 3. Delivery failure -> retry queue -> flush -> max_retries cap
    print("=== 3. Failure retry queue and flush retry cap ===")
    flaky = FlakyDemoAdapter(fail_plan={"recover-msg": 2, "always-fail": 99})
    retry_box = Outbox(
        config=OutboxConfig(state_dir=work_dir / "state_retry", max_retries=2),
        adapter=flaky,
    )
    r1 = retry_box.send("now", "Transient outage alert.", key="recover-msg", now=base_time)
    r2 = retry_box.send("now", "Unreachable endpoint alert.", key="always-fail", now=base_time)
    print(f"initial send     : recover-msg={r1.action}, always-fail={r2.action}, queue={len(retry_box.pending_retries())}")

    f1 = retry_box.flush(now=base_time + timedelta(minutes=1))
    print(f"flush #1         : attempted={f1.attempted} sent={f1.sent} still_pending={f1.still_pending} exhausted={f1.exhausted}")

    f2 = retry_box.flush(now=base_time + timedelta(minutes=2))
    print(f"flush #2         : attempted={f2.attempted} sent={f2.sent} still_pending={f2.still_pending} exhausted={f2.exhausted}")
    print()

    # 4. Inspect JSONL ledger
    print("=== 4. JSONL ledger sample ===")
    ledger_rows = box.read_ledger()
    print(f"main ledger total lines: {len(ledger_rows)}")
    for row in ledger_rows[:3]:
        print(" ", json.dumps(row, ensure_ascii=False))
    print()

    # 5. Bypass scanner (guard.py)
    print("=== 5. Bypass scan (guard.py) ===")
    sample_repo = work_dir / "sample_scripts"
    sample_repo.mkdir(parents=True, exist_ok=True)
    (sample_repo / "good_worker.py").write_text(
        'from outbox import Outbox\n'
        'box = Outbox()\n'
        'box.send("single", "Backup done")\n',
        encoding="utf-8",
    )
    (sample_repo / "rogue_worker.py").write_text(
        'import urllib.request\n'
        'URL = "https://hooks.slack.com/services/T000/B000/DEMO"\n'
        'def notify():\n'
        '    return URL\n',
        encoding="utf-8",
    )
    findings = scan_directory(sample_repo)
    print(f"scanned {sample_repo.name}: {len(findings)} bypass(es) found")
    for item in findings:
        print(f"  {item.file}:{item.line}: [{item.pattern}] {item.snippet}")


if __name__ == "__main__":
    main()
