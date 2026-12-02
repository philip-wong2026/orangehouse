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

=== 10. Task list and append-only ledger summary ===
T-001  done      attempt=1/2  worker=alpha-backup  reviewer=beta-main  Generate quota summary report
T-002  stopped   attempt=2/2  worker=alpha-backup  reviewer=beta-main  Verify edge-case parser output
Append-only ledger file: /tmp/dispatch-lite-demo-xxxxxxxx/tasks.jsonl (17 events)

Demo completed successfully.
```

运行 `python3 -B -m unittest discover -s tests -v` 应看到末尾汇总：

```text
Ran 17 tests in 2.5s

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
- 真实调用模型不在本版范围。接入真实环境时，在 `~/your-space` 自己的配置里把 `fake_worker.py` 和 `fake_reviewer.py` 换成各家官方程序，登录态由官方程序自行维护。

## 固定状态机与只追加台账

任务存放在单个本地 JSONL 台账文件（默认 `tasks.jsonl`）。每次写入只向文件末尾追加一条事件记录，从不修改或删除历史行。

```text
queued -> working -> review -> done
                      |
                      +-> queued   (verdict 为 fail 且未达尝试上限)
                      +-> stopped  (verdict 为 fail 且达到上限，或为 unclear，停下等人)
```

任何非法状态跳转都会被拒绝（退出码 2），台账保持原样。

## 子命令说明

| 子命令 | 强制规则 |
| --- | --- |
| `new --title ... --criteria ...` | 必须填写具体、可核查的验收标准，空话或空白直接拒收。 |
| `pick [--task ID]` | 读取配置里每家的余量 JSON。文件读不到或格式损坏时标记为 `unknown`（既不当作 0，也不当作满）；低于停手线或 `unknown` 都不派，只从达标的池子里选余量最高的一家。 |
| `start <ID> [--worker POOL] [--run-adapter]` | 检查状态为 `queued` 且目标池余量达标后转入 `working`。加 `--run-adapter` 时调用配置里的干活适配器命令。 |
| `deliver <ID> --artifact PATH --raw-output FILE` | 状态从 `working` 转入 `review`。成果路径和原始输出文件缺一不可，路径不存在或文件内容为空一律拒收，同时记录原始输出文件的 SHA-256 校验值。 |
| `review-pick <ID> [--run-adapter]` | 从不同模型家族中按余量选验收方，干活方同一模型家族永远不能验自己的活。 |
| `verdict <ID> --result pass\|fail\|unclear --note ...` | 再次校验验收方与干活方不属于同一模型家族。`pass` 转入 `done`；`fail` 在未达上限时退回 `queued` 重做，超过次数转入 `stopped` 停下等人；`unclear` 直接转入 `stopped` 交由人工判断。 |
| `show <ID> [--json]` | 查看单个任务的当前状态和完整只追加事件记录。 |
| `list [--status STATUS] [--json]` | 列出台账里的任务，支持按状态筛选。 |

## 目录文件

- `dispatch.py`：主程序与核心逻辑。
- `config.example.json`：示例配置文件，指向示例余量目录和两个假执行器。
- `quotas/`：示例余量 JSON（`alpha-main`、`alpha-backup`、`beta-main`、`gamma-main`；刻意不放 `delta-unknown.json`，用来演示读不到余量时的 `unknown` 处理）。
- `fake_worker.py`：固定输出的离线假干活执行器。
- `fake_reviewer.py`：固定输出的离线假验收执行器。
- `demo.py`：全流程离线演示脚本，每次运行使用新建临时目录，不删除已有文件。
- `tests/test_dispatch.py`：单元测试与命令行集成测试。
- `tests/test_fresh_copy.py`：把 `tools/dispatch-lite/` 复制到新建临时目录，在独立副本里运行 `demo.py` 和单元测试。
