# Single-Message Status Board

[中文说明](README.zh-CN.md)

`status_board` maintains one live status card in a chat channel instead of sending a new message on every task update. It tracks three sections in a single message (dispatched tasks, quotas, and pending decisions), edits that message in place when content changes, and withdraws or collapses the card once all work finishes.

## What it solves

Background scripts and agent workers often flood chat channels with start, progress, and completion alerts. Keeping state in one card cuts channel noise while preserving a live view of:

- Dispatched tasks (`queued`, `running`, `blocked`, `done`, `failed`, `cancelled`) with owner, progress, and notes.
- Quotas with usage bars, threshold levels (`ok`, `warn`, `critical`, `exhausted`), and reset times.
- Pending decisions with summary text, short options, requester, urgency, and due time.

Completed tasks and resolved decisions move out of the active board into a local JSONL archive (`*.archive.jsonl`) after a configurable retention period. When no active tasks, pending decisions, or quota alerts remain, `sync` deletes the live card (or collapses it in place if deletion is disabled or unsupported by the channel).

## Repository layout

```text
.
├── README.md
├── README.zh-CN.md
├── docs/
│   ├── schema.md
│   └── schema.zh-CN.md
├── tools/
│   └── status_board/
│       ├── __init__.py
│       ├── __main__.py
│       ├── models.py       # Data structures and config validation
│       ├── store.py        # Atomic JSON state store + JSONL archive
│       ├── lifecycle.py    # Auto-sweep and idle-card retirement rules
│       ├── renderer.py     # Bilingual card renderer + content hashing
│       ├── adapters.py     # Channel adapters and platform payload builders
│       ├── board.py        # StatusBoard controller and sync state machine
│       └── cli.py          # Command-line interface
└── tests/
    ├── test_models_and_store.py
    ├── test_lifecycle.py
    ├── test_renderer.py
    ├── test_board_sync.py
    ├── test_adapters.py
    └── test_cli.py
```

## Requirements

Python 3.9 or newer. The package uses only the Python standard library and needs no third-party packages.

## Quick start (CLI)

Run every command on this page from the `tools/status-board` folder of the repository:

```bash
cd tools/status-board
```

The commands below store local state in `~/your-space/board_state.json` and write a live preview card to `~/your-space/board_preview.md`.

```bash
# 1. Initialize a board
python3 -m tools.status_board --state ~/your-space/board_state.json init \
  --board-id ops-daily --lang en --retire-mode delete

# 2. Add a dispatched task, a quota gauge, and a pending decision
python3 -m tools.status_board --state ~/your-space/board_state.json task-set \
  --id t-101 --title "Build weekly release bundle" --owner alex --status running --progress 45%

python3 -m tools.status_board --state ~/your-space/board_state.json quota-set \
  --id pool-a --label "Model Pool A" --used 42 --limit 100 --unit req --reset-at "00:00 UTC"

python3 -m tools.status_board --state ~/your-space/board_state.json decision-add \
  --id d-201 --title "Switch staging to v2 config?" --options Approve Defer --requester maya --urgency urgent

# 3. Sync to the local file preview adapter (posts the card once)
python3 -m tools.status_board --state ~/your-space/board_state.json sync \
  --adapter file --preview-file ~/your-space/board_preview.md

# 4. Update progress and sync again (edits the same card in place)
python3 -m tools.status_board --state ~/your-space/board_state.json task-set \
  --id t-101 --progress 90%
python3 -m tools.status_board --state ~/your-space/board_state.json sync \
  --adapter file --preview-file ~/your-space/board_preview.md

# 5. Finish the task and resolve the decision (sweeps items and withdraws the card)
python3 -m tools.status_board --state ~/your-space/board_state.json task-done --id t-101 --note "uploaded"
python3 -m tools.status_board --state ~/your-space/board_state.json decision-resolve --id d-201 --resolution Approve
python3 -m tools.status_board --state ~/your-space/board_state.json sync \
  --adapter file --preview-file ~/your-space/board_preview.md
```

To inspect payloads for chat platforms without sending anything over the network:

```bash
python3 -m tools.status_board --state ~/your-space/board_state.json render --format markdown
python3 -m tools.status_board --state ~/your-space/board_state.json render --format slack --channel sample-channel
python3 -m tools.status_board --state ~/your-space/board_state.json render --format feishu
python3 -m tools.status_board --state ~/your-space/board_state.json render --format telegram --channel sample-chat
```

## Python usage

```python
from tools.status_board import BoardConfig, MemoryAdapter, StatusBoard

board = StatusBoard(
    "~/your-space/board_state.json",
    default_config=BoardConfig(language="en", retire_mode="delete"),
)
adapter = MemoryAdapter()

board.upsert_task("t-1", title="Sync nightly index", owner="alex", status="running", progress="30%")
board.set_quota("pool-a", label="Model Pool A", used=85, limit=100, unit="req")
board.add_decision("d-1", title="Approve schema migration?", options=["Yes", "Wait"], requester="maya")

result = board.sync(adapter)
print(result.action, result.message_id)  # posted msg-1
```

To connect a real chat service, implement the three methods on `ChatAdapter` (`post`, `update`, `delete`) or point `WebhookAdapter` at your own local bridge endpoint (for example `https://example.invalid/hooks/board`). See [docs/schema.md](docs/schema.md) for the state format, sync state machine, and adapter contract.

## Sync and auto-cleanup rules

1. Content hashing skips duplicate edits. `content_hash` covers the title, language, collapsed flag, and rendered sections, ignoring timestamp-only changes.
2. Missing messages recover automatically. If `adapter.update()` raises `MessageNotFoundError`, `sync` posts a replacement card and stores the new `message_id`.
3. Completed items archive on schedule. Tasks in `done`, `failed`, or `cancelled` and decisions in `resolved` or `dismissed` move to `*.archive.jsonl` once `done_retention_seconds` or `decision_retention_seconds` elapses (default `0` seconds for immediate sweep). Set `keep_failed_tasks=True` to keep failed tasks visible until handled.
4. Idle cards retire automatically. When no tasks or decisions remain and quotas are healthy (`ok`), `sync` follows `retire_mode`:
   - `delete` (default): calls `adapter.delete(message_id)` and clears the saved cursor. Falls back to `collapse` if the adapter raises `DeleteNotSupportedError`.
   - `collapse`: replaces the live card with a single "All Clear" summary card.
   - `keep`: leaves the empty board visible.
5. Quota alerts keep the card open. If any quota is in `warn`, `critical`, or `exhausted` state and `keep_card_on_quota_alert=True`, the card stays live until the quota recovers.

## Running tests

```bash
python3 -m unittest discover -s tests -v
```

## Boundaries

- Local JSON files store state and archive history; the package does not bundle a database or scheduler daemon.
- `WebhookAdapter` uses `urllib.request` with no built-in credential store. Supply authentication headers through your own environment variables or secret manager.
- Platform builders (`build_slack_payload`, `build_feishu_card`, `build_telegram_payload`) produce JSON dicts only; sending them to a vendor API requires your own adapter or gateway.
