# 每日早报（`daily-brief`）

[English README](README.md)

`daily-brief` 每天在固定时间扫描本地工作区里的任务和日志，拼出一条早报，只讲三件事：过去 24 小时的产出、当前卡点、需要拍板的事。逢周日自动附上一份 7 天周账，汇总本周完成项、未解卡点、工时、支出与预算余量，以及和上周的增减对比。

程序只用 Python 3 标准库，不联网、不装第三方包，并按日期记录运行状态，同一天重复触发不会发出两条早报。

## 快速试用

本页命令都在仓库的 `tools/daily-brief` 目录里运行：

```bash
cd tools/daily-brief
```

需要 Python 3.9 及以上版本，不用安装依赖。

仓库自带了一份示例工作区（`examples/sample_workspace`）。用下面的命令预览一个周日早上（`2026-03-08`）的中文早报，`--dry-run` 只打印不写文件：

```bash
python3 -m tools.daily_brief --workspace examples/sample_workspace --as-of 2026-03-08 --lang zh --dry-run
```

运行输出：

```markdown
# 每日早报 | 2026-03-08 (周日) 08:30
概览：过去产出 2 项｜卡点 2 项｜待拍板 2 项

## 1. 过去一天产出
- [Docs] Update local setup notes @Sam
- [Infra] Publish v0.2 backup script @Alex：Added checksum check and local rotation

## 2. 当前卡点
- [HomeOps] Sync sensor data from living room node @Lin（已卡 3 天 [超时]）：USB serial cable drops connection after sleep
- [Docs] Confirm icon license for diagram export @Lin（已卡 1 天）：Waiting on upstream license file

## 3. 要拍板的事
- [Infra] Choose backup retention window（截止 2026-03-09）：Pick default retention before turning on nightly snapshots｜选项：14 days / 30 days / 90 days
- [HomeOps] Move weekly sync to Sunday evening：Pick 19:00 or 20:00

## 周账（2026-03-02 ~ 2026-03-08）
- 本周产出：4 项（较上周 +3 项）
  - 按项目：HomeOps 2，Docs 1，Infra 1
- 卡点与拍板：当前卡点 2 项（超时 1 项），本周已拍板 1 项，待拍板 2 项
- 投入工时：8.5 小时（较上周 +3.5h）
  - 工时分布：Infra 7h，HomeOps 1.5h
- 本周支出：$74.90（较上周 +$45.90）；预算 $200.00（剩余 $125.10）
  - 支出分类：API $32.40，Hardware $24.00，Cloud $18.50
```

换成周六（`2026-03-07`）运行，正文只出每日三段，不附周账：

```bash
python3 -m tools.daily_brief --workspace examples/sample_workspace --as-of 2026-03-07T20:00:00+08:00 --lang zh --dry-run
```

## 接到你自己的工作区

在你的工作目录（比如 `~/your-space`）里放下面任意几个文件就行，缺哪个文件就跳过哪一块，不会报错：

- `brief.config.json`：设置语言（`zh` 或 `en`）、时区偏移、默认发送时刻、币种、周预算、每段条数上限。
- `tasks.json`：结构化任务清单，记录状态（`done`、`blocked`、`needs_decision`、`in_progress`、`todo`）、完成时间、卡点原因、拍板选项和截止日。
- `logs/YYYY-MM-DD.md`：按天写的 Markdown 日志，支持 `- [x]`（完成）、`- [!]`（卡点）、`- [?]`（待拍板），也支持在「产出」「卡点」「待拍板」小节下直接写普通列表项。
- `ledger.json`：按日期记录的工时和收支，周日生成周账时自动汇总。

字段说明见 [docs/data-format.md](docs/data-format.md)。

## 常用命令

正式生成并归档当天的早报（默认写入 `~/your-space/briefs/YYYY-MM-DD.md`，并在 `.daily_brief_state.json` 里登记日期）：

```bash
python3 -m tools.daily_brief --workspace ~/your-space --lang zh
```

输出纯文本单条汇总，方便用管道接给你自己的提醒脚本：

```bash
python3 -m tools.daily_brief --workspace ~/your-space --lang zh --format text
```

输出结构化 JSON，并忽略当天已生成记录强制重跑：

```bash
python3 -m tools.daily_brief --workspace ~/your-space --format json --force
```

在非周日临时带上周账，或在周日临时关闭周账：

```bash
python3 -m tools.daily_brief --workspace ~/your-space --include-weekly --dry-run
python3 -m tools.daily_brief --workspace ~/your-space --no-weekly --dry-run
```

## 固定时间自动运行

[docs/scheduling.md](docs/scheduling.md) 提供了 `cron`、macOS `launchd` 和 Linux `systemd` 三种定时模板，把示例里的 `~/your-space` 换成你自己的目录路径就能用。程序会按日期防重，电脑从休眠醒来补跑或手动多点一次，当天也不会重复发送。

## 目录结构

```text
tools/
  daily_brief/
    cli.py         # 命令行入口、试跑、防重与归档输出
    config.py      # 配置读取与参数校验
    collector.py   # 读取 tasks.json、按日 Markdown 日志和 ledger.json
    analyzer.py    # 24 小时产出筛选、卡点超时计算、拍板排序与周日周账汇总
    formatter.py   # 中英文 Markdown、纯文本、JSON 渲染
    state.py       # 按日防重状态与归档写入
examples/
  sample_workspace/
docs/
  data-format.md
  scheduling.md
tests/
  test_collector.py
  test_analyzer.py
  test_formatter.py
  test_cli.py
```

## 运行测试

```bash
python3 -m unittest discover -s tests -v
```

## 边界说明

- 只读本地文件，不内置任何聊天软件或邮件发信代码；推送动作留给你自己的脚本处理，避免在代码库里碰密钥和网络。
- 时区使用固定偏移量（如 `+08:00`），不依赖外部时区库。
- 如果同一件事同时写在 `tasks.json` 和当天 Markdown 日志里，会按项目名加标题去重，避免重复计数。
