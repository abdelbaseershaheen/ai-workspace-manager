# AI Workspace Manager

[![CI](https://github.com/abdelbaseershaheen/ai-workspace-manager/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/abdelbaseershaheen/ai-workspace-manager/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/abdelbaseershaheen/ai-workspace-manager)](https://github.com/abdelbaseershaheen/ai-workspace-manager/releases/latest)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
![Platform: Windows](https://img.shields.io/badge/platform-Windows-0078D6.svg)

**Persistent, recoverable Claude Code sessions on Windows.**

If you run many Claude Code sessions across many projects, a reboot, crash, or Windows update
wipes out your whole workspace. AI Workspace Manager records which conversations were open,
where, and what state they were in. After a restart it reopens each one **exactly**, using
`claude --resume <session-id>` in its original folder.

Created and maintained by **Abdelbaseer Shaheen**:
[GitHub @abdelbaseershaheen](https://github.com/abdelbaseershaheen) ·
abdelbaseershaheen4553@gmail.com

> Independent project, not affiliated with or endorsed by Anthropic.

## Features

- **Dashboard and tray app** (PySide6). Shows every project and conversation with its live state:
  working, waiting for you, idle, exited, or lost.
- **Recovery center.** After a crash or reboot it lists interrupted conversations, shows how each
  one ended (normal exit, Windows shutdown, or suspected crash), and restores them in Windows
  Terminal with one click.
- **Never replays anything.** Commands that were running when a session died are listed as
  *unknown outcome* for you to verify. They are never re-run automatically.
- **Exact identity.** Sessions are tracked by session id plus process creation time, so a reused
  PID is never mistaken for a live session.
- **Projects.** Favorites, categories, per-project monitoring on/off, and a privacy mode that stores
  metadata only.
- **Notifications** when Claude needs approval, is waiting for input, or a session stops unexpectedly.
- **Optional start with Windows** (per-user, reversible), with automatic restore on login if you
  enable it.
- **Local-first.** Everything stays in a local SQLite database. No account or API key needed.

## How it works

```
claude.exe --hook--> collector --> SQLite (WAL) <-- monitor / UI
                     claude agents --json + process probe --^
```

- A small stdlib-only **collector** is registered as a Claude Code
  [hook](https://code.claude.com/docs/en/hooks) for session and tool events. It always exits 0,
  so it can never block Claude.
- A **monitor** reconciles the recorded state with reality every few seconds (live processes,
  `claude agents --json`, Windows shutdown events) and classifies how each session ended.
- **Restore** opens one Windows Terminal tab per conversation, running `claude --resume <id>`
  in the right directory.

Design details: [docs/PHASE0_ANALYSIS.md](docs/PHASE0_ANALYSIS.md),
[docs/STATE_MODEL.md](docs/STATE_MODEL.md), decisions in [KNOWLEDGE_BASE.md](KNOWLEDGE_BASE.md).

## Requirements

- Windows 10/11
- Python 3.12+
- [Claude Code](https://code.claude.com) on `PATH`
- Windows Terminal (recommended; falls back to a console window)

## Download (no Python needed)

1. Download `AIWorkspaceManager.exe` from the
   [latest release](https://github.com/abdelbaseershaheen/ai-workspace-manager/releases/latest)
   and put it in a permanent folder, for example `%LOCALAPPDATA%\Programs\AIWorkspaceManager\`.
   The Claude Code hooks point at this file, so don't move it afterwards (if you do,
   reinstall the hooks).
2. Run it. The build isn't code-signed yet, so Windows SmartScreen may warn you: choose
   **More info → Run anyway**. You can check the SHA-256 against the one in the release notes.
3. Open **Settings → Claude Code hooks → Install / update…** to start tracking sessions.
   Sessions that are already running are tracked from their next event.

## Install from source

```powershell
git clone https://github.com/abdelbaseershaheen/ai-workspace-manager.git
cd ai-workspace-manager
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[ui]"

aiwm hooks preview      # show exactly what would change in ~/.claude/settings.json
aiwm hooks install      # back up settings.json, then add the hook entries
aiwm ui                 # start the dashboard + tray
```

Build a single `.exe` (optional): `pip install pyinstaller`, then `python packaging\build_exe.py`.

### CLI

| Command | What it does |
|---|---|
| `aiwm status` | conversations and their state |
| `aiwm reconcile` | compare recorded sessions with reality and print a recovery report |
| `aiwm restore [--dry-run]` | restore the previous workspace (`--interrupted`, `--ids` also available) |
| `aiwm hooks status\|preview\|install\|uninstall` | manage the Claude Code hook integration |
| `aiwm startup status\|enable\|disable` | start with Windows (per-user) |
| `aiwm backup` | consistent database backup |

### Uninstall

In the app, untick **Settings → Start with Windows**, then click **Settings → Claude Code hooks →
Remove…**. From source, run:

```powershell
aiwm startup disable
aiwm hooks uninstall    # removes only this app's hook entries
```

Data lives in `%LOCALAPPDATA%\AIWorkspaceManager`; delete that folder to remove it.

## Privacy

- Never reads Claude credentials (`~/.claude/.credentials.json`, `sessions/*.key`).
- Stores only what it needs: the last prompt or objective, tool names, and command summaries,
  with secrets redacted. Privacy mode stores metadata only; monitoring can be turned off per project.
- Nothing is sent anywhere.

## Known limitations

- Windows only, for now.
- The hook adds about 150–200 ms per event (Python startup).
- "Needs approval" can linger until the approved tool finishes.

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) (commits need a DCO sign-off)
and [SECURITY.md](SECURITY.md).

## License

Copyright 2026 Abdelbaseer Shaheen. Licensed under the [Apache License 2.0](LICENSE).
Redistributions must keep the [NOTICE](NOTICE) file with the original author attribution.
