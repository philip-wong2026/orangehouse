# 两位助理与私事隔离

[English](README.md)

这套方案把同一台电脑上的工作助理和私事助理拆成两个独立进程：

- **工作助理（示例名 `alex`）**：通过 Claude Code 官方聊天通道插件接进常用聊天软件，工作目录限定在 `~/your-space/work`，只读写工作文档、代码和日程，在聊天窗口里直接回复完整内容。
- **私事助理（示例名 `maya`）**：单独作为本地进程运行，目录在 `~/your-space/private`，拥有独立的 `CLAUDE_CONFIG_DIR`、独立会话记录和 `0700` 目录权限。工作侧遇到需要查私事的问题时，通过中转目录发一条简短请求，私事助理核对后只回一句结论，原始记录和明细留在私事目录里。

## 为什么要在系统层面隔开

只靠提示词提醒「别看私事文件」靠不住。两个场景共用一个进程、一个配置目录或一份聊天日志时，一次误读文件或误发摘要，就可能把账目数字、健康记录或私人日程带进工作聊天窗口。

把两位助理在系统层拆开后，两边各自使用独立的工作目录、配置目录、会话目录和系统权限。工作助理默认没有 `~/your-space/private` 的读取权限，私事助理也不挂外部工作聊天通道。两边唯一的数据口是 `~/your-space/handoff` 中转目录，写出去的结论必须经过校验器检查：只允许一行、一句话，长度受限，同时拦下路径、金额、手机号、邮箱、长数字编号和常见密钥前缀。

## 目录结构

```text
.
├── README.md
├── README.zh-CN.md
├── docs/
│   ├── work-assistant-channel-guide.md
│   └── private-assistant-isolation-guide.md
├── examples/
│   ├── work-assistant/
│   │   ├── channel-config.example.json
│   │   ├── claude-settings.example.json
│   │   └── launchd-work.example.plist
│   └── private-assistant/
│       ├── isolation-policy.example.json
│       ├── launchd-private.example.plist
│       └── systemd-private.example.service
├── tools/
│   └── assistant_isolation/
│       ├── config.py
│       ├── audit.py
│       ├── conclusion.py
│       ├── handoff.py
│       └── cli.py
└── tests/
```

## 快速上手

本页命令都在仓库的 `tools/assistant-isolation` 目录里运行：

```bash
cd tools/assistant-isolation
```

全部脚本只用 Python 3 标准库，不需要装第三方依赖。

### 1. 检查示例配置是否合规

```bash
python3 tools/assistant_isolation/cli.py audit \
  --config examples/private-assistant/isolation-policy.example.json \
  --claude-settings examples/work-assistant/claude-settings.example.json
```

正常输出：

```text
Audit result: PASS (0 errors, 0 warnings)
```

### 2. 初始化本地隔离目录

```bash
python3 tools/assistant_isolation/cli.py init-layout --root ~/your-space
```

这条命令会建好工作目录和私事目录，给 `private/`、`config/claude-private/`、`sessions/private/` 设上 `0700` 权限，建好 `handoff/requests/` 和 `handoff/responses/`，并生成一份 `~/your-space/isolation-policy.json`。

接着带磁盘检查再跑一次审计：

```bash
python3 tools/assistant_isolation/cli.py audit \
  --config ~/your-space/isolation-policy.json \
  --check-fs
```

### 3. 校验「只回一句结论」

合规回复：

```bash
python3 tools/assistant_isolation/cli.py check-conclusion \
  --text "可以，周四晚上七点后没有私人安排。"
```

违规回复（带金额且超过一句）：

```bash
python3 tools/assistant_isolation/cli.py check-conclusion \
  --text "可以，账上还剩 2400 元。直接买吧。"
```

### 4. 通过中转目录发请求与收结论

工作侧提交问题：

```bash
python3 tools/assistant_isolation/cli.py handoff-request \
  --dir ~/your-space/handoff \
  --id req-001 \
  --topic schedule \
  --question "周四晚上能不能安排项目聚餐？"
```

私事侧写入一句结论：

```bash
python3 tools/assistant_isolation/cli.py handoff-respond \
  --dir ~/your-space/handoff \
  --id req-001 \
  --conclusion "有冲突，周四晚上已有私人安排。"
```

工作侧读取并复核结论：

```bash
python3 tools/assistant_isolation/cli.py handoff-read \
  --dir ~/your-space/handoff \
  --id req-001
```

如果给 `handoff-respond` 加上 `--fail-closed`，草稿没过检查时会自动改写成策略里的安全兜底句，不会把原始草稿落盘。

## 配套教程

- [工作助理接入官方聊天通道教程](docs/work-assistant-channel-guide.md)：安装 Claude Code 官方聊天通道插件、配置发送者白名单、分离 `CLAUDE_CONFIG_DIR`，以及在 `settings.json` 里显式拒绝访问私事目录。
- [私事助理隔离与一句结论协议](docs/private-assistant-isolation-guide.md)：用独立系统账号或守护服务运行私事助理、收紧目录权限，以及用校验器兜底「只回一句结论」。

## 运行测试

```bash
python3 -m unittest discover -s tests -v
```

## 边界说明

- `examples/` 下全部是脱敏模板，示例名用 `alex`、`maya`，路径统一写 `~/your-space`。落地时请替换成自己的本机配置，真实令牌不要提交进代码仓库。
- `conclusion.py` 的规则能拦截多句输出、换行、本地路径、金额、手机号、邮箱、8 位以上长数字和常见密钥前缀，但识别不了所有隐晦的文字描述，私事助理本身的系统提示词仍应要求简短回答。
- POSIX 的 `0700` 权限只在两个助理分属不同系统账号时产生强制隔离效果。如果两个进程跑在同一个系统账号下，需要配合容器、虚拟机或独立沙箱才能实现系统层硬隔断。
