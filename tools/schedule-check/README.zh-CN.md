# schedule-check（定时程序每周复查）

AI 帮人配完后台定时任务后会忘记回头检查，这个程序每周按固定清单逐个核对所有已登记的定时程序，把问题排在最前面输出一页 Markdown 报告。

## 快速上手

环境只需 Python 3.9+ 标准库，进到 `tools/schedule-check/` 目录就能直接运行演示：

```bash
cd tools/schedule-check
python3 -B demo.py --lang zh
```

应看到的输出（演示只读 `examples/` 下的虚构配置和日志，不碰本机系统；最后一行打印 `schedule_check.py` 的真实退出码）：

```markdown
# 定时程序每周复查报告

- 复查时间：2026-12-01 12:00 UTC
- 概览：共 9 个定时程序｜正常 2｜需处理 6｜已停用 1
- 结论：发现问题（退出码 1）

## 需要处理的问题（6）

| 程序 | 来源 | 问题类型 | 说明 |
| --- | --- | --- | --- |
| `com.example.broken-config` | `launchd/com.example.broken-config.plist` | 配置错误 | Cannot parse plist: mismatched tag: line 8, column 2 |
| `com.example.missing-sync` | `launchd/com.example.missing-sync.plist` | 程序缺失 | scripts/missing_sync.py (not found) |
| `com.example.weekly-digest` | `launchd/com.example.weekly-digest.plist` | 超时未跑 | 应于 2026-11-30 09:00 UTC 运行，上次运行在 15天2小时前 |
| `cron:export-notes` | `crontab.txt:8` | 上次失败 | 2026-12-01T07:30:19Z [FAILED] exit_code=1 target folder is read-only |
| `cron:archive-photos` | `crontab.txt:11` | 结果不知道 | 未找到状态文件或日志记录（不按正常放行） |
| `cron:daily_backup` | `crontab.txt:14` | 配置错误 | Line 14: invalid cron schedule '99 25 * * *' (value out of range in '99') |

## 全部已登记定时程序（9）
...
[demo] schedule_check.py exit code: 1
```

运行全部单元测试：

```bash
python3 -B -m unittest discover -s tests -v
```

## 检查哪些项目

程序读取 `--launchd-dir` 里的 macOS `.plist` 文件和 `--crontab` 里的文本文件，逐条做四项核查：

1. 配置能不能读懂：校验 launchd 的 XML/二进制 plist（检查 `Label`、`Program`/`ProgramArguments` 和时间计划字段），以及标准 5 段 cron 表达式和 `@hourly`/`@daily`/`@weekly`/`@monthly`/`@yearly`/`@reboot` 快捷写法。
2. 指向的程序在不在：提取命令中的可执行文件或脚本路径（支持 `env` 前缀、`python3`/`sh` 等解释器和重定向符号），核对目标文件是否真实存在且不是目录。
3. 上次运行结果：读取用户指定的状态文件（`--status-file`）、日志目录（`--log-dir`）或 plist 中的 `StandardOutPath`/`StandardErrorPath`。读不到记录或日志里没有明确成败标记时，报告一律写「不知道」并列入问题清单，不猜成正常。
4. 有没有超时没跑：根据 `StartInterval`、`StartCalendarInterval` 或 cron 规则算出最近一次应运行时间，扣掉宽限时间（`--grace-minutes`，默认 30 分钟），若上次运行早于该时间点就报超时。在 plist 中标记了 `Disabled: true` 的停用任务只列在总表里，不报异常。

## 接到你自己的目录

用参数显式传入配置目录、状态文件和日志位置：

```bash
python3 -B schedule_check.py \
  --launchd-dir ~/your-space/schedules/launchd \
  --crontab ~/your-space/schedules/crontab.txt \
  --status-file ~/your-space/state/schedule-status.json \
  --log-dir ~/your-space/logs \
  --base-dir ~/your-space \
  --lang zh \
  --output ~/your-space/reports/weekly-schedules.md
```

常用参数：

- `--launchd-dir PATH`：存放 `.plist` 配置的目录，可重复传入多个。
- `--crontab PATH`：crontab 文本文件，可重复传入。任务行正上方写 `# job: <名称>` 可固定任务名。
- `--status-file PATH`：记录上次结果的 JSON 状态文件，可重复传入。
- `--log-dir PATH`：按任务名存放 `<任务名>.json`、`<任务名>.status.json` 或 `<任务名>.log` 的目录，可重复传入。
- `--base-dir PATH`：解析相对脚本路径和相对日志路径时的根目录，默认当前目录 `.`。
- `--now ISO8601`：指定复查基准时间（如 `2026-12-01T12:00:00Z`），方便复现和测试，默认当前 UTC 时间。
- `--grace-minutes N`：到达计划时间后的宽限分钟数，默认 `30`。
- `--lang en|zh`：报告语言，默认 `en`，中文报告传 `zh`。
- `--format markdown|json`：输出格式，默认 `markdown`。
- `--output PATH`：把报告写入指定文件，不传则直接输出到终端。

## 退出码约定

- `0`：所有启用的定时程序都通过了检查。
- `1`：发现至少一项问题（配置错误、程序缺失、上次失败、超时未跑或结果不知道）。
- `2`：命令行参数有误，或传入的输入路径不存在。

## 状态文件与日志格式

JSON 状态文件示例：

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

纯文本日志支持识别 ISO-8601 时间戳以及明确的结果标记（如 `exit_code=0`、`status=failed`、`[OK]`、`[FAILED]` 或 Python `Traceback (most recent call last):`）。日志里没有这些标记时，结果保持「不知道」。

## 使用边界

- 只读取命令行参数明确传入的文件和目录。
- 不调用 `launchctl`，不自动扫描系统目录，不修改也不删除任何文件。
- 仅依赖 Python 3.9+ 标准库，不联网，不安装第三方包。

英文说明见 [README.md](README.md)。
