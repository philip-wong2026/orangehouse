# kickoff（开工程序）

[English](README.md)

AI 换个新会话就会忘规矩、忘进度，开工程序每次直接读硬盘上的现行文件，不靠记忆开工。

## 快速上手

进到 `tools/kickoff/` 目录，用自带的示例空间 `examples/` 跑一次：

```bash
cd tools/kickoff
python3 -B kickoff.py demo --space examples --prompt-version 3
```

应看到的输出：

```text
=== KICKOFF BRIEF: demo ===
Prompt Version: 3 (matches --prompt-version 3)

[1/7] Verification Code
  ORANGE-LANTERN-42

[2/7] Iron Rules
# Iron Rules

Check-Code: ORANGE-LANTERN-42
Prompt-Version: 3

1. Read the live workspace files before starting work; never rely on memory from an earlier chat.
2. Ask before deleting files, sending external messages, or spending money.
3. Never write passwords, tokens, or API keys into plain text notes.
4. Separate verified facts from guesses, and note what has not been tested yet.
5. Keep each project's edits inside that project's folder unless asked otherwise.

[3/7] Rule Directory
# Rule Directory

Read the matching guide before starting that type of work:

- General session rules (always required): `rules/iron-rules.md`
- Public notes, READMEs, and blog drafts: `rules/writing.md`
- Backups, scripts, and local file operations: `rules/ops.md`
- Project-specific rules: `projects/<project>/rules.md`

[4/7] Project Rules
# Project Rules: demo

1. Keep the catalog data in plain UTF-8 CSV so it stays readable without custom software.
2. Never overwrite `catalog.csv` in place; write a dated snapshot first.
3. Use book IDs (`BK-001`, `BK-002`) instead of renaming titles as keys.

[5/7] Project Status
- Shelf A and Shelf B are inventoried in CSV (128 books).
- Loan tracking script works locally; overdue reminder text is still a draft.
- Next milestone: add ISBN lookup export and finish the reading-list filter.

[6/7] Open Tasks
  - [DEMO-1] Count Shelf C fiction books (in_progress, priority=high, due=2026-12-05) - About 40 paperbacks left on the top row
  - [DEMO-2] Add filter for unread books (todo, priority=medium, due=2026-12-10)
  - [GLOBAL-1] Run monthly local backup check (todo, priority=low, global)

[7/7] Next Files to Read
  - [OK] projects/demo/notes.md - shelf naming conventions and open design questions
  - [OK] rules/ops.md - safe file handling before running catalog scripts
  - [OK] rules/writing.md - tone rules for user-facing summary notes
```

跑一遍完整演示（正常开工、版本不一致警告、必读文件缺失报错）和单元测试：

```bash
python3 -B demo.py
python3 -B -m unittest discover -s tests -v
```

## 给 AI 项目说明用的一句话

先照 `examples/` 的样子在你的空间里建好 `rules/`、`projects/` 和 `tasks.json`；家规安装程序和安装向导不会替你生成这几样。`<kickoff.py 所在位置>` 在仓库里是 `tools/kickoff/kickoff.py`，用安装向导装的在 `<你的文件夹>/orangehouse/kickoff/kickoff.py`。然后把下面这句话放进你的 AI 项目说明（系统提示词、自定义说明或 `CLAUDE.md`）：

```text
每次新会话开工前，先运行 `python3 <kickoff.py 所在位置> <项目名> --space ~/your-space --prompt-version 3`，把输出里的校验暗号原样回复给我；如果程序退出码非零，立刻停下，不要凭记忆干活。
```

让新会话报出校验暗号，就能确认它真的读了硬盘上的现行规矩。

## 每次开工打印哪 7 项

1. **校验暗号**：从 `rules/iron-rules.md` 的 `Check-Code`（或 `校验暗号`）字段读取。
2. **现行铁律**：`rules/iron-rules.md` 全文。
3. **规矩目录**：`rules/index.md` 全文，标明不同活该读哪份规矩。
4. **本项目专属规矩**：`projects/<项目名>/rules.md` 全文。
5. **项目进度**：提取 `projects/<项目名>/README.md` 里的 `## Current Status` 或 `## 当前状态` 一节。
6. **没办完的任务单**：读取 `tasks.json`，筛出属于当前项目或全局（`project` 为空）的未完成任务。
7. **接下来要读的文件**：提取项目 README 中 `## Next Files to Read` 或 `## 接下来要读` 列出的路径，并标注文件是否存在（`[OK]` 或 `[MISSING]`）。

## 报错与版本检查规则

- **必读文件缺失或为空直接停下**：以下任一项缺失、为空或格式损坏时，程序会把全部原因打印到标准错误并以退出码 `1` 结束：`rules/iron-rules.md`（需含校验暗号）、`rules/index.md`、`projects/<项目名>/rules.md`、`projects/<项目名>/README.md`（需含非空的当前状态一节）、以及合法的 `tasks.json`。
- **说明版本核对**：传入 `--prompt-version N` 时，程序会与 `rules/iron-rules.md` 里的 `Prompt-Version`（或 `说明版本`）比对。版本对不上会在开头打印 `[WARNING]` 提示更新项目说明，同时照常输出 7 项内容（退出码 `0`）。
- **JSON 输出**：加 `--json` 可输出结构化 JSON，方便其他本地脚本读取。

## 示例工作区结构

```text
~/your-space/
├── rules/
│   ├── iron-rules.md      # 校验暗号、说明版本、现行铁律
│   └── index.md           # 按任务类型查找规矩的目录
├── projects/
│   └── demo/
│       ├── README.md      # 需包含 "## 当前状态" 或 "## Current Status"
│       ├── rules.md       # 本项目专属规矩
│       └── notes.md       # README 里列出的下一步阅读文件
└── tasks.json             # 任务单（JSON 数组或 {"tasks": [...]}）
```

## 运行条件与边界

- 仅依赖 Python 3.9+ 标准库，无需安装第三方包。
- 纯本地只读：不联网、不调用任何模型、不发消息、不删除文件。
