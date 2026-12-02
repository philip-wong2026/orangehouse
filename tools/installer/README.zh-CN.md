# 对话式安装向导

[English](README.md)

一堆小工具靠手装，很容易装一半就以为装好了。这个程序先问你手上有什么，建议装哪几样，拷进你的文件夹，再跑每一样自带的测试，让你看到哪些真能用。

## 快速上手

需要 Python 3.9 或更新版本。在仓库根目录运行：

```bash
python3 tools/installer/install.py --language zh-CN
```

它问几个问题，列出计划，让你去掉不想装的，写东西之前再问一次。只想看计划就加 `--dry-run`。

## 不回答问题，直接装

```bash
printf '{"target": "~/orangehouse-demo-install", "name": "小明", "ai": ["Claude", "Codex"]}' > ~/orangehouse-answers.json
python3 tools/installer/install.py --language zh-CN --answers ~/orangehouse-answers.json --yes
```

跑好的样子：每一样一行，带 `ok`，最后给出 `INSTALL-REPORT.md` 的位置。退出码 1 表示有一样没过自带测试，报告里写明是哪一样。

## 它做什么、不做什么

- 家规用它自己的安装程序装进你的文件夹，装完跑一次自检。
- 其余部分拷到 `<你的文件夹>/orangehouse/<名字>/`。
- 已经存在的跳过，不覆盖、不删除任何东西。
- 不建定时任务、不接聊天软件、不往外发任何东西，也不调用任何模型。这些步骤看各部分自己的说明。

## 测试

```bash
cd tools/installer && python3 -B -m unittest discover -s tests -v
```
