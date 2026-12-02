# 统一发件口（`tools/outbox`）

AI 跨会话会忘掉发消息的规矩，程序不会；把所有发给主人的消息收进同一个出口 `outbox.py`，由代码统一把关。

`tools/outbox` 只依赖 Python 3.9+ 标准库，不联网、不调用模型、不内置任何真实聊天软件接口。它提供四档分级、同 key 去重、每日条数上限、安静时段、失败重试队列、JSONL 台账、`--dry-run` 预演，以及扫描绕过代码的 `guard.py`。

## 快速上手

进入 `tools/outbox/` 目录，直接运行演示脚本和单元测试：

```bash
cd tools/outbox
python3 -B demo.py
python3 -B -m unittest discover -s tests -v
```

运行 `python3 -B demo.py` 应看到的输出（临时目录路径与 `message_id` 每次不同）：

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

运行 `python3 -B -m unittest discover -s tests -v` 结尾应看到：

```text
----------------------------------------------------------------------
Ran 18 tests in 0.23s

OK
```

## 四档分级与放行规则

调用 `outbox.py` 时必须指定档位：

| 档位 | 含义 | 受安静时段影响 | 受每日上限影响 |
| :--- | :--- | :--- | :--- |
| `now` | 立刻发出 | 不受影响 | 不受影响 |
| `single` | 单独一条发出 | 受影响（转入早报） | 受影响（转入早报） |
| `digest` | 攒进早报队列 | 已在早报 | 已在早报 |
| `log` | 只记台账，不外发 | 不外发 | 不外发 |

每次发送按下面顺序判断：

1. **同 key 时间窗去重**：带 `key` 且在 `dedup_window_seconds`（默认 3600 秒）内已经处理过，直接返回 `deduped`，不重复外发；不传 `key` 不去重。
2. **`log` 与 `digest` 分流**：`log` 只写 `ledger.jsonl`；`digest` 追加到 `digest.jsonl` 等待统一汇总。
3. **安静时段（默认关闭）**：通过 `QuietHours(enabled=True, start="22:00", end="08:00")` 或 `--quiet-hours 22:00-08:00` 开启后，时段内的 `single` 自动攒进早报（`reason=quiet_hours`）。支持跨午夜时段（如 `22:00-08:00`）和同日时段（如 `13:00-15:00`）。`now` 照常立刻发出。
4. **每日条数上限**：`daily_limit`（默认 10 条）按自然日统计 `single` 档发出次数，超出后自动转入早报（`reason=daily_limit_exceeded`），`now` 不受上限拦截。
5. **失败进重试队列与 `flush`**：通道适配器抛出异常时，消息写入 `retry_queue.json`（当 `max_retries > 0`）。之后调用 `flush` 逐条重试，每次失败递增 `retries`，达到 `max_retries` 后移出队列并在台账记 `retry_exhausted`。
6. **JSONL 台账**：每次真实执行都在 `<state_dir>/ledger.jsonl` 追加一行 JSON，记录时间、消息 ID、请求档位、实际动作、原因、通道名、重试次数与错误信息。
7. **`--dry-run` 预演**：命令行加 `--dry-run` 或代码传 `dry_run=True`，只返回判断结果，不调用适配器，也不写台账和状态文件。

## 命令行常用示例

预演判断结果（不写任何文件）：

```bash
python3 -B outbox.py --state-dir ./tmp_state --quiet-hours 22:00-08:00 \
  send --level single --text "每日备份完成" --key backup-daily --dry-run
```

改用本地文件适配器，把发出的消息写入 JSONL 文件：

```bash
python3 -B outbox.py --state-dir ./tmp_state --adapter file \
  --output-file ./tmp_state/delivered.jsonl \
  send --level single --text "每日备份完成" --key backup-daily
```

重试失败队列、汇总发出早报或查看当前积压数：

```bash
python3 -B outbox.py --state-dir ./tmp_state flush
python3 -B outbox.py --state-dir ./tmp_state digest --title "今日早报"
python3 -B outbox.py --state-dir ./tmp_state status
```

## 怎么自己接一个聊天通道

仓库自带两个本地适配器：`ConsoleAdapter`（打印到屏幕）和 `FileAdapter`（追加到本地 JSONL 文件），不包含任何真实聊天软件的接口实现。

需要接真实聊天软件时，在自己的项目里继承 `ChannelAdapter`，实现 `send(message)` 即可。发送失败时抛出 `DeliveryError`，`outbox.py` 会自动接管重试队列和台账：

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


# 实际使用时请从环境变量或密钥库读取地址和令牌，不要写进代码文件。
adapter = MyChatAdapter(endpoint="https://chat.example.invalid/send", token="replace-me")
box = Outbox(config=OutboxConfig(state_dir="./outbox_state"), adapter=adapter)
```

在自己的仓库里跑 `guard.py` 扫描时，把上述自定义适配器文件加入 `--exclude`，其他业务脚本统一只调用 `outbox.py`。

## 用 `guard.py` 扫描绕过发件口的代码

`guard.py` 递归扫描指定目录，按字样清单找出直接调用聊天接口地址的代码，报出文件路径和行号：

```bash
python3 -B guard.py ~/your-space/scripts
python3 -B guard.py ~/your-space/scripts --patterns-file ./custom_patterns.txt
python3 -B guard.py ~/your-space/scripts --pattern "chat.example.invalid/send" --exclude my_chat_adapter.py
```

退出码说明：

- `0`：未发现绕过调用。
- `1`：发现至少一处直接调用聊天接口的代码。
- `2`：目标路径或清单文件出错。

字样清单支持纯文本文件（每行一个字样，`#` 开头为注释）和 JSON 文件（字符串数组或 `{"patterns": [...]}`）。确实需要放行的单行代码可以在行尾加 `# outbox-guard: ignore`。

## 目录文件说明

- `outbox.py`：统一发件口核心逻辑、状态读写、重试与早报汇总、命令行入口。
- `adapters.py`：`ChannelAdapter` 基类、`ConsoleAdapter`、`FileAdapter`、`OutboxMessage`、`DeliveryError`。
- `guard.py`：可配置字样清单的绕过扫描工具与命令行入口。
- `demo.py`：一键运行的端到端演示脚本，每次使用新的临时目录。
- `tests/`：`outbox.py`、`adapters.py`、`guard.py` 的单元测试。
