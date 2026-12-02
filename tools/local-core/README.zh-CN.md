# OrangeHouse 本地协作工具

AI 聊久了会忘规则，程序不会：这五件本地 Python 小工具把复核方选择、执行规划、文件范围核对、证据指纹和发布前隐私扫描写成确定代码，不靠口头提醒。

## 快速上手

需要 Python 3.9 或更新版本，只用标准库，无需安装第三方包。只有“扫描 Git 历史”和历史回归测试需要本机安装 Git。在仓库里进到 `tools/local-core/` 目录直接运行（Windows 把 `python3` 换成 `py -3`）：

```sh
cd tools/local-core
python3 -B demo.py
python3 -B -m unittest discover -s tests -v
python3 -B -m orangehouse --help
```

运行 `python3 -B demo.py` 应看到以下输出：

```json
{
  "evidence_ok": true,
  "reviewer": "beta",
  "effort": "high",
  "read_allowed": true,
  "protected_write_blocked": true,
  "route": "builder",
  "external_calls": 0
}
```

末尾还会打印 `Saved local demonstration to _demo/<随机目录名>`。这是固定虚构时间下的本地演示，不代表真实账号额度或模型运行结果。每次演示都在 `_demo/` 下新建唯一子目录，不覆盖旧结果。

运行 `python3 -B -m unittest discover -s tests -v` 应通过全部 36 项测试并输出 `OK`。测试会在 `_test-runtime/` 下每次新建隔离样例并保留，里面包含故意放入的假隐私文本、二进制文件和临时 Git 仓库，用来验证扫描器。可设置环境变量 `OH_TEST_ROOT` 改放别的测试目录。`_demo/` 和 `_test-runtime/` 都不应随发布提交。

这五件工具不联网、不调用任何模型、不启动后台服务、不发消息，也不执行发布命令。所有示例数据均为虚构。

## 五种用法

以下命令都在 `tools/local-core/` 目录下执行。

### 1. 选复核方

```sh
python3 -B -m orangehouse review --config examples/review-config.json --state examples/review-state.json --worker alpha --level 3 --now 2030-01-01T12:01:00+08:00
```

结果应为 `status: ready`、`provider: beta`。`alpha`、`beta`、`gamma` 是虚构模型家族，`your-...-model` 是占位标识；接入 `~/your-space` 这类自己的工作区时换成实际家族和模型名即可，工具本身只做选择，不发出模型请求。

配置里的 `providers` 定义模型和启停状态，`routes` 定义每个干活方允许交给谁复核，不允许把同一家写进自己的复核路线。`expires_at` 可选，使用带时区的 ISO 时间。家族应对应不同供应商，不能拿同一家的两个模型别名充当两家。

状态里的 `quotas` 记录周余量百分比和采集时间；`availability` 必须有 `known: true` 和 `busy_seconds`，其中 `null` 表示明确空闲。读不到状态时按不可用处理，不会猜成空闲。新鲜周余量低于 10% 停用；高于 50% 时思考档升一级；额度过期或读不到时按等级下限处理（1 到 2 级为 `low`，3 到 4 级为 `medium`），不拿旧数冒充当前额度。首选复核方忙不超过 300 秒返回 `wait`，超过后只选路线里明确配置的下一家。没有合格复核方时返回 `controller`，不能退回干活方自查。

`worker` 必须来自可信的执行记录。本工具不认证身份、不采集真实额度、不防止调用者伪造记录，也不评估复核内容质量。

### 2. 规划执行线

```sh
python3 -B -m orangehouse route --config examples/route-config.json --request examples/request.json --now 2030-01-01T12:01:00+08:00
```

应选 `builder`，并输出 `executes: false`、`grants_permission: false`。配置决定代码、写作和决策分别交给谁，同时检查敏感标签、启停开关和过期时间。工具只接受结构化 JSON 输入，不从正文猜授权。接入方必须如实填写 `sensitive`，工具本身不识别业务内容里的所有隐私。

### 3. 核对可读、可写文件范围

```sh
python3 -B -m orangehouse scope --root examples/artifacts --policy examples/scope.json --action read result.json
python3 -B -m orangehouse scope --root examples/artifacts --policy examples/scope.json --action write drafts/private/sample.md
```

第一条允许并退出 `0`，第二条拒绝并退出 `1`。策略只接受相对路径以及明确的文件或目录规则；保护目录优先于允许规则。绝对路径、上级目录跳转、通配符和符号链接一律拒绝。检查过程不会创建、修改或删除文件。

这属于应用内检查，不是操作系统沙箱，调用者仍可能绕开它直接读写磁盘。如果读写过程中存在恶意并发替换目录的风险，需要配合操作系统级隔离，不要拿它给不可信程序提供完整电脑权限。

### 4. 固定交付物版本

```sh
python3 -B -m orangehouse evidence make --root examples/artifacts --output manifest.json result.json notes.md
python3 -B -m orangehouse evidence verify --root examples/artifacts --manifest manifest.json
```

首次创建应成功，验证输出 `ok: true`。若输出文件已存在，再次创建会退出 `2` 以保护旧证据，换新文件名即可。清单只记录相对路径、字节长度、SHA-256 和生成时间，不含文件正文。改动清单里的任一文件后，验证退出 `1` 并标出变更项。

验证只核对清单点名的文件，不证明目录里没有新增文件。清单本身需要可信保存；哈希值只证明字节一致，不证明作者身份或内容正确。JSON 结果的字段断言可调用 `orangehouse.evidence.check_result(root, name, field, expected)`。

### 5. 发布前检查文件和全历史

仅查目录内容：

```sh
python3 -B -m orangehouse audit --root orangehouse
```

查完整本地仓库历史（把 `LOCAL_MIRROR` 换成完整镜像目录，把 `PRIVATE_TERMS_FILE` 换成保存在发布目录外的私有词表）：

```sh
python3 -B -m orangehouse audit --git-dir LOCAL_MIRROR --terms PRIVATE_TERMS_FILE --require-terms
```

私有词表每行写一个姓名、昵称、账号、主机名、内部域名或项目代号，以 `#` 开头为注释。不要把词表交给外部模型或放进发布目录。扫描输出只给文件、提交、行号和类型，不打印命中的原文。

目录模式不查 Git 历史。历史模式检查所有本地 refs 可达的提交、每个提交的全部文件版本、提交人元数据和标签；会拒绝浅克隆、replace refs 和 grafts。二进制文件、符号链接、子模块、Git LFS 指针和非提交标签目标都会记入 `unchecked`，不会悄悄算作通过。GitHub noreply 地址和提交人姓名同样报出候选，不设自动豁免。

零命中不等于绝对没有隐私，未提供私有词表时也无法识别陌生姓名。发布前仍需人工核对测试数据、许可署名、图片和公开链接。分组号码、未知密钥格式、编码内容和语义上的业务资料可能漏检。历史扫描只覆盖本地可达提交，不能证明远端已删除历史、缓存、fork 或附件里没有遗留资料。

## 退出码与排错

- `0`：本次判断或验证通过。
- `1`：存在候选命中、文件变化、范围拒绝，或执行与复核需要等待或人工处理；查看输出里的 `type`、`reason`、`status`。
- `2`：输入格式、文件路径、Git 历史完整性或未检查项有问题；未检查项不能算通过。

如果提示找不到 `orangehouse`，回到 `tools/local-core/` 根目录运行。生产环境的时间戳必须带时区偏移，示例里的固定时间只用于复现演示。不要把真实私密文件放进 `examples/`。

## 接到现有工作区

保留 `tools/local-core/orangehouse/` 目录和 `LICENSE`，放进自己的项目目录（例如 `~/your-space/tools/local-core/`），用 Python 直接导入模块函数，或通过命令行调用并解析 JSON 输出。由现有执行器提供可信干活方、额度、忙闲状态和明确文件范围，由业务程序决定后续动作。建议先在隔离目录验证后再接入现有流程。

已在 macOS 上使用 Python 3.9+ 标准库验证（实测环境 Python 3.14）；Windows 与 Linux 未做实机验证。

MIT 许可，见 [LICENSE](LICENSE)。
