<p align="right"><a href="README.md">English</a> · <b>简体中文</b></p>

# writing-check（写作检查）

一个很小的 Python 脚本，读你的稿子，列出读者一眼能看出是机器写的套话。开源首页、帖子、公告，发出去之前跑一遍。它不联网，只要 Python 3.9 或更新的版本。

它查两类东西：

- **套话。** 两份用制表符分列的清单，[`patterns/zh.tsv`](patterns/zh.tsv) 和 [`patterns/en.tsv`](patterns/en.tsv)，每行一条正则，标成 `block`（退回）或 `warn`（提醒），后面跟一句改法。
- **计数。** 一个文件里破折号、表情符号或感叹号太多，给一条提醒。

## 怎么跑

```
python3 tools/writing-check/check.py README.zh-CN.md docs/post.md
```

一份有一处问题的稿子，输出大致是这样：

```
== draft.md: 1 block, 0 warn
  [block] line 3 "赋能": 空泛动词，写清楚让谁能做什么 | 这个工具赋能每一个团队。
result: block hits found, fix and run again
```

| 退出码 | 意思 |
|---|---|
| 0 | 通过。`warn` 只是提示，改不改你定。 |
| 1 | 用法不对、文件读不了，或清单本身有错。 |
| 2 | 至少有一处 `block`。改完再跑。 |

可选参数：

- `--json`：用 JSON 打印完整结果。
- `--lang zh` 或 `--lang en`：不管哪一行，都只用指定的那份清单。默认逐行判断用哪份，所以中英混排的文件也能查。

## 哪些不查

围栏代码块、行内代码、链接地址、裸网址、HTML 标签和 HTML 注释都不查。想有意放过某一行，在行末加这条注释：

```
<!-- writing-check: allow -->
```

## 改清单

直接打开 `.tsv` 文件改。每行三列，列与列之间是一个制表符：

```
正则<TAB>block 或 warn<TAB>改成什么
```

以 `#` 开头的行是注释。匹配不分大小写。列数不对，或者正则写错编不过，程序会以退出码 1 停下，并指出是哪个文件的第几行。

`block` 给那些几乎一定会丢读者的说法。`warn` 给用准了就没问题的词，比如测试报告里的「robust」。

## 边界

- 清单抓得到套话，抓不到「整篇像标准答案」。那一类要靠下面几份指南：动笔前读一遍，改稿时再读一遍。
- 它不判断作者是不是 AI，也不帮谁通过检测器。它只标出你可能想删的说法。
- 只支持中文和英文。

## 借鉴的四份指南

[`sources/`](sources/) 放着四份 MIT 许可的写作指南全文，各带原始 `LICENSE` 和作者署名。这里的清单是我们用自己的话，写下从它们那里学到的做法。详见 [NOTICE.md](NOTICE.md)。

| 指南 | 语言 | 用来做什么 |
|---|---|---|
| [blader/humanizer](sources/blader_humanizer/SKILL.md) | 英文 | AI 腔模式目录，附改写前后对照。 |
| [hardikpandya/stop-slop](sources/hardikpandya_stop-slop/SKILL.md) | 英文 | 一张短清单，边写边对。 |
| [op7418/Humanizer-zh](sources/op7418_Humanizer-zh/SKILL.md) | 中文 | 中文版的模式和改写。 |
| [Lanqingsong/humanize-chinese-writing](sources/Lanqingsong_humanize-chinese-writing/SKILL.md) | 中文 | 先想清楚读者是谁、读完要做什么，再动笔。 |

这些指南会原样引用它们警告的套话，所以检查程序会标出来。跑检查时对着你自己的文件，不要对着 `sources/`。

## 测试

在仓库根目录：

```
python3 -m unittest discover -s tools/writing-check/tests -v
```

测试覆盖清单加载、中英两种语言、每条跳过规则、计数、退出码、JSON 输出，以及每份指南的许可证是否在位。
