# State Schema and Adapter Protocol

[中文文档](schema.zh-CN.md)

This document defines the on-disk state file, archive records, sync state transitions, and the adapter interface used by `tools.status_board`.

## State file (`board_state.json`)

The store writes JSON atomically through a temporary file in the same directory and `os.replace`, protected by an advisory lock file (`board_state.json.lock`).

```json
{
  "schema_version": 1,
  "config": {
    "board_id": "ops-daily",
    "title": "",
    "language": "en",
    "section_order": ["tasks", "quotas", "decisions"],
    "done_retention_seconds": 0,
    "decision_retention_seconds": 0,
    "keep_failed_tasks": false,
    "retire_mode": "delete",
    "retire_when_no_active_work": true,
    "keep_card_on_quota_alert": true,
    "max_tasks_shown": 12,
    "max_decisions_shown": 8,
    "max_chars": 3500
  },
  "cursor": {
    "message_id": "msg-1",
    "content_hash": "8a4f2d1e9b0c7a12",
    "revision": 3,
    "collapsed": false,
    "last_synced_at": "2026-06-01T10:05:00Z"
  },
  "tasks": [],
  "quotas": [],
  "decisions": [],
  "archived_count": 0,
  "updated_at": "2026-06-01T10:05:00Z"
}
```

### Section item fields

- `tasks`: `id`, `title`, `owner`, `status` (`queued` | `running` | `blocked` | `done` | `failed` | `cancelled`), `progress`, `note`, `priority` (`normal` | `high`), `created_at`, `updated_at`, `completed_at`.
- `quotas`: `id`, `label`, `used`, `limit`, `unit`, `reset_at`, `warn_threshold` (default `0.8`), `critical_threshold` (default `0.95`), `updated_at`. Computed levels: `ok`, `warn`, `critical`, `exhausted`.
- `decisions`: `id`, `title`, `summary`, `options` (list of strings), `requester`, `urgency` (`normal` | `urgent`), `status` (`pending` | `resolved` | `dismissed`), `resolution`, `due_at`, `created_at`, `resolved_at`.

## Archive file (`*.archive.jsonl`)

Every swept item and card retirement appends one JSON line to `<state_stem>.archive.jsonl`:

- `{"kind": "task", "board_id": "...", "archived_at": "...", "item": {...}}`
- `{"kind": "decision", "board_id": "...", "archived_at": "...", "item": {...}}`
- `{"kind": "card_retired", "board_id": "...", "mode": "delete", "message_id": "...", "archived_at": "..."}`

## Sync state transitions

| Condition | Saved `message_id` | Adapter call | Result `action` |
|---|---|---|---|
| Idle (no active work or quota alerts) | `None` | none | `idle` |
| Active work exists | `None` | `post(card)` | `posted` |
| Active work, same `content_hash`, not collapsed, `force=False` | set | none | `noop` |
| Active work, content changed or `force=True` | set | `update(id, card)` | `updated` |
| Active work, `update` raises `MessageNotFoundError` | set | `post(card)` | `recreated` |
| Idle, `retire_mode="delete"` | set | `delete(id)` | `deleted` |
| Idle, `retire_mode="delete"`, `delete` raises `DeleteNotSupportedError` | set | `update(id, collapsed_card)` | `collapsed` |
| Idle, `retire_mode="collapse"` | set | `update(id, collapsed_card)` | `collapsed` |
| Idle, `retire_mode="keep"` | set | `update(id, card)` | `updated` |

## ChatAdapter contract

Implement `tools.status_board.ChatAdapter` to wire a new chat provider:

- `post(card: RenderedCard) -> str`: create one message and return its platform message ID.
- `update(message_id: str, card: RenderedCard) -> None`: edit the message in place. Raise `MessageNotFoundError` if the message no longer exists.
- `delete(message_id: str) -> None`: delete the message. Raise `DeleteNotSupportedError` if the platform does not permit deletion.

`WebhookAdapter` expects a simple HTTP JSON gateway at `base_url`:

- `POST {base_url}` returns `2xx` with `{"message_id": "..."}`.
- `PATCH {base_url}/{message_id}` returns `2xx`, or `404` when the message is missing.
- `DELETE {base_url}/{message_id}` returns `2xx`, `404` (treated as already removed), or `405` (mapped to `DeleteNotSupportedError`).
