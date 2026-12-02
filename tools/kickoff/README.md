# kickoff

[中文说明](README.zh-CN.md)

AI sessions forget rules and project state; a startup script reads them from disk every time.

## Quick Start

Enter `tools/kickoff/` and run `kickoff.py` against the bundled `examples/` workspace:

```bash
cd tools/kickoff
python3 -B kickoff.py demo --space examples --prompt-version 3
```

Expected output:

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

Run the full walkthrough (normal start, version mismatch warning, missing file stop) and the test suite:

```bash
python3 -B demo.py
python3 -B -m unittest discover -s tests -v
```

## One-Liner for AI Project Instructions

First create `rules/`, `projects/` and `tasks.json` in your space, following `examples/`; neither the house rules setup nor the installer generates them. `<path to kickoff.py>` is `tools/kickoff/kickoff.py` in the repository, or `<your folder>/orangehouse/kickoff/kickoff.py` after the installer. Then paste this line into your AI project instructions (such as system prompts, custom instructions, or `CLAUDE.md`):

```text
Before doing any work in a new session, run `python3 <path to kickoff.py> <project> --space ~/your-space --prompt-version 3`, reply with the Verification Code, and stop if the command exits non-zero.
```

The verification code proves the new session read the live rules file instead of guessing from memory.

## What It Prints

Every run reads fresh files from disk and prints seven numbered blocks:

1. **Verification Code**: parsed from `Check-Code` (or `Passcode` / `校验暗号`) in `rules/iron-rules.md`.
2. **Iron Rules**: full contents of `rules/iron-rules.md`.
3. **Rule Directory**: full contents of `rules/index.md` mapping task types to rule files.
4. **Project Rules**: full contents of `projects/<project>/rules.md`.
5. **Project Status**: the `## Current Status` (or `## 当前状态`) section from `projects/<project>/README.md`.
6. **Open Tasks**: unfinished items from `tasks.json` belonging to `<project>` or marked global (empty project field).
7. **Next Files to Read**: file paths listed under `## Next Files to Read` (or `## 接下来要读`) in the project README, with `[OK]` or `[MISSING]` status.

## Failure and Warning Rules

- **Missing or empty required files**: `kickoff.py` prints every missing, empty, or malformed file to stderr and exits with code `1`. Required inputs are `rules/iron-rules.md` (with a verification code), `rules/index.md`, `projects/<project>/rules.md`, `projects/<project>/README.md` (with a non-empty status section), and valid `tasks.json`.
- **Prompt version check**: pass `--prompt-version N` to compare your AI instruction version against `Prompt-Version` in `rules/iron-rules.md`. When the versions differ, `kickoff.py` prints a `[WARNING]` banner at the top and still outputs the live brief (exit code `0`).
- **JSON output**: add `--json` when another local script consumes the brief.

## Workspace Layout

```text
~/your-space/
├── rules/
│   ├── iron-rules.md      # Verification code, prompt version, iron rules
│   └── index.md           # Rule directory by task type
├── projects/
│   └── demo/
│       ├── README.md      # Must include "## Current Status"
│       ├── rules.md       # Rules specific to this project
│       └── notes.md       # Extra reading referenced by README
└── tasks.json             # Task list (JSON array or {"tasks": [...]})
```

## Requirements and Boundaries

- Python 3.9+ standard library only, zero external packages.
- Offline and read-only on your workspace. It makes no network calls, invokes no models, sends no messages, and deletes no files.
