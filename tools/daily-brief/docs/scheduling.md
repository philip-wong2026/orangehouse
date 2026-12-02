# Fixed-Time Scheduling

Run `daily_brief` at a fixed morning hour (for example, 08:30 local time). Because the tool records each generated date in `.daily_brief_state.json`, repeated triggers on the same day skip cleanly unless you pass `--force`.

## Option 1: cron (macOS / Linux)

Open your crontab with `crontab -e` and add one line:

```cron
30 8 * * * cd ~/your-space && /usr/bin/python3 -m tools.daily_brief --workspace ~/your-space --format text >> ~/your-space/briefs/cron.log 2>&1
```

To pipe the daily summary into your own notification script (such as a local webhook wrapper):

```cron
30 8 * * * cd ~/your-space && /usr/bin/python3 -m tools.daily_brief --workspace ~/your-space --format text | ~/your-space/bin/send-notify.sh
```

## Option 2: launchd (macOS)

Save the following plist to `~/Library/LaunchAgents/local.daily-brief.plist` and load it with `launchctl load ~/Library/LaunchAgents/local.daily-brief.plist`. Expand `~/your-space` to your home directory path when saving the plist, because `launchd` does not expand `~`.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>local.daily-brief</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>-m</string>
    <string>tools.daily_brief</string>
    <string>--workspace</string>
    <string>~/your-space</string>
    <string>--format</string>
    <string>markdown</string>
  </array>
  <key>WorkingDirectory</key>
  <string>~/your-space</string>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>8</integer>
    <key>Minute</key>
    <integer>30</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>~/your-space/briefs/launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>~/your-space/briefs/launchd.err.log</string>
</dict>
</plist>
```

## Option 3: systemd Timer (Linux)

Create `~/.config/systemd/user/daily-brief.service`:

```ini
[Unit]
Description=Generate daily morning briefing

[Service]
Type=oneshot
WorkingDirectory=%h/your-space
ExecStart=/usr/bin/python3 -m tools.daily_brief --workspace %h/your-space --format markdown
```

Create `~/.config/systemd/user/daily-brief.timer`:

```ini
[Unit]
Description=Run daily morning briefing at 08:30

[Timer]
OnCalendar=*-*-* 08:30:00
Persistent=true

[Install]
WantedBy=timers.target
```

Enable it:

```bash
systemctl --user daemon-reload
systemctl --user enable --now daily-brief.timer
```
