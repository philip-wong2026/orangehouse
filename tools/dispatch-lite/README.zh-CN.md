# dispatch-lite（按余量派活与独立验收最小版）

AI 会忘记派活规则、额度底线和验收回避，程序不会：这个本地工具用只追加的任务单把规则锁死。

## 快速上手

进入 `tools/dispatch-lite/`（仅依赖 Python 3.9+ 标准库，不联网，不调用真实模型）：

```bash
cd tools/dispatch-lite
python3 -B demo.py
python3 -B -m unittest discover -s tests -v
```

运行 `python3 -B demo.py` 应看到的输出（每次运行临时目录名不同）：

```text
Demo workspace (fresh temp dir): /tmp/dispatch-lite-demo-xxxxxxxx

=== 1. Reject vague acceptance criteria ===
Exit code: 2
ERROR: Criteria #1 rejected as vague boilerplate: 'looks good'. State a verifiable check (exit code, file path, test result, or exact output).

=== 2. Create task T-001 with concrete criteria ===
Task: T-001 [queued]
  Title:    Generate quota summary report
  Attempts: 0/2 (fails: 0)
  Worker:   - (-)
  Reviewer: - (-)
  Criteria:
    - Output file contains all 4 pool statuses and exits with code 0.

=== 3. Pick worker by quota (skipping below-stop-line and unknown) ===
Selected worker: alpha-backup (family=family-a, remaining=95.00%, stop_line=20.00%)
  Task: T-001
  Candidates:
    - alpha-main (family-a): status=eligible, remaining=80.00%, stop_line=20.00% | eligible (80.00% >= stop line 20.00%)
    - alpha-backup (family-a): status=eligible, remaining=95.00%, stop_line=20.00% | eligible (95.00% >= stop line 20.00%)
    - beta-main (family-b): status=eligible, remaining=60.00%, stop_line=20.00% | eligible (60.00% >= stop line 20.00%)
    - gamma-main (family-c): status=below_stop_line, remaining=12.00%, stop_line=20.00% | remaining 12.00% is below stop line 20.00%
    - delta-unknown (family-d): status=unknown, remaining=unknown, stop_line=20.00% | quota file unreadable or missing (not treated as 0 or 100)
...
=== 8. Retry on fail, then stop for human at max_attempts=2 (T-002) ===
Attempt 1 fail verdict -> status=queued (fails=1/2)
Attempt 2 fail verdict -> status=stopped (fails=2/2)
Stop reason: Reached max attempts (2/2) after fail verdict; stopped for human decision.

=== 9. Reject illegal transition (start on done task) ===
Exit code: 2 | ERROR: Illegal state transition on 'start': done -> working.

...
=== 11. Precheck red flag blocks start (T-003 reads a forbidden path) ===
  RedFlag:  [OPEN/blocking] forbidden_read: read file 'secrets/key.txt' matches forbidden prefix 'secrets/'
Start exit code: 2 | ERROR: Start refused by red-flag gate for T-003: ...

=== 12. Strong-matter gate + approve resume (T-004) ===
Start exit code: 2 | ERROR: Strong-matter gate: matched [花钱]; stopped for approval. Run 'approve T-004 --action resume' to continue.
Task: T-004 [queued]
  Strong:   花钱 (approved)
T-004 started after approval; adapter artifact: /tmp/dispatch-lite-demo-xxxxxxxx/work-T-004-a1/T-004-attempt-1-artifact.md

=== 13. Negation is not strong matter (T-005) + patrol diagnosis ===
T-002  [stopped]  Attempts exhausted after fail verdicts.
  Suggestion: switch_line | Approve resume to grant one more attempt ...

=== 14. Task list and append-only ledger summary ===
T-001  done      attempt=1/2  worker=alpha-backup  reviewer=text-main  redflags=0  Generate quota summary report
T-002  stopped   attempt=2/2  worker=alpha-backup  reviewer=text-main  redflags=0  Verify edge-case parser output
T-003  queued    attempt=0/2  worker=-  reviewer=-  redflags=2  Summarize a secret file
T-004  done      attempt=1/2  worker=alpha-main  reviewer=text-main  redflags=0  Buy a test domain
T-005  working   attempt=1/2  worker=alpha-main  reviewer=-  redflags=0  Local report only
Append-only ledger file: /tmp/dispatch-lite-demo-xxxxxxxx/tasks.jsonl (27 events)

Demo completed successfully.
```

运行 `python3 -B -m unittest discover -s tests -v` 应看到末尾汇总：

```text
Ran 29 tests in 5.5s

OK
```

也可以直接用自带示例配置查看按余量选池的结果：

```bash
python3 -B dispatch.py pick --config config.example.json
```

## 安全硬规定

本程序只调用配置里指定的各家官方命令行程序（或自带的离线假执行器），绝不读取、保存或转发任何登录密钥、会话凭据或令牌：

- 配置文件中如果出现 `api_key`、`token`、`secret`、`password`、`cookie`、`credential`、`authorization` 等字段，加载时直接拒绝。
- 启动适配器子进程前，会过滤掉环境变量中的密钥类变量。
- 默认仍是离线假执行器。接入真实环境时，在自己的配置里把适配器命令换成各家官方命令行程序（写法见下文「接真实执行线」），登录态由官方程序自行维护，本工具不碰密钥。

## 固定状态机与只追加台账

任务存放在单个本地 JSONL 台账文件（默认 `tasks.jsonl`）。每次写入只向文件末尾追加一条事件记录，从不修改或删除历史行。

```text
queued -> working -> review -> done
  |                   |
  |                   +-> queued   (verdict 为 fail 且未达尝试上限)
  |                   +-> stopped  (verdict 为 fail 且达到上限，或为 unclear，停下等人)
  +-> stopped  (强事闸门：命中强事词且未获批准)
stopped -> queued  (approve --action resume 批准继续)
```

任何非法状态跳转都会被拒绝（退出码 2），台账保持原样。红标、强事命中、批准记录也都是台账事件，`show` 能看到全过程。

## 必败单预检（红标）

建单时自动预检，只标红、不拦单。`new` 新增可选字段：`--description`（任务说明）、`--read-file`（要读的输入文件，可重复）、`--artifact-path`（计划产物路径）、`--worker`（意向执行线）。三类红标：

- 引用沙箱禁读路径：`--read-file` 或说明里出现 `sandbox.forbidden_read` 的前缀（阻塞）。
- 纯文字线缺要读文件：意向线标了 `text_only`、任务没登记 `--read-file`、说明里却有文件路径（阻塞；开工时按实际执行线复检，换非纯文字线则自动解除）。
- 产物父目录不存在（可自动修：`start` 时自动建目录并记修复事件）。

`start` 时有未解决的阻塞红标直接拒绝开工并说明原因；可自动修的当场修好再放行。红标在 `show` 和 `list`（`redflags=` 计数）里可见。

## 强事闸门与批准通道

配置 `strong_matter.keywords` 列强事词（花钱、注册、登录、对外发布、删除、改网络等），`negation_window` 是回看否定词的字符数。建单时对标题加说明加验收标准做判定：命中强事词但紧邻文本带「不/没/无/禁止/别/不用」等否定（如「不花钱」）的不算强事。强事任务 `start` 时被闸门转入 `stopped` 并记录命中的词，只能经批准继续：

```bash
python3 -B dispatch.py approve T-004 --action resume   # 批准继续，重新排队
python3 -B dispatch.py approve T-004 --action stop     # 确认终止
```

批准事件记录渠道（默认 `cli`）和时间；`resume` 在尝试次数已满时自动多给一次额度。普通 `start` 绕不过强事闸门。命令行批准是按钮批准的兜底通道，接入聊天按钮时把渠道名换成对应来源即可。

## 沙箱配置

配置 `sandbox` 两项：

- `allowed_write_roots`：允许交付产物的根目录列表。`deliver` 时产物不在任何根内直接拒收。留空表示不限制。
- `forbidden_read`：禁读路径前缀列表，预检据此标红。

相对路径按配置文件所在目录解析。示例配置默认允许写入本目录、禁读 `secrets/`、`private/`、`~/.ssh/`，接入真实环境时按自己的目录改。

## 巡查诊断

`patrol` 扫描 `stopped` 和多次 `fail` 的任务，按红标、强事标记、失败次数给出诊断与建议（等批准／收窄重派／换线），只出报告不改状态、不调模型：

```bash
python3 -B dispatch.py patrol
python3 -B dispatch.py patrol --json
```

## 接真实执行线

适配器契约不变：命令在 stdout 输出一个 JSON 对象。官方命令行程序（如 `claude -p`、`codex exec`）的输出格式各异，中间加一层小包装脚本把输出整理成契约 JSON 即可。示例配置里的 `official-cli-example` 池就是这个形态（余量文件刻意缺失，状态 `unknown`，不会被误派）：

```json
"worker_command": ["python3", "-B", "official_cli_wrapper.py", "--cli", "claude",
  "--task-id", "{task_id}", "--title", "{title}", "--attempt", "{attempt}", "--out-dir", "{work_dir}"]
```

包装脚本的职责：调用官方程序、把产物写到 `--out-dir`、打印 `{"artifact_path": ..., "raw_output_path": ..., "summary": ...}`。登录态和密钥由官方程序自己维护；本工具启动子进程前会过滤密钥类环境变量，配置里出现密钥字段直接拒绝加载。纯文字线（只能出文字、不能开文件的模型）在池配置里标 `"text_only": true`，预检会据此拦下没登记输入文件的单。

## 子命令说明

| 子命令 | 强制规则 |
| --- | --- |
| `new --title ... --criteria ... [--description ...] [--read-file PATH] [--artifact-path PATH] [--worker POOL]` | 必须填写具体、可核查的验收标准，空话或空白直接拒收。建单同时跑必败单预检与强事判定：问题只标红不拦单，红标与强事命中写进台账。 |
| `pick [--task ID]` | 读取配置里每家的余量 JSON。文件读不到或格式损坏时标记为 `unknown`（既不当作 0，也不当作满）；低于停手线或 `unknown` 都不派，只从达标的池子里选余量最高的一家。 |
| `start <ID> [--worker POOL] [--run-adapter]` | 依次过三道闸：目标池余量达标、红标闸（阻塞红标拒绝开工，可自动修的当场修）、强事闸（强事任务转 `stopped` 等批准）。全过才转入 `working`。加 `--run-adapter` 时调用配置里的干活适配器命令。 |
| `deliver <ID> --artifact PATH --raw-output FILE` | 状态从 `working` 转入 `review`。成果路径和原始输出文件缺一不可，路径不存在或文件内容为空一律拒收；配置了沙箱写入根时，产物不在根内也拒收。同时记录原始输出文件的 SHA-256 校验值。 |
| `review-pick <ID> [--run-adapter]` | 从不同模型家族中按余量选验收方，干活方同一模型家族永远不能验自己的活。 |
| `verdict <ID> --result pass\|fail\|unclear --note ...` | 再次校验验收方与干活方不属于同一模型家族。`pass` 转入 `done`；`fail` 在未达上限时退回 `queued` 重做，超过次数转入 `stopped` 停下等人；`unclear` 直接转入 `stopped` 交由人工判断。 |
| `approve <ID> --action resume\|stop [--channel NAME] [--note ...]` | 批准通道：处理 `stopped` 任务。`resume` 重新排队（次数已满时多给一次额度，强事任务同时解除闸门）；`stop` 确认终止。批准渠道与时间记入台账。 |
| `patrol [--json]` | 巡查诊断：列出 `stopped` 与多次 `fail` 的任务，给出等批准／收窄重派／换线建议。只出报告，不改状态。 |
| `show <ID> [--json]` | 查看单个任务的当前状态、红标、强事标记和完整只追加事件记录。 |
| `list [--status STATUS] [--json]` | 列出台账里的任务，支持按状态筛选，含未解决红标计数。 |

## 目录文件

- `dispatch.py`：主程序与核心逻辑。
- `config.example.json`：示例配置文件，指向示例余量目录和两个假执行器。
- `quotas/`：示例余量 JSON（`alpha-main`、`alpha-backup`、`beta-main`、`gamma-main`、`text-main`；刻意不放 `delta-unknown.json` 与 `official-cli-example.json`，用来演示读不到余量时的 `unknown` 处理）。
- `fake_worker.py`：固定输出的离线假干活执行器。
- `fake_reviewer.py`：固定输出的离线假验收执行器。
- `demo.py`：全流程离线演示脚本，每次运行使用新建临时目录，不删除已有文件。
- `tests/test_dispatch.py`：单元测试与命令行集成测试。
- `tests/test_overhaul.py`：强事闸门、必败单预检、沙箱、批准通道与巡查诊断的测试。
- `tests/test_fresh_copy.py`：把 `tools/dispatch-lite/` 复制到新建临时目录，在独立副本里运行 `demo.py` 和单元测试。
