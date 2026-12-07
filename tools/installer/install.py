#!/usr/bin/env python3
"""OrangeHouse conversational installer. Standard library only, Python 3.9+.

Asks what you have, suggests which parts to install, copies them into your folder
and runs each part's own tests. It never overwrites or deletes anything, sends
nothing anywhere and calls no AI model.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RULES = "houserules"

# name -> (reason key, English description, Chinese description)
PARTS = {
    RULES: ("always", "House rules: templates, recycle bin, backup, write guard", "家规：模板、回收站、备份、写入拦截"),
    "kickoff": ("always", "Start-of-work program", "开工程序"),
    "writing-check": ("always", "Writing check", "写作检查"),
    "local-core": ("always", "Reviewer choice, scope check, fingerprints, privacy scan", "选核对方、范围检查、证据指纹、隐私扫描"),
    "outbox": ("always", "One outlet for messages to you", "统一出口"),
    "dispatch-lite": ("two_ai", "Four-step routing, evidence-backed independent review", "四步分线派活，带证据包独立验收"),
    "schedule-check": ("always_on", "Weekly check of scheduled programs", "定时程序每周复查"),
    "status-board": ("chat", "Single-message status board", "单条状态看板"),
    "daily-brief": ("chat_or_on", "Daily brief", "早报"),
    "reading-collector": ("reading", "Saving and reading cards", "收藏与阅读"),
    "assistant-isolation": ("private", "Two assistants, private side walled off", "两位助理与私事隔离"),
    "esp32-phone": ("phone", "Spare phone guide and controller", "专用手机教程和控制程序"),
}

TEXT = {
    "en": {
        "intro": "OrangeHouse installer. Press Enter to accept the value in [brackets].",
        "target": "Folder to install into",
        "name": "What should the assistant call you",
        "ai": "AI subscriptions or model APIs you have (comma separated)",
        "always_on": "Is there a computer that stays on all the time",
        "chat": "Do you want updates in a chat app",
        "reading": "Do you want to save links and read them later",
        "private": "Do you want private life handled by a separate assistant",
        "phone": "Do you have a spare iPhone and an ESP32-S3 board",
        "plan": "These parts will be installed:",
        "drop": "Numbers to leave out (comma separated, empty to keep all)",
        "go": "Install now",
        "cancel": "Nothing was installed.",
        "done": "Finished. Report:",
        "failed": "Some parts need attention. Read the report:",
    },
    "zh-CN": {
        "intro": "橙子之家安装向导。直接回车就用 [方括号] 里的值。",
        "target": "装到哪个文件夹",
        "name": "助理怎么称呼你",
        "ai": "你有哪些 AI 订阅或模型接口（逗号隔开）",
        "always_on": "有没有一台一直开着的电脑",
        "chat": "要不要在聊天软件里看进度",
        "reading": "要不要收藏链接以后看",
        "private": "私事要不要交给另一个单独的助理",
        "phone": "有没有闲置 iPhone 和 ESP32-S3 小板子",
        "plan": "准备安装这些：",
        "drop": "不想装的序号（逗号隔开，回车表示全装）",
        "go": "现在安装吗",
        "cancel": "什么都没装。",
        "done": "装好了。报告：",
        "failed": "有部分需要处理，请看报告：",
    },
}


def run(command: list, **options) -> subprocess.CompletedProcess:
    """Run a child Python with UTF-8 on every system, including Windows."""
    return subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=dict(os.environ, PYTHONUTF8="1"), **options,
    )


def detect_os() -> str:
    return {"Darwin": "mac", "Windows": "windows"}.get(platform.system(), "linux")


def available(repo: Path) -> list[str]:
    found = []
    for name in PARTS:
        source = repo / RULES if name == RULES else repo / "tools" / name
        if source.is_dir():
            found.append(name)
    return found


def recommend(answers: dict, parts: list[str]) -> list[str]:
    on = bool(answers.get("always_on"))
    chat = bool(answers.get("chat"))
    flags = {
        "always": True,
        "two_ai": len(answers.get("ai", [])) >= 2,
        "always_on": on,
        "chat": chat,
        "chat_or_on": chat or on,
        "reading": bool(answers.get("reading")),
        "private": bool(answers.get("private")),
        "phone": bool(answers.get("phone")),
    }
    return [p for p in parts if flags[PARTS[p][0]]]


def ask(prompt: str, default: str, read) -> str:
    value = read(f"{prompt} [{default}]: ").strip()
    return value or default


def ask_yes(prompt: str, default: bool, read) -> bool:
    while True:
        value = read(f"{prompt}? [{'Y/n' if default else 'y/N'}]: ").strip().lower()
        if not value:
            return default
        if value in ("y", "yes", "是", "要", "有"):
            return True
        if value in ("n", "no", "否", "不", "没有"):
            return False


def converse(language: str, read=input, say=print) -> dict:
    t = TEXT[language]
    say(t["intro"])
    answers = {
        "target": ask(t["target"], "~/your-space", read),
        "name": ask(t["name"], "Alex" if language == "en" else "小明", read),
        "ai": [a.strip() for a in ask(t["ai"], "Claude", read).replace("，", ",").split(",") if a.strip()],
    }
    for key, default in (("always_on", False), ("chat", False), ("reading", True), ("private", False), ("phone", False)):
        answers[key] = ask_yes(t[key], default, read)
    return answers


def copy_part(source: Path, destination: Path) -> str:
    if destination.exists():
        return "skipped"
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "_demo", "_test-runtime", ".DS_Store"))
    return "installed"


def run_tests(folder: Path) -> tuple[bool, str]:
    result = run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"], cwd=folder, timeout=600)
    lines = [line for line in result.stderr.splitlines() if line.startswith(("Ran ", "OK", "FAILED"))]
    return result.returncode == 0, " ".join(lines) or f"exit {result.returncode}"


def install_rules(repo: Path, target: Path, answers: dict, language: str) -> tuple[str, bool, str]:
    setup = repo / RULES / "setup.py"
    if (target / ".space").exists():
        status, note = "skipped", "house rules already present"
    else:
        command = [
            sys.executable, "-B", str(setup), "--target", str(target), "--name", answers["name"],
            "--os", detect_os(), "--language", language,
            "--always-on", "yes" if answers.get("always_on") else "no",
            "--ai", ", ".join(answers.get("ai", [])) or "none", "--chat-channel", "none",
            "--modules", "work,personal", "--yes",
        ]
        result = run(command, timeout=300)
        if result.returncode != 0:
            return "failed", False, (result.stderr or result.stdout).strip()[-400:]
        status = "installed"
        try:
            note = "check phrase: " + json.loads(result.stdout)["passphrase"]
        except (ValueError, KeyError):
            note = ""
    check = run([sys.executable, "-B", str(setup), "--check", "--target", str(target)], timeout=300)
    return status, check.returncode == 0, (note + "; self-check " + ("passed" if check.returncode == 0 else "failed")).strip("; ")


def install(repo: Path, answers: dict, chosen: list[str], language: str, test: bool = True) -> tuple[bool, Path, list[dict]]:
    target = Path(answers["target"]).expanduser().resolve()
    if target == repo.resolve() or repo.resolve() in target.parents:
        raise ValueError("target must be outside the repository folder")
    target.mkdir(parents=True, exist_ok=True)
    base = target / "orangehouse"
    base.mkdir(exist_ok=True)
    rows = []
    # House rules go first so that an empty target receives its templates.
    for name in sorted(chosen, key=lambda n: n != RULES):
        if name == RULES:
            status, ok, note = install_rules(repo, target, answers, language)
        else:
            destination = base / name
            status = copy_part(repo / "tools" / name, destination)
            ok, note = run_tests(destination) if test else (True, "tests not run")
        rows.append({"part": name, "status": status, "ok": ok, "note": note})
    number = 1
    report = base / "INSTALL-REPORT.md"
    while report.exists():
        number += 1
        report = base / f"INSTALL-REPORT-{number}.md"
    lines = ["# OrangeHouse install report", "", "| Part | Status | Check | Note |", "|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['part']} | {r['status']} | {'ok' if r['ok'] else 'FAILED'} | {r['note'].replace('|', '/').replace(chr(10), ' ')} |")
    lines += ["", "Each part has its own README in `orangehouse/<part>/`. Nothing was scheduled, connected or sent.", ""]
    report.write_text("\n".join(lines), encoding="utf-8")
    return all(r["ok"] for r in rows), report, rows


def main(argv=None, read=input, say=print, repo: Path = REPO) -> int:
    parser = argparse.ArgumentParser(description="OrangeHouse conversational installer")
    parser.add_argument("--language", choices=["en", "zh-CN"], default="en")
    parser.add_argument("--answers", help="JSON file with the answers, to run without questions")
    parser.add_argument("--yes", action="store_true", help="with --answers: install without asking to confirm")
    parser.add_argument("--dry-run", action="store_true", help="show the plan and write nothing")
    parser.add_argument("--list", action="store_true", help="list the parts found in this copy")
    parser.add_argument("--no-tests", action="store_true", help="copy only, skip each part's tests")
    args = parser.parse_args(argv)
    t = TEXT[args.language]
    column = 2 if args.language == "zh-CN" else 1
    parts = available(repo)
    if args.list:
        for name in parts:
            say(f"{name}: {PARTS[name][column]}")
        return 0
    try:
        if args.answers:
            answers = json.loads(Path(args.answers).read_text(encoding="utf-8-sig"))
            if not isinstance(answers, dict) or not answers.get("target"):
                say("answers file needs at least a \"target\"")
                return 2
            answers.setdefault("name", "Alex")
            ai = answers.get("ai", [])
            answers["ai"] = [ai] if isinstance(ai, str) else list(ai)
        else:
            answers = converse(args.language, read, say)
        chosen = recommend(answers, parts)
        if "parts" in answers:
            unknown = [p for p in answers["parts"] if p not in parts]
            if unknown:
                say("unknown parts: " + ", ".join(unknown))
                return 2
            chosen = list(answers["parts"])
        say("")
        say(t["plan"])
        for i, name in enumerate(chosen, 1):
            say(f"  {i}. {name}: {PARTS[name][column]}")
        if not args.answers:
            drop = read(t["drop"] + ": ").replace("，", ",")
            skip = {int(x) for x in drop.split(",") if x.strip().isdigit()}
            chosen = [name for i, name in enumerate(chosen, 1) if i not in skip]
        if args.dry_run or not chosen:
            say(t["cancel"])
            return 0
        if not (args.answers and args.yes) and not ask_yes(t["go"], False, read):
            say(t["cancel"])
            return 0
    except (EOFError, KeyboardInterrupt):
        say("\n" + t["cancel"])
        return 130
    try:
        ok, report, rows = install(repo, answers, chosen, args.language, test=not args.no_tests)
    except (OSError, ValueError) as error:
        say(f"error: {error}")
        return 2
    for r in rows:
        say(f"  {r['part']}: {r['status']}, {'ok' if r['ok'] else 'FAILED'} {r['note']}")
    say(f"{t['done'] if ok else t['failed']} {report}")
    return 0 if ok else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    sys.exit(main())
