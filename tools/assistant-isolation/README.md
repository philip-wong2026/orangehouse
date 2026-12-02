# Two Assistants and Private-Domain Isolation

[中文说明](README.zh-CN.md)

This package separates daily work chat from private personal records by running two independent assistants on the same machine:

- **Work assistant (`alex`)**: runs Claude Code with an official chat channel plugin inside `~/your-space/work`. It reads and writes work notes, code, and task lists, and answers directly in chat.
- **Private assistant (`maya`)**: runs as a separate local process inside `~/your-space/private` with its own `CLAUDE_CONFIG_DIR`, session logs, and OS permissions (`0700`). When the work side asks a question that depends on private records, `maya` returns a single validated sentence through a file queue and keeps all source details inside the private zone.

## Why separate at the OS level

Prompt rules alone break down when one process holds access to both work projects and private records. A single command, file read, or chat log dump can carry personal numbers, medical notes, or household accounts into a work chat thread.

Separating the two assistants at the OS level gives each one its own working directory, config directory, session directory, and file permissions. The work assistant has no permission to read `~/your-space/private`, and the private assistant does not connect to the work chat plugin. Cross-boundary communication moves through `~/your-space/handoff`, where a validator rejects multi-sentence replies, line breaks, file paths, currency amounts, phone numbers, email addresses, and token prefixes.

## Repository layout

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

## Quick start

Run every command on this page from the `tools/assistant-isolation` folder of the repository:

```bash
cd tools/assistant-isolation
```

All tools use the Python 3 standard library with no external packages.

### 1. Audit the example configuration

```bash
python3 tools/assistant_isolation/cli.py audit \
  --config examples/private-assistant/isolation-policy.example.json \
  --claude-settings examples/work-assistant/claude-settings.example.json
```

Expected output:

```text
Audit result: PASS (0 errors, 0 warnings)
```

### 2. Initialize a local isolated workspace

```bash
python3 tools/assistant_isolation/cli.py init-layout --root ~/your-space
```

This creates sibling directories for work and private assistants, sets `0700` permissions on `private/`, `config/claude-private/`, and `sessions/private/`, creates `handoff/requests/` and `handoff/responses/`, and writes `~/your-space/isolation-policy.json`.

Then run a live filesystem check:

```bash
python3 tools/assistant_isolation/cli.py audit \
  --config ~/your-space/isolation-policy.json \
  --check-fs
```

### 3. Validate a one-sentence conclusion

Valid reply:

```bash
python3 tools/assistant_isolation/cli.py check-conclusion \
  --text "Yes: Thursday evening is free after 19:00."
```

Rejected reply (leaks a currency amount and uses two sentences):

```bash
python3 tools/assistant_isolation/cli.py check-conclusion \
  --text "Yes, you have $2,400 left in checking. Go ahead and order it."
```

### 4. Exchange a handoff question and answer

Work side writes a request:

```bash
python3 tools/assistant_isolation/cli.py handoff-request \
  --dir ~/your-space/handoff \
  --id req-001 \
  --topic schedule \
  --question "Is Thursday evening open for a team dinner?"
```

Private side writes a validated single-sentence conclusion:

```bash
python3 tools/assistant_isolation/cli.py handoff-respond \
  --dir ~/your-space/handoff \
  --id req-001 \
  --conclusion "Conflict: Thursday evening already has a personal appointment."
```

Work side reads and re-validates the response:

```bash
python3 tools/assistant_isolation/cli.py handoff-read \
  --dir ~/your-space/handoff \
  --id req-001
```

If you pass `--fail-closed` to `handoff-respond`, any draft that fails validation is replaced with the policy fallback message instead of leaking raw details.

## Guides

- [Work Assistant Channel Guide](docs/work-assistant-channel-guide.md): install an official Claude Code chat channel plugin, restrict sender IDs, isolate `CLAUDE_CONFIG_DIR`, and block private paths in `settings.json`.
- [Private Assistant Isolation Guide](docs/private-assistant-isolation-guide.md): run the private assistant as a separate OS process or account, lock down directory modes, and enforce the one-sentence conclusion contract.

## Running tests

```bash
python3 -m unittest discover -s tests -v
```

## Boundaries and limits

- All configs under `examples/` are templates with placeholder names (`alex`, `maya`) and paths (`~/your-space`). Replace bot tokens and sender IDs locally, and keep real tokens out of version control.
- The regex checks in `conclusion.py` catch common sensitive patterns (paths, currency amounts, emails, phone numbers, long numeric IDs, token prefixes) and block multi-sentence output, but they cannot inspect arbitrary prose meaning. Keep the private assistant prompt narrow as well.
- File mode checks (`0700`) enforce isolation across separate OS accounts. If both processes run as the same OS user, rely on separate containers, virtual machines, or sandbox profiles for hard OS isolation.
