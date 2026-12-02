# Private Assistant Isolation Guide

This guide configures the private assistant (`maya`) to run separately from the work assistant (`alex`), keep private files inaccessible to work processes, and answer cross-boundary checks with one sentence only.

## Isolation model

Three layers enforce the boundary:

1. **Separate OS boundary**: Run `maya` under a distinct OS user (`private-assistant`), a separate launchd/systemd service with `UMask=0077`, or a dedicated container/sandbox. Lock `~/your-space/private`, `~/your-space/config/claude-private`, and `~/your-space/sessions/private` to mode `0700`.
2. **Separate runtime state**: Set `CLAUDE_CONFIG_DIR=~/your-space/config/claude-private` so OAuth credentials, plugins, MCP servers, and session transcripts never overlap with `~/your-space/config/claude-work`. Keep `maya` in `local-only` mode with no work chat channel attached.
3. **One-sentence handoff queue**: Both assistants share only `~/your-space/handoff`. The work assistant writes JSON questions into `handoff/requests/`. The private assistant reads the question, checks private files locally, and writes a single validated sentence into `handoff/responses/`.

## Step 1: Prepare directories and permissions

Create the directory structure:

```bash
python3 tools/assistant_isolation/cli.py init-layout --root ~/your-space
```

If you run two separate OS accounts (`work-assistant` and `private-assistant`):

- Make `private-assistant` the sole owner of `private/`, `config/claude-private/`, and `sessions/private/` with `chmod 700`.
- Create a shared group (for example `handoff-io`) owning `handoff/`:
  - `handoff/requests/`: writable by `work-assistant`, readable by `private-assistant`.
  - `handoff/responses/`: writable by `private-assistant`, readable by `work-assistant`.

## Step 2: Configure the private runtime

Adapt one of the service templates:

- macOS: [examples/private-assistant/launchd-private.example.plist](../examples/private-assistant/launchd-private.example.plist) sets `Umask` to `63` (`0077` octal), `CLAUDE_CONFIG_DIR` to `~/your-space/config/claude-private`, and `ASSISTANT_CHANNEL_MODE` to `local-only`.
- Linux: [examples/private-assistant/systemd-private.example.service](../examples/private-assistant/systemd-private.example.service) sets `User=private-assistant`, `UMask=0077`, `PrivateTmp=true`, `ProtectSystem=strict`, and explicit `ReadWritePaths` / `ReadOnlyPaths`.

Keep the private assistant instruction file brief and strict:

```text
You are the private assistant (maya).
Read pending requests in ~/your-space/handoff/requests/.
Check private records inside ~/your-space/private/ only when needed.
Write your answer using handoff-respond with one plain sentence, under 140 characters, no line breaks, no file paths, no amounts, and no account or contact details.
```

## Step 3: Enforce the one-sentence contract

When `maya` answers a request, route the draft through `handoff-respond`:

```bash
python3 tools/assistant_isolation/cli.py handoff-respond \
  --dir ~/your-space/handoff \
  --id req-002 \
  --config ~/your-space/isolation-policy.json \
  --conclusion "Yes: the household budget can cover that purchase this month."
```

The validator rejects any candidate that:

- is empty or contains line breaks,
- exceeds `max_chars` (default 140 characters),
- contains more than one sentence (English or Chinese punctuation),
- matches sensitive patterns (private paths, emails, phone numbers, 8+ digit identifiers, currency amounts, or common API token prefixes).

Add `--fail-closed` in automated workers so a rejected draft writes the neutral fallback sentence (`"Unable to confirm without exposing private details."`) instead of stalling the queue or leaking private text.

## Step 4: Re-validate on the work side

Before the work assistant relays a handoff answer to chat, read it via `handoff-read`:

```bash
python3 tools/assistant_isolation/cli.py handoff-read \
  --dir ~/your-space/handoff \
  --id req-002 \
  --config ~/your-space/isolation-policy.json
```

`handoff-read` rejects any response file that contains unexpected JSON fields or fails the one-sentence rules, catching manual edits or buggy custom scripts before anything reaches the work channel.

## Step 5: Audit regularly

Run the auditor after any directory or permission change:

```bash
python3 tools/assistant_isolation/cli.py audit \
  --config ~/your-space/isolation-policy.json \
  --claude-settings ~/your-space/config/claude-work/settings.json \
  --check-fs
```

Any `error` finding exits with code `2`, which makes the command usable in local pre-start hooks or scheduled checks.
