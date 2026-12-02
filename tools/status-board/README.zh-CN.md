# 聊天通道单条状态看板

[English](README.md)

`status_board` 在聊天通道里只维护一条实时卡片，不随每次任务变更重复发新消息。卡片按块展示派活、额度和等你定的事，有变化时原地刷新同一条消息，所有事项办完后自动把条目归档并收走卡片。

## 解决什么问题

后台脚本和多代理协作频繁往群里发启动、进度和完成通知，很快会把聊天记录刷屏。把状态集中到同一条卡片里，既能随时看清当前局势，又不会打断对话。单条卡片固定分三块：

- 派活：显示排队、进行中、卡住等状态的任务，附带负责人、进度和备注。
- 额度：用字符进度条显示已用和上限，按阈值自动标出正常、偏紧、告急、用尽，并附重置时间。
- 等你定的事：列出需要人拍板的事项、简述、选项、发起人、紧急程度和截止时间。

任务完成后（`done`、`failed`、`cancelled`）或待定事项拍板后（`resolved`、`dismissed`），超过保留时长就会从活跃看板移到本地归档文件（`*.archive.jsonl`）。当场上没有未完成派活、没有待定事项，且各项额度处于正常水位时，执行 `sync` 会自动收走整条卡片（撤回删除，或原地折叠成已清空提示）。

## 目录结构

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
│       ├── models.py       # 数据模型与配置校验
│       ├── store.py        # 原子写入 JSON 存储与 JSONL 归档
│       ├── lifecycle.py    # 办完条目自动清理与空卡收走规则
│       ├── renderer.py     # 中英卡片渲染与内容哈希计算
│       ├── adapters.py     # 通道适配器与多平台消息结构生成
│       ├── board.py        # StatusBoard 主控制器与单卡同步状态机
│       └── cli.py          # 命令行入口
└── tests/
    ├── test_models_and_store.py
    ├── test_lifecycle.py
    ├── test_renderer.py
    ├── test_board_sync.py
    ├── test_adapters.py
    └── test_cli.py
```

## 运行环境

需要 Python 3.9 及以上版本，只依赖标准库，不用装第三方包。

## 快速上手（命令行）

本页命令都在仓库的 `tools/status-board` 目录里运行：

```bash
cd tools/status-board
```

下面把状态存在 `~/your-space/board_state.json`，用本地文件预览适配器把实时卡片写到 `~/your-space/board_preview.md`。

```bash
# 1. 初始化看板
python3 -m tools.status_board --state ~/your-space/board_state.json init \
  --board-id ops-daily --lang zh --retire-mode delete

# 2. 写入一条派活、一条额度、一条等你定的事
python3 -m tools.status_board --state ~/your-space/board_state.json task-set \
  --id t-101 --title "整理本周发布清单" --owner 小陈 --status running --progress 45%

python3 -m tools.status_board --state ~/your-space/board_state.json quota-set \
  --id pool-a --label "模型额度 A" --used 42 --limit 100 --unit 次 --reset-at "每日 00:00"

python3 -m tools.status_board --state ~/your-space/board_state.json decision-add \
  --id d-201 --title "今晚是否切到新配置" --options 切换 延后 --requester 小周 --urgency urgent

# 3. 首次同步：发出单条卡片
python3 -m tools.status_board --state ~/your-space/board_state.json sync \
  --adapter file --preview-file ~/your-space/board_preview.md

# 4. 更新进度后再同步：原地刷新同一条卡片
python3 -m tools.status_board --state ~/your-space/board_state.json task-set \
  --id t-101 --progress 90%
python3 -m tools.status_board --state ~/your-space/board_state.json sync \
  --adapter file --preview-file ~/your-space/board_preview.md

# 5. 办完派活并拍板待定事项：再次同步自动归档并收走卡片
python3 -m tools.status_board --state ~/your-space/board_state.json task-done --id t-101 --note "已整理完毕"
python3 -m tools.status_board --state ~/your-space/board_state.json decision-resolve --id d-201 --resolution 切换
python3 -m tools.status_board --state ~/your-space/board_state.json sync \
  --adapter file --preview-file ~/your-space/board_preview.md
```

也可以直接把当前看板渲染成不同聊天平台的消息体，方便对接前检查结构：

```bash
python3 -m tools.status_board --state ~/your-space/board_state.json render --format markdown
python3 -m tools.status_board --state ~/your-space/board_state.json render --format feishu
python3 -m tools.status_board --state ~/your-space/board_state.json render --format slack --channel sample-channel
python3 -m tools.status_board --state ~/your-space/board_state.json render --format telegram --channel sample-chat
```

## Python 调用示例

```python
from tools.status_board import BoardConfig, MemoryAdapter, StatusBoard

board = StatusBoard(
    "~/your-space/board_state.json",
    default_config=BoardConfig(language="zh", retire_mode="delete"),
)
adapter = MemoryAdapter()

board.upsert_task("t-1", title="同步夜间索引", owner="小陈", status="running", progress="30%")
board.set_quota("pool-a", label="模型额度 A", used=85, limit=100, unit="次")
board.add_decision("d-1", title="是否开启夜间归档", options=["开启", "暂缓"], requester="小周")

result = board.sync(adapter)
print(result.action, result.message_id)  # posted msg-1
```

接入真实聊天软件时，继承 `ChatAdapter` 实现 `post`、`update`、`delete` 三个方法，或者把 `WebhookAdapter` 指向你自己的网关地址（例如 `https://example.invalid/hooks/board`）。数据结构、同步状态机和适配器约定见 [docs/schema.zh-CN.md](docs/schema.zh-CN.md)。

## 刷新与自动收卡规则

1. 内容没变就不重复编辑。`content_hash` 只对标题、语言、折叠标记和各块正文计算，不会因为更新时间变动去反复改消息。
2. 原消息被删后自动补发。如果通道在 `update` 时抛出 `MessageNotFoundError`，`sync` 会自动重新 `post` 一张新卡并更新本地保存的 `message_id`。
3. 办完条目按时归档。终态任务和已定事项超过 `done_retention_seconds` 或 `decision_retention_seconds` 后会移入 `*.archive.jsonl`（默认 `0` 秒，立即清理）。把 `keep_failed_tasks` 设为 `True` 可以让失败任务留在板上，等人工处理。
4. 全部办完后自动收走整张卡。没有活跃派活和待定事项，且额度全部正常时，按 `retire_mode` 执行：
   - `delete`（默认）：调用 `adapter.delete(message_id)` 删掉卡片并清空游标；如果通道不支持删消息（抛出 `DeleteNotSupportedError`），自动降级为原地折叠。
   - `collapse`：把原卡片编辑成一行已清空提示。
   - `keep`：保留空看板不删除。
5. 额度告警期间不收卡。只要有任一项额度进入偏紧、告急或用尽状态，且 `keep_card_on_quota_alert=True`，卡片会继续保留直到额度恢复正常。

## 运行测试

```bash
python3 -m unittest discover -s tests -v
```

## 使用边界

- 状态和归档存在本地 JSON 与 JSONL 文件中，不内置数据库，也不自带定时守护进程。
- `WebhookAdapter` 直接使用标准库 `urllib.request`，不保管任何密钥或令牌，请求头由调用方自行传入。
- 平台结构生成函数（`build_feishu_card`、`build_slack_payload`、`build_telegram_payload`）只输出 JSON 字典，实际发往外部接口由调用方自己的适配器完成。
