# 数据结构与通道适配器约定

[English](schema.md)

本文说明 `tools.status_board` 的本地状态文件格式、归档记录、单卡同步状态流转，以及自定义聊天通道适配器的接口要求。

## 状态文件（`board_state.json`）

状态写入采用同目录临时文件配合 `os.replace` 的原子替换，外层用文件锁（`board_state.json.lock`）避免并发写坏文件。

```json
{
  "schema_version": 1,
  "config": {
    "board_id": "ops-daily",
    "title": "",
    "language": "zh",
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

### 三块条目字段

- `tasks`（派活）：`id`、`title`、`owner`、`status`（`queued`、`running`、`blocked`、`done`、`failed`、`cancelled`）、`progress`、`note`、`priority`（`normal`、`high`）、`created_at`、`updated_at`、`completed_at`。
- `quotas`（额度）：`id`、`label`、`used`、`limit`、`unit`、`reset_at`、`warn_threshold`（默认 `0.8`）、`critical_threshold`（默认 `0.95`）、`updated_at`。运行时自动计算等级：`ok`、`warn`、`critical`、`exhausted`。
- `decisions`（等你定的事）：`id`、`title`、`summary`、`options`（字符串列表）、`requester`、`urgency`（`normal`、`urgent`）、`status`（`pending`、`resolved`、`dismissed`）、`resolution`、`due_at`、`created_at`、`resolved_at`。

## 归档文件（`*.archive.jsonl`）

每条被清理的条目或被收走的卡片，都会以一行 JSON 追加写入 `<状态文件名>.archive.jsonl`：

- `{"kind": "task", "board_id": "...", "archived_at": "...", "item": {...}}`
- `{"kind": "decision", "board_id": "...", "archived_at": "...", "item": {...}}`
- `{"kind": "card_retired", "board_id": "...", "mode": "delete", "message_id": "...", "archived_at": "..."}`

## 同步状态流转

| 当前条件 | 本地 `message_id` | 适配器调用 | 返回 `action` |
|---|---|---|---|
| 空闲（无活跃事项且无额度告警） | `None` | 无 | `idle` |
| 有活跃事项 | `None` | `post(card)` | `posted` |
| 有活跃事项，`content_hash` 未变且未折叠且 `force=False` | 已有 | 无 | `noop` |
| 有活跃事项，内容变化或 `force=True` | 已有 | `update(id, card)` | `updated` |
| 有活跃事项，`update` 抛出 `MessageNotFoundError` | 已有 | `post(card)` | `recreated` |
| 空闲且 `retire_mode="delete"` | 已有 | `delete(id)` | `deleted` |
| 空闲且 `retire_mode="delete"`，但 `delete` 抛出 `DeleteNotSupportedError` | 已有 | `update(id, collapsed_card)` | `collapsed` |
| 空闲且 `retire_mode="collapse"` | 已有 | `update(id, collapsed_card)` | `collapsed` |
| 空闲且 `retire_mode="keep"` | 已有 | `update(id, card)` | `updated` |

## ChatAdapter 接口约定

对接新的聊天软件时，实现 `tools.status_board.ChatAdapter` 的三个方法：

- `post(card: RenderedCard) -> str`：发一条新消息并返回平台消息 ID。
- `update(message_id: str, card: RenderedCard) -> None`：原地编辑已有消息；若消息已不存在，抛出 `MessageNotFoundError`。
- `delete(message_id: str) -> None`：撤回或删除已有消息；若平台不支持删消息，抛出 `DeleteNotSupportedError`。

内置的 `WebhookAdapter` 约定本地或自建网关提供以下 HTTP 接口：

- `POST {base_url}`：返回 `2xx` 及 `{"message_id": "..."}`。
- `PATCH {base_url}/{message_id}`：返回 `2xx`；消息不存在时返回 `404`。
- `DELETE {base_url}/{message_id}`：返回 `2xx` 或 `404`（视为已删除）；不支持删除时返回 `405`（映射为 `DeleteNotSupportedError`）。
