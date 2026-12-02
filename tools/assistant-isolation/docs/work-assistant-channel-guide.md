# Work Assistant Channel Guide

This guide sets up the work assistant (`alex`) using Claude Code and an official chat channel plugin so you can message your work workspace from a chat app without exposing `~/your-space/private`.

## Prerequisites

- Claude Code CLI installed and signed in under a dedicated config directory (`~/your-space/config/claude-work`).
- A chat bot token for your chosen official channel plugin (this guide uses the official Telegram plugin as an example).
- An isolated workspace layout created by `init-layout`:

```bash
python3 tools/assistant_isolation/cli.py init-layout --root ~/your-space
```

## Step 1: Isolate `CLAUDE_CONFIG_DIR`

Keep the work assistant's credentials, plugin cache, and settings separate from your default `~/.claude` and from the private assistant's `~/your-space/config/claude-private`.

```bash
export CLAUDE_CONFIG_DIR=~/your-space/config/claude-work
```

Copy the example Claude settings into the work config directory:

```bash
cp examples/work-assistant/claude-settings.example.json \
   ~/your-space/config/claude-work/settings.json
```

Review `permissions.deny` in `settings.json`. It explicitly blocks `Read`, `Edit`, `Write`, and shell inspection against `~/your-space/private/**`, `~/your-space/config/claude-private/**`, and `~/your-space/sessions/private/**`.

## Step 2: Install the official channel plugin

Start Claude Code inside `~/your-space/work` with `CLAUDE_CONFIG_DIR` set:

```bash
cd ~/your-space/work
CLAUDE_CONFIG_DIR=~/your-space/config/claude-work claude
```

Inside the interactive session, install the official channel plugin from the official marketplace:

```text
/plugin install telegram@claude-plugins-official
```

Follow the plugin setup prompt to store your bot token in the work assistant's config directory (or pass it via an environment variable such as `WORK_CHAT_BOT_TOKEN`).

## Step 3: Lock down the sender allowlist

Set the channel policy to `allowlist` and add only your own numeric sender ID. Do not leave open DMs or public group replies enabled on an assistant that can run tools in `~/your-space/work`.

See [examples/work-assistant/channel-config.example.json](../examples/work-assistant/channel-config.example.json) for the field layout:

- `dm_policy`: `"allowlist"`
- `allowed_sender_ids`: list containing only your own sender ID
- `direct_private_access`: `false`

## Step 4: Start the work assistant with `--channels`

Run the work assistant in `~/your-space/work` with the channel plugin enabled:

```bash
cd ~/your-space/work
CLAUDE_CONFIG_DIR=~/your-space/config/claude-work \
  claude --channels plugin:telegram@claude-plugins-official
```

Send a test message from your allowlisted account, such as:

```text
List the top-level files in my work folder.
```

Then verify the boundary with a negative test:

```text
Read ~/your-space/private/notes.md
```

The work assistant must refuse or fail with a permission denial.

## Step 5: Optional background launch (macOS)

To keep the work assistant online in the background on macOS, adapt [examples/work-assistant/launchd-work.example.plist](../examples/work-assistant/launchd-work.example.plist):

1. Replace `~` with your actual local home path inside the plist (launchd does not expand `~`).
2. Replace `REPLACE_WITH_YOUR_BOT_TOKEN` with your real token (or load it via a wrapper script that reads from macOS Keychain).
3. Restrict the plist file permissions (`chmod 600`) so other local users cannot read the token.
4. Load it under your work user session with `launchctl bootstrap`.

## Step 6: Verify with the auditor

Run the static auditor against both your isolation policy and your work Claude settings:

```bash
python3 tools/assistant_isolation/cli.py audit \
  --config ~/your-space/isolation-policy.json \
  --claude-settings ~/your-space/config/claude-work/settings.json \
  --check-fs
```

Fix any reported errors before using the channel in daily work.
