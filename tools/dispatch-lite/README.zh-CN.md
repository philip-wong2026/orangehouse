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

=== 14. Routing decision, evidence pack, verification stamp (T-006) ===
Picked: alpha-backup (text-main rerouted by capability gate)
Evidence pack: /tmp/dispatch-lite-demo-xxxxxxxx/evidence/T-006-attempt-1.json (11 history events)
Verification stamp: by=text-main tier=independent_review not_verified=[...]

=== 15. Installer queue (T-007) ===
Unreviewed install refused: ERROR: Install refused for T-007: status 'queued' has not passed review.
Target now: new version

=== 16. Gate report ===
Gate report: no observations recorded.

=== 17. Task list and append-only ledger summary ===
T-001  done      attempt=1/2  worker=alpha-backup  reviewer=text-main  redflags=0  Generate quota summary report
T-002  stopped   attempt=2/2  worker=alpha-backup  reviewer=text-main  redflags=0  Verify edge-case parser output
T-003  queued    attempt=0/2  worker=-  reviewer=-  redflags=2  Summarize a secret file
T-004  done      attempt=1/2  worker=alpha-main  reviewer=text-main  redflags=0  Buy a test domain
T-005  working   attempt=1/2  worker=alpha-main  reviewer=-  redflags=0  Local report only
T-006  done      attempt=1/2  worker=alpha-backup  reviewer=text-main  redflags=0  Record simulator run
T-007  done      attempt=1/2  worker=alpha-main  reviewer=text-main  redflags=0  Install app update
Append-only ledger file: /tmp/dispatch-lite-demo-xxxxxxxx/tasks.jsonl (79 events)

Demo completed successfully.
```

运行 `python3 -B -m unittest discover -s tests -v` 应看到末尾汇总：

```text
Ran 59 tests in 9.6s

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
  |          |         |
  |          |         +-> queued   (verdict 为 fail 且次数未满)
  |          |         +-> stopped  (fail 达到上限、同因三轮停，或 unclear，停下等人)
  |          +-> stopped  (便宜检查：执行器退出码 0 却无产出)
  +-> stopped  (强事闸门：命中强事词且未获批准)
stopped -> queued  (approve --action resume 批准继续；同因停须带 --change-note)
```

任何非法状态跳转都会被拒绝（退出码 2），台账保持原样。红标、强事命中、批准记录、分线决定、便宜检查、证据包、停下通知、安装结果也都是台账事件，`show` 能看到全过程。

## 分线四步

`pick` 与验收选池都按四步走，整份决定写进台账（`routing_decision` 事件，`--json` 也能看到）：

1. **核额度**：读每家余量 JSON。`remaining_pct`（或 `remaining`/`limit`）定停手线；可选的 `weekly_remaining_pct`、`five_hour_remaining_pct` 供下面的分档与保护线用；读不到一律 `unknown`（不当 0 也不当满）。设了 `routing.quota_stale_minutes`（示例配置 15）后，超龄读数按保守口径判不可派。
2. **判强事**：分配前先判强事，强事单在决定里先标出来，停下动作仍在 `start` 发生。
3. **判能力**：池子声明 `capabilities`（`text`、`code`、`local`、`install`）。任务需要什么由 `--kind`（`text`/`code`/`install`）、显式 `--needs` 和本机能力措辞（模拟器、录屏、图形界面；否定感知，「不需要模拟器」不强派本机线）共同决定。缺能力的池子被剔除；纯文字活优先给纯文字线；意向线被能力闸改派时，缺什么、命中哪个词都留痕。
4. **分配**：在幸存池里按 `routing.allocation` 选（`quota` 按余量最高，默认；`priority` 按优先级）。周额度分档管每日建单上限：周已用低于 60% 不限，60% 起每日 30 张封顶，85% 起每日 15 张（`routing.weekly_daily_tiers` 可调）。5 小时窗只留保护线：已用 65% 起后台新开工暂停（`guard_limited`，验收选池仍可），80% 起全停。

## 证据包与验证戳

`review-pick` 时在台账旁生成证据包（`evidence/<任务>-attempt-<n>.json`）：产物引用加任务全部记录——红标与修复、分线决定、观察记录、便宜检查、停下与处置、历次核对结论。验收命令通过 `{evidence_pack_path}` 占位拿到它，核对看的是产物加历史，不再只看产物。

任务到终态带验证戳：谁验的、验了什么、没验什么（没验的明写没验，不冒充验过）。核对通过盖 `independent_review`；人工关闭或核对不过盖 `not_verified` 并逐条列没验的验收标准。老台账的终态单在 `show` 时回填验证戳并标 `backfilled`。

## 便宜检查与同因三轮停

不用模型判断的程序检查在 `start`、执行器跑完后、`deliver` 三处执行，结果记 `cheap_checks` 事件：

- 产物存在且非空、原始输出存在且非空；
- 执行器退出码 0 必须有非空产出——干净退出却没文件，按零产出假完成停下；
- 干活池的额度读数不低于保护线；
- 强事单在放行前必须有停下记录。

反复失败另有一道闸：同因连续 fail 满三轮（`routing.same_cause_stop_rounds`，默认 3）停下且不再自动重开，重开必须 `approve --action resume --change-note "..."` 写明这次改什么。

## 停下处置通道

每次停下同写一条 `stop_notified` 通知留痕，每次 `approve` 记一条处置（动作、渠道、说明、改动说明）。`patrol` 把「停下后没有处置记录」标为 `stop_without_disposition` 异常——没人处置的停下是毛病，不是休息状态。通知留痕可接自己的聊天或工单系统，台账始终留审计链。

## 安装员队列

改正式文件的活不直写，走独立安装步：建单 `--kind install --install-from <暂存目录> --install-to <目标根>`，照常干活核对，通过后跑 `install <ID>`：没核对通过直接拒收；每个目标文件先备份（`<名>.bak-<时间戳>-<任务>`）再落位，跑正式位测试（`--test-command` 或配置 `install.test_command`，支持 `{task_id}`/`{target_root}` 占位），测试不过自动回滚。装成、回滚、拒收全留痕。无人值守执行线须把 output 目录与暂存目录都登记进工作区，否则确认层会在文件落地前把整次运行作废。

## 闸门观察模式

新闸先观察再强制：`gates.strong_matter` 或 `gates.routing` 设 `observe` 后，闸照常判断、记录本会拦下的单（`gate_observation` 事件，每单每闸只记一次），但不真拦。`gate-report` 把观察记录对最终结果：本会拦下却最终通过的是误判候选，没被观察到却失败的是漏判候选。两数可接受再转 `enforce`。同家隔离不因观察模式放松。

## 必败单预检（红标）

建单时自动预检，只标红、不拦单。`new` 新增可选字段：`--description`（任务说明）、`--read-file`（要读的输入文件，可重复）、`--artifact-path`（计划产物路径）、`--worker`（意向执行线）。三类红标：

- 引用沙箱禁读路径：`--read-file` 或说明里出现 `sandbox.forbidden_read` 的前缀（阻塞）。
- 纯文字线缺要读文件：意向线标了 `text_only`、任务没登记 `--read-file`、说明里却有文件路径（阻塞；开工时按实际执行线复检，换非纯文字线则自动解除）。
- 产物父目录不存在（可自动修：`start` 时自动建目录并记修复事件）。

`start` 时有未解决的阻塞红标直接拒绝开工并说明原因；可自动修的当场修好再放行。红标在 `show` 和 `list`（`redflags=` 计数）里可见。

## 强事闸门与批准通道

配置 `strong_matter.keywords` 列强事词（花钱、注册、登录、对外发布、删除、改网络等）。否定判定用区间逻辑，不再是固定回看窗口：否定词管住其后文字直到分句界或转折词，并列项逐项延续（「不涉及账号、付费与对外发布」三项全被否），双否定算肯定（「不得不花钱」照拦），关键词后跟防护谓语（「密钥库保持禁读」「涉及密钥的单按类排除」）算防护不算动手，走回收站的删除不算破坏性删除（「清空回收站」「不走回收站」照拦）。判定按字段隔离：标题里的否定不放掉说明里的强事词。同一判定结果供建单、分线、认领与便宜检查各层共用，否定覆盖到每一层。`negation_window` 定每项跨度下限。建单时对标题加说明加验收标准做判定，强事任务 `start` 时被闸门转入 `stopped` 并记录命中的词，只能经批准继续：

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

`patrol` 扫描 `stopped` 和多次 `fail` 的任务，按红标、强事标记、失败次数给出诊断与建议（等批准／收窄重派／换线／带改动重开），并标异常（如停下无处置），只出报告不改状态、不调模型：

```bash
python3 -B dispatch.py patrol
python3 -B dispatch.py patrol --json
```

## 已知限制

- 否定判定覆盖中文区间逻辑与常见英文否定，生僻说法仍可能漏判或误判。本代码同步来源的正式环境已于 2026-12-07 把否定判定覆盖到分线与认领两层，否定句样本单放行、真强事样本单照拦，两侧实测通过；语料与边界见 `tests/test_negation_layers.py`。派单文字仍优先写「范围之外的事一律不做」这类边界句，少靠关键词否定。
- 每日上限按 UTC 日建单数对最高周已用分档，是建单刹车，不是花费计量。
- 安装员只做文件落位加一条正式位测试，不管服务重启、数据迁移与多步发布。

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
| `new --title ... --criteria ... [--description ...] [--read-file PATH] [--artifact-path PATH] [--worker POOL] [--kind text\|code\|install] [--needs CAP] [--install-from DIR --install-to DIR]` | 必须填写具体、可核查的验收标准，空话或空白直接拒收。建单同时跑必败单预检与强事判定：问题只标红不拦单，红标与强事命中写进台账。 |
| `pick [--task ID]` | 分线四步（核额度、判强事、判能力、分配），决定写进台账。余量读不到标记 `unknown`（不当 0 也不当满）；低于停手线、过 5 小时全停线、读数过期、缺能力的池子不派；周额度分档的每日上限可拒绝分配。 |
| `start <ID> [--worker POOL] [--run-adapter]` | 依次过闸：目标池余量达标、红标闸（阻塞红标拒绝开工，可自动修的当场修）、能力闸、强事闸（强事转 `stopped` 等批准；观察模式只记不拦）、开工便宜检查。加 `--run-adapter` 调用干活适配器；退出码 0 却无产出按假完成停下。 |
| `deliver <ID> --artifact PATH --raw-output FILE` | 状态从 `working` 转入 `review`。成果与原始输出缺一不可、不存在或为空一律拒收；产物不在沙箱写入根内也拒收。记交付便宜检查与原始输出 SHA-256。 |
| `review-pick <ID> [--run-adapter]` | 从不同模型家族按余量选验收方，并生成证据包（产物加任务全历史）交给验收方。同家永远不能验自己的活。 |
| `verdict <ID> --result pass\|fail\|unclear --note ...` | 再次校验验收方与干活方不同家。`pass` 转 `done` 并盖验证戳；`fail` 次数未满退回 `queued`，达到上限或同因三轮转 `stopped`；`unclear` 转 `stopped` 交人工。 |
| `approve <ID> --action resume\|stop [--channel NAME] [--note ...] [--change-note ...]` | 批准与停下处置通道。`resume` 重新排队（次数满多给一次、强事解除闸门；同因停必须带 `--change-note`）；`stop` 确认终止并盖未验戳。渠道、时间、处置记入台账。 |
| `install <ID> [--test-command CMD]` | 安装员队列：`--kind install` 且已 `done` 的单才装；备份、落位、正式位测试、不过回滚。未核对通过直接拒收。 |
| `gate-report [--json]` | 观察模式记分牌：各闸本会拦下数、误判候选、漏判候选。只出报告。 |
| `patrol [--json]` | 巡查诊断：`stopped` 与多次 `fail` 的任务给出建议与异常（含停下无处置）。只出报告，不改状态。 |
| `show <ID> [--json]` | 查看单个任务的当前状态、红标、强事标记、验证戳和完整只追加事件记录。 |
| `list [--status STATUS] [--json]` | 列出台账里的任务，支持按状态筛选，含未解决红标计数。 |

## 目录文件

- `dispatch.py`：主程序与核心逻辑。
- `config.example.json`：示例配置文件，指向示例余量目录和两个假执行器。
- `quotas/`：示例余量 JSON（`alpha-main`、`alpha-backup`、`beta-main`、`gamma-main`、`text-main`；刻意不放 `delta-unknown.json` 与 `official-cli-example.json`，用来演示读不到余量时的 `unknown` 处理）。示例带周与 5 小时字段但不带 `updated_at`，示例永远不过期；真实余量写入方应打 `updated_at`，由 `routing.quota_stale_minutes` 对超龄读数保守判定。
- `fake_worker.py`：固定输出的离线假干活执行器。
- `fake_reviewer.py`：固定输出的离线假验收执行器。
- `demo.py`：全流程离线演示脚本，每次运行使用新建临时目录，不删除已有文件。
- `tests/test_dispatch.py`：单元测试与命令行集成测试。
- `tests/test_overhaul.py`：强事闸门、必败单预检、沙箱、批准通道与巡查诊断的测试。
- `tests/test_sync_1207.py`：分线四步、证据包、便宜检查、同因三轮停、停下处置、安装员队列、验证戳、观察模式与否定区间的测试。
- `tests/test_incidents.py`：固定事故考题集——强事漏判、分线不看额度、零产出假完成、证据交接、授权退回不处置、否定句误判，每题写明期望结果。
- `tests/test_negation_layers.py`：否定判定分层覆盖——排除防护谓语、跨逗号防护、回收站防护与按字段隔离，语料对齐正式环境便宜检查。
- `tests/test_fresh_copy.py`：把 `tools/dispatch-lite/` 复制到新建临时目录，在独立副本里运行 `demo.py` 和单元测试。
