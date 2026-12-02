# Conversational installer

[中文说明](README.zh-CN.md)

Setting up many small tools by hand is easy to get half done. This program asks what you have, suggests which parts to install, copies them into your folder and runs each part's own tests, so you see what works instead of trusting that it does.

## Quick start

Needs Python 3.9 or newer. Run it from the repository root:

```bash
python3 tools/installer/install.py
```

It asks a few questions, shows the plan, lets you leave parts out and asks once more before writing anything. To look at the plan only, add `--dry-run`. For Chinese, add `--language zh-CN`.

## Without questions

```bash
printf '{"target": "~/orangehouse-demo-install", "name": "Alex", "ai": ["Claude", "Codex"]}' > ~/orangehouse-answers.json
python3 tools/installer/install.py --answers ~/orangehouse-answers.json --yes
```

Good looks like one line per part ending in `ok`, then the path of `INSTALL-REPORT.md`. Exit code 1 means a part failed its tests and the report says which one.

## What it does and does not do

- House rules are installed into your folder with their own setup program, followed by its self-check.
- Other parts are copied to `<your folder>/orangehouse/<part>/`.
- An existing file or part is skipped. Nothing is overwritten or deleted.
- Nothing is scheduled, connected to a chat service or sent anywhere. No AI model is called. Follow each part's README for those steps.

## Tests

```bash
cd tools/installer && python3 -B -m unittest discover -s tests -v
```
