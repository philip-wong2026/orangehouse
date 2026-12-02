<p align="right"><b>English</b> · <a href="README.zh-CN.md">简体中文</a></p>

# OrangeHouse

**A private AI system for your home. AI forgets. Programs don't.**

She is one folder of your records on your own computer, plus small programs that keep her honest. The rules, the memory and the checks are files and programs at home, so they don't depend on any AI remembering them. She runs on the AI subscriptions you already pay for.

**Read this first:** all 13 batches are released; everything tagged `Runs today` is in this repository. They are separate general-purpose tools and call no real model. Connecting a chat service, scheduling and wiring hardware are steps you do yourself. The spare-phone batch has only been run without hardware; it has not been tried on real hardware from this repository.

[What is released](#what-is-released) · [Quick start](#quick-start) · [What she does for you](#what-she-does-for-you) · [How she does it](#how-she-does-it) · [Install](#install) · [Changelog](#changelog)

---

## Let your AI assistant install it

Use an assistant that can run commands on your computer, such as Claude Code or Codex, on a Mac or a Windows PC. Send it the address of this repository together with this message:

```
Install the OrangeHouse from this repository on this computer. Read docs/AGENT-INSTALL.md in full first, then follow it. Ask me the questions and show me the plan before writing anything. Do not overwrite or delete my files.
```

The project website has a ready-to-copy version; the link is in the description at the top of this repository.

---

## What is released

| Batch | What | Status |
|---|---|---|
| 1 | [Writing check](tools/writing-check/README.md): flags stock phrases in text you plan to publish. 35 tests | Released 2026-12-01 · `Runs today` |
| 2 | [House rules](houserules/README.md): templates, recycle bin, backup, write guard, state check, task list. 121 tests | Released 2026-12-01 · `Runs today` |
| 3 | [Five local collaboration tools](tools/local-core/README.md). 36 tests | Released 2026-12-01 · `Runs today` |
| 4 | [Start-of-work program](tools/kickoff/README.md). 15 tests | Released 2026-12-01 · `Runs today` |
| 5 | [One outlet (the sender gate)](tools/outbox/README.md). 18 tests | Released 2026-12-01 · `Runs today` |
| 6 | [Single-message status board](tools/status-board/README.md). 26 tests | Released 2026-12-01 · `Runs today` |
| 7 | [Daily brief](tools/daily-brief/README.md). 18 tests | Released 2026-12-01 · `Runs today` |
| 8 | [Weekly check of scheduled programs](tools/schedule-check/README.md). 27 tests | Released 2026-12-01 · `Runs today` |
| 9 | [Reading cards](tools/reading-collector/README.md). 23 tests | Released 2026-12-01 · `Runs today` |
| 10 | [Splitting work by quota left (minimal version)](tools/dispatch-lite/README.md). 17 tests | Released 2026-12-01 · `Runs today` |
| 11 | [Two assistants, private side walled off (guide and checkers)](tools/assistant-isolation/README.md). 30 tests | Released 2026-12-01 · `Runs today` |
| 12 | [Conversational installer](tools/installer/README.md). 9 tests | Released 2026-12-01 · `Runs today` |
| 13 | [Spare phone (ESP32) guide and controller](tools/esp32-phone/README.md). 27 tests | Released 2026-12-01 · `Runs today` |

Everything marked `Runs today` has had its own tests run. Items marked `Not scheduled` have no dates.

---

## Quick start

`Runs today` · about two minutes · needs Python 3.9 or newer and nothing else.

To set everything up at once, run the installer from the repository root. It asks a few questions, then runs the house rules' self-check and each other part's own tests. Get the files first (next paragraph):

```bash
python3 tools/installer/install.py
```

To try the parts one by one, read on.

Get the files first: press the green Code button on this page, then download the ZIP or copy the address for `git clone`. Open a terminal inside the folder you got and run these three commands in order.

**1. Check a piece of text for stock phrases.** It reads this page and should find nothing.

```bash
python3 tools/writing-check/check.py README.md
```

Good looks like this, with exit code 0:

```
== README.md: 0 block, 0 warn
result: pass
```

**2. Install the house rules into a new demo folder.** Nothing outside that folder is touched, and nothing is sent anywhere.

```bash
python3 houserules/setup.py --target ~/orangehouse-demo --name Alex --os mac --language en --always-on no --ai Claude --chat-channel none --modules work,personal --yes
```

Good looks like `"ok": true` near the top, a random check phrase under `passphrase`, and a list of the 30 files it created.

**3. Run the self-check on what you just installed.**

```bash
python3 houserules/setup.py --check --target ~/orangehouse-demo
```

Good looks like `"ok": true` again, followed by two warnings. Both are expected on a fresh install: the off-site backup is not confirmed yet, and no protected folder is registered yet.

To undo it, delete the `orangehouse-demo` folder. What the installer put in the folder you chose is yours to delete too.

These commands were run on a Mac with Python 3.9 and 3.14 on 2026-12-01. Tests for Windows, macOS and Linux run automatically on GitHub machines; nobody has yet tried it by hand on a personal Windows PC. On Windows, use `py -3` instead of `python3`.

### Four more to try: batches 3, 4, 5 and 10

`Runs today` · Each batch has its own README. Start every command below from the repository root.

**Batch 3, five local collaboration tools.** Pick a different AI to check a piece of work, plan who does it, check which files may change, fingerprint evidence and scan for private details before release.

```bash
(cd tools/local-core && python3 -B demo.py)
```

Good looks like a short list that includes `"external_calls": 0`.

**Batch 4, the start-of-work program.** It reads the rules, project status, open tasks and a check phrase from disk.

```bash
(cd tools/kickoff && python3 -B kickoff.py demo --space examples --prompt-version 3)
```

Good looks like seven numbered parts, the first one showing the check phrase `ORANGE-LANTERN-42`.

**Batch 5, the one outlet.** Everything meant for the owner goes through one gate with four levels. It ships with a screen channel and a file channel only.

```bash
(cd tools/outbox && python3 -B demo.py)
```

Good looks like a walk through the four levels, dedup, the daily limit, quiet hours and retries, ending with exit code 0.

**Batch 10, work split by quota left, with independent review (minimal version).** The worker's provider can never review its own work. It ships with fake executors; write your own adapter for a real model.

```bash
(cd tools/dispatch-lite && python3 -B demo.py)
```

Good looks like a last line reading `Demo completed successfully.`

---

## One task, start to finish

<p align="center"><img src="docs/assets/flow.svg" alt="How one task travels: you ask, a program opens a task card, one AI works, another AI checks, a program gates it, then it ships or you are told" width="900"></p>

Every step marked on the picture has a matching tool in the repository today. They are separate small tools; no single command wires the whole path together yet.

---

## Why I built her

I had several AIs open at once: Claude and ChatGPT on the computer, an assistant on my phone, Codex writing programs. All of them were smart. None of them were reliable.

Two things drove me mad. I'd write down a rule, and two days later a new session would break it as if it had never existed. And everything I'd discussed was scattered across apps, so switching AI meant explaining my life from the start.

So I stopped adding rules and turned them into programs. A rule that matters is now a check that runs whether or not the AI remembers it. I also stopped hoping one AI would remember me. My records went into one folder at home, and whoever does the work reads it first.

I use this system at home every day. The live numbers from my home are not in this repository. This repository is the general version, released in batches.

---

## What she does for you

Each block has a scene and a tag.

- **One place for your records.** Work, family, study, money and the system itself sit in one folder of plain files that any AI can read. Every project has a "current status" section, so a new session knows where things stand without you retelling it. `Runs today` (house rules)
- **Two assistants, one for work and one for private life.** Work goes to one, private matters to the other, and only a one-sentence conclusion crosses over. The repository gives you the guide, example configs and checkers; you build the assistants with your own official clients and set the system permissions as the guide says. `Runs today` (batch 11)
- **A background team.** Several AI subscriptions take turns by how much quota each has left, and the one doing the work never checks its own work. A task list comes with the house rules, `Runs today`. A minimal version of the quota part `Runs today` (batch 10).
- **The board and the morning brief.** One message that keeps refreshing shows what is out, what is stuck and what waits for you; the brief is built from local files and covers the past day. Hooking them to a chat service is up to you. `Runs today` (batches 6 and 7)
- **Saving and reading.** Give the program a link and get a card you can search later. `Runs today` (batch 9)
- **Radar.** You pick sources you trust. Each week she reads them and flags what deserves a look. `Not scheduled`
- **Shared libraries.** A password vault, a list of what each assistant can do, and one command to add a new assistant. `Not scheduled`
- **Looking after the house.** Photos, smart home, home cinema, cloud drives. `Not scheduled`
- **A phone of her own.** An old phone plus a small ESP32 board: a program reads the screen, taps the phone, and stops at payment, verification-code or passcode screens. `Runs today` (batch 13, without hardware)
- **Apple devices.** Watch health data lands in your records every day. `Not scheduled`
- **Many devices, one set of records.** Two computers share one folder. `Not scheduled`
- **Your family can have assistants too.** Build another copy with the same isolation approach so each person's private things stay apart. The guide is in batch 11.

---

## How she does it

- **Memory is a folder.** Everything she knows is an ordinary file you can open. Switching AI changes nothing. `Runs today` (house rules)
- **Every session starts by reading the rules.** A start-of-work program prints the rules, the project status, open tasks and a check phrase. If the AI can repeat the phrase, it read them. `Runs today` (batch 4). The required-reading list is in the house rules.
- **Every task passes six checkpoints, each run by a program.** Write guard, recycle bin, backup and the task list that asks for evidence are in the house rules; reviewer choice, scope check, evidence fingerprint and privacy scan are in batch 3; the start-of-work program is batch 4; the one outlet is batch 5. `Runs today`

<p align="center"><img src="docs/assets/rules.svg" alt="Six checkpoints for one task, each marked with what runs today or when it is released" width="860"></p>

- **One outlet, four levels.** Now, single, tomorrow's brief, log only. Quiet hours can be switched on, and then minor things wait for the brief. `Runs today` (batch 5)
- **Scheduled programs check themselves every week.** `Runs today` (batch 8)
- **Someone keeps watch.** A patrol checks that handed-out work got done. `Not scheduled`
- **Private areas are walled off by the system,** with folder permissions and a separate process, not by asking the AI nicely. `Runs today` (batch 11 guide and checkers)
- **Official clients only.** She calls each provider's own client and never takes or forwards your subscription login. The minimal version in batch 10 states this rule; you connect real models with your own adapter.
- **Hard to break.** Deleted files go to a bin for 30 days, important files are backed up before every change, and only one session writes a given file at a time. `Runs today` (house rules)
- **She checks on herself.** A weekly health report. `Not scheduled`

---

## What went wrong along the way

**Rules got written and ignored.** The more I added, the less the AI listened. So I settled on one principle: to change a behaviour, make it a program. If a program can take over, let it. If not, block the action first. If that fails, at least raise an error. Writing a rule is the last resort.

**"Done" when it wasn't.** The most common problem. Now every task comes back with evidence, and a different AI checks it. A check program doesn't count as installed until it has run where it is used.

**The checkers broke too.** I once added a rule for handing out work and 13 background programs had every task blocked. 461 rejections in three days, and nobody noticed. Now there are regression tests and every rejection gets logged.

**Stuck after a power cut.** A program that held a slot never let go of it, and the next day's radar produced nothing. A cleanup program now frees slots left by dead processes.

**Subscriptions and quota.** One subscription lapsed, and Claude once used 11% of a week's quota in a single day. Usage is now paced by the day.

**Some things didn't work.** A voice version of the private assistant took 41 to 65 seconds per reply and sometimes lost content. It is shelved, with the code kept.

**The machine runs; the money hasn't come.** The system works every day. None of the dozen or so projects I run on it has made money yet.

**Not solved yet:**
- Summaries hide private details by keyword, not by full detection, so something can slip through.
- Reaching home from outside takes 10 to 70 seconds the first time.
- Only the first layer of network security checks is installed.
- The installer only copies and self-tests; scheduling and chat connections are still manual.

<details>
<summary>More that went wrong</summary>

- An assistant's background path could read key files and press "approve" as me. It now runs in isolation, and the buttons accept only the assistant itself.
- Approval cards once reached my phone at night, and after 30 minutes without a tap the post went out by default. Nothing minor is sent at night now.
- The watchdog blocked normal work by reading "log progress and write a file" as tampering with the core. Fixed at the root.
- Connection scripts lost execute permission, a sync drive stopped halfway, and a proxy setting choked new containers. Each is on record with an alert.

</details>

---

## What you need

| | Minimum | What I use |
|---|---|---|
| Always-on computer | Any Mac that stays on (Apple silicon recommended) | Mac mini + external SSD |
| Phone | WeChat or Telegram | A phone with both |
| AI | At least one subscription or model API | Claude, Codex, Antigravity, WorkBuddy |
| Second computer | Not needed | A laptop linked to the Mac mini |
| Folder sync | Not needed with one computer | A sync drive across both |
| Reaching home from outside | Not needed | A private network tool |
| A phone of her own (optional) | An old phone + ESP32-S3 board | An older iPhone |

**In mainland China:** Claude, ChatGPT and Gemini are not officially available. You can use a domestic pay-as-you-go model instead; you write the adapter yourself.

---

## How it runs

<p align="center"><img src="docs/assets/architecture.svg" alt="How OrangeHouse runs" width="900"></p>

Her day:

<p align="center"><img src="docs/assets/day.svg" alt="Her day" width="900"></p>

Which parts of these pictures exist today is in [What is released](#what-is-released).

---

## Install

Today: the three commands in [Quick start](#quick-start) are the install. The house-rules part also has its own guide in [`houserules/`](houserules/), including how to install it by talking to your AI.

The shortest way is the installer command at the top of Quick start. It only copies and self-tests, and never overwrites a file.

## Changelog

She isn't finished. I use her every day, and what goes wrong and how I fix it will be recorded here.

- **2026-12-01**: Batches 6, 7, 9, 11 and 13 and the installer are in: [`tools/status-board`](tools/status-board/), [`tools/daily-brief`](tools/daily-brief/), [`tools/reading-collector`](tools/reading-collector/), [`tools/assistant-isolation`](tools/assistant-isolation/), [`tools/esp32-phone`](tools/esp32-phone/), [`tools/installer`](tools/installer/).
- **2026-12-01**: Batches 3, 4, 5 and 10 are in: [`tools/local-core`](tools/local-core/), [`tools/kickoff`](tools/kickoff/), [`tools/outbox`](tools/outbox/), [`tools/dispatch-lite`](tools/dispatch-lite/). The home page was rewritten with a quick start and diagrams.
- **2026-12-01**: Batch 8 is in: [`tools/schedule-check`](tools/schedule-check/), a script that lists your scheduled jobs (launchd plist files and crontab text), checks that each one's program exists and how its last run went, and writes a one-page report with problems first. A result it can't find is reported as unknown, never as fine. 27 tests pass, and the demo only reads made-up example files.
- **2026-12-01**: Batch 2 is in: [`houserules/`](houserules/), the house-rules part. Templates, recycle bin, backup, a write-guard hook, a state check and a task list, with the 121 tests it shipped with (all pass here). It works on its own, and its [README](houserules/README.md) shows how to install it by talking to your AI.
- **2026-12-01**: Batch 1 is in: [`tools/writing-check`](tools/writing-check/), a script that flags stock phrases in text you plan to publish, with English and Chinese phrase lists, tests, and four MIT-licensed writing guides kept with their authors' credit and licenses.
- **2026-11-30**: Direction set as a complete home AI system; first draft of this page.

## Credits

Built on Lauren Tan's (poteto) idea that an agent's work only counts once it can be verified, and extended from one person's workspace to a whole household.

## License

MIT © OrangeHouse contributors
