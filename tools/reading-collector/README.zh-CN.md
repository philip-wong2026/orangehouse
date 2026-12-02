# 收藏与阅读卡片工具（Reading Collector）

[English](README.md)

`reading_collector` 是一个纯本地的 Python 命令行工具，用来把网页链接抓取成带元数据的 Markdown 阅读卡片，按档位放进不同目录，并支持本地全文搜索。

浏览器收藏夹存久了容易失效，标题也常看不出正文内容。这个工具在存入链接时直接提取正文和摘要，写成本地 Markdown 文件，按待读、已读、精选、归档四个档位分目录保存，同时维护一份 `index.json` 索引。所有卡片都是普通文本，用任意编辑器或笔记软件都能直接打开修改。

## 运行环境

- Python 3.9 及以上版本
- 仅使用 Python 标准库，不需要安装第三方依赖

## 快速上手

本页命令都在仓库的 `tools/reading-collector` 目录里运行：

```bash
cd tools/reading-collector
```

下面第一条里的 `example.com` 网址只是占位，直接运行会提示取不到页面；换成真实网址，或先用后面的本地文件办法试。保存一个链接到 `~/your-space/reading`（默认放入 `inbox` 待读档）：

```bash
python3 -m tools.reading_collector add "https://example.com/articles/local-first" \
  --root ~/your-space/reading \
  --tag 架构,阅读 \
  --note "重点看离线索引这一节。"
```

如果网页已经在本地保存成 HTML 或纯文本文件，可以用 `--html-file` 或 `--text-file` 导入，不发起网络请求：

```bash
printf '%s' '<html><head><meta charset="utf-8"><title>本地优先</title></head><body><article><h1>本地优先</h1><p>离线索引让笔记不联网也能搜到。</p></article></body></html>' > saved-page.html
python3 -m tools.reading_collector add "https://example.com/articles/local-first" \
  --root ~/your-space/reading \
  --html-file ./saved-page.html
```

列出已存卡片，或按 ID 前缀查看单张卡片：

下面的 ID 是示例，请换成 `list` 在你电脑上打印出来的 ID。

```bash
python3 -m tools.reading_collector list --root ~/your-space/reading
python3 -m tools.reading_collector show 20261201-8f3a --root ~/your-space/reading
```

调整卡片档位（命令行支持中文和英文档位名）：

```bash
python3 -m tools.reading_collector tier 20261201-8f3a 精选 --root ~/your-space/reading
```

按关键词、档位、标签、域名、作者或日期搜索：

```bash
python3 -m tools.reading_collector search 离线 索引 \
  --root ~/your-space/reading \
  --tier 精选 \
  --exclude-archive
```

所有子命令都支持 `--json` 参数，方便脚本读取结果。设置环境变量 `READING_LIBRARY_DIR` 后可以省略 `--root`。

## 卡片分档

卡片按四个档位存放在 `<库目录>/cards/` 下的对应子目录：

| 档位标识 | 目录 | 中文别名 | 用途 |
| --- | --- | --- | --- |
| `inbox` | `cards/inbox/` | `待读` / `收件箱` | 刚收藏、尚未阅读或整理的链接 |
| `read` | `cards/read/` | `已读` / `常规` | 已读完、留作日常查阅的内容 |
| `featured` | `cards/featured/` | `精选` / `精华` | 需要反复翻看的高价值资料 |
| `archive` | `cards/archive/` | `归档` / `冷存` | 已过时或低频使用的留档内容 |

执行 `tier` 命令会直接把 `.md` 文件移动到目标档位目录，同步更新文件头部的 `tier` 字段和 `index.json`。如果你在文件管理器里手动把卡片拖进了别的档位目录，执行 `rebuild-index` 就能把头部字段和索引重新对齐。

## 支持的子命令

- `add <url>`：抓取链接（或读取 `--html-file` / `--text-file`）生成卡片。存入前会清理常见跟踪参数（如 `utm_*`、`fbclid`、`gclid`、`spm`）并做去重检查，重复时可配合 `--skip-existing` 跳过或 `--update` 更新内容。
- `batch-add <file>`：从文本文件批量导入链接，每行一个，自动跳过空行和 `#` 注释行。
- `list`：按 `--tier`、`--tag`、`--domain`、`--limit` 列出卡片。
- `show <card_id>`：查看卡片元信息、摘要和阅读笔记，加 `--raw` 输出原始 Markdown。
- `search [query...]`：跨标题、标签、摘要、笔记、作者、域名、链接和正文片段检索，支持英文引号短语、中英文混合搜索和命中上下文摘要。
- `tier <card_id> <new_tier>`：在四个档位之间移动卡片。
- `tag <card_id>`：用 `--add` 和 `--remove` 增删标签。
- `note <card_id> <text>`：追加阅读笔记，加 `--replace` 覆盖原有笔记。
- `stats`：统计各档位卡片数量、累计预计阅读时长、高频标签和常见域名。
- `rebuild-index`：扫描所有档位目录中的 Markdown 文件并重建 `index.json`。

## 目录结构

```text
.
├── README.md
├── README.zh-CN.md
├── docs/
│   ├── card-format.md
│   └── usage-examples.md
├── tools/
│   └── reading_collector/
│       ├── __init__.py
│       ├── __main__.py
│       ├── card_store.py
│       ├── cli.py
│       ├── fetcher.py
│       ├── models.py
│       └── search.py
└── tests/
    ├── test_card_store.py
    ├── test_cli.py
    ├── test_fetcher.py
    └── test_search.py
```

卡片格式规范见 [docs/card-format.md](docs/card-format.md)，命令行与 Python 调用示例见 [docs/usage-examples.md](docs/usage-examples.md)。

## 运行测试

```bash
python3 -m unittest discover -s tests -v
```

## 适用边界

- `fetcher.py` 只依赖标准库解析静态 HTML、Markdown 和纯文本页面。依赖浏览器脚本动态渲染、或需要登录态才能打开的页面无法直接抓取，需要先在浏览器里另存为本地文件，再用 `--html-file` 或 `--text-file` 导入。
- 正文摘录默认截断在 8000 字符以内，避免单张卡片体积过大影响浏览和检索。
- `cards/` 下的 Markdown 文件是唯一数据源，`index.json` 只是缓存索引，随时可以用 `rebuild-index` 重新生成。
