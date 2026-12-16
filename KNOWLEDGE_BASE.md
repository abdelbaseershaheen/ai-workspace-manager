# Project Knowledge Base

> Read before changing things; add after every non-obvious decision or incident.

**Last Updated:** 2026-12-12

## 1. Architecture & Key Decisions

| # | Decision | Alternatives rejected | Why (evidence) |
|---|---|---|---|
| D1 | Hook collector writes **directly to SQLite** (WAL, synchronous=FULL, busy_timeout 700 ms); spool file only on failure | spool-first + ingester | toy probe: direct 70 ms vs spool 101 ms. Real collector end-to-end: 166 ms median (startup floor ~65 ms) — 100 ms target NOT met |
| D2 | Liveness = pid alive **AND** creation FILETIME equal (ctypes `GetProcessTimes`) | psutil create_time (float), boot id | FILETIME equals Claude's own registry `procStart` exactly (6/6 verified); Fast Startup (HiberbootEnabled=1) makes boot id unreliable → corroboration only |
| D3 | Primary live discovery = `claude agents --json` (documented, 0.2 s); registry `sessions/<pid>.json` = corroboration + procStart | registry only | documented beats undocumented; registry never read for `*.key` |
| D4 | Execution bound by session_id via SessionStart (hook ppid == claude.exe) or discovery — **not** by the launcher | track wt.exe pid | `wt.exe` returns immediately; hook parent verified to be claude.exe |
| D5 | One reconcile path for startup and every heartbeat | separate startup recovery code | the reboot path gets exercised every 12 s instead of once a month |
| D6 | Hooks run from a **copied runtime** in `%LOCALAPPDATA%\AIWorkspaceManager\runtime` with the base interpreter, exec form, `-I` | point at repo/venv | a broken repo edit or venv must never break hooks in all running sessions; venv python.exe is a launcher stub |
| D7 | Restore uses `--resume <exact id>`; new conversations use `--session-id <uuid>` | `--continue` | `--continue` can resume the wrong conversation; `--session-id` reuse is refused by Claude (verified) |
| D8 | Termination: no evidence ⇒ `unexpected_termination_suspected`; OS events 1074/41/6008 in (last_seen, now] ⇒ `system_shutdown_observed` | guess cause from gaps | spec: never invent causes; event log readable without admin (verified) |
| D9 | Snapshots recorded only when open-set membership changes and never empty | snapshot at shutdown | shutdown hooks are unreliable; latest non-empty snapshot before this instance started == pre-crash workspace |
| D10 | Core + collector stdlib-only; PySide6 only for UI | psutil in core | collector runs in every session with `-I`; fewer deps = fewer failure modes |

## 2. Lessons

### Lesson 1: A venv `python.exe` on Windows is a launcher, not the interpreter
- **Date:** 2026-12-12
- **Data:** acceptance A1 recorded pid 20636 for a sim agent whose Popen pid was 16308.
- **Root cause:** `.venv\Scripts\python.exe` (venvlauncher) spawns the base interpreter as a child; the script runs in the child.
- **Action:** sim agents use `sys._base_executable`; hook installer uses the base interpreter (D6).
- **Rule:** never assume a Popen pid is the pid running your code when launching through venv python or wt.exe.

### Lesson 2: A missing hook script BLOCKS Claude
- **Date:** 2026-12-12
- **Data:** `python -I C:/nope.py` → exit code 2; Claude Code treats exit 2 as a blocking error on PreToolUse/UserPromptSubmit/Stop.
- **Root cause:** the interpreter, not our script, chooses the exit code when the script can't be opened (runtime redeploy window, deleted data dir).
- **Action:** handler = `python -I -c <bootstrap>` that runs the script inside `try/except BaseException` and `os._exit(0)`; tested with runtime deleted.
- **Rule:** a hook's exit code must be guaranteed by code that is always present, never by the file it loads.

### Lesson 3: `repr()` of a Windows path doubles backslashes
- **Date:** 2026-12-12
- **Data:** after the bootstrap change, `uninstall` left all 15 handlers behind (tests caught it).
- **Root cause:** handler identification searched for the runtime path, but inside the `-c` code it appears as `C:\\Users…`.
- **Action:** normalise `\\`→`\` before matching.
- **Rule:** when identifying our own config entries, test install→uninstall round-trip byte-for-byte.

## 3. Known Failure Modes

| Failure mode | Detection | Mitigation |
|---|---|---|
| DB locked/unavailable during hook | collector.log "spooled" line; spool/*.json present | spool ingested on next reconcile/monitor tick (A8) |
| Stale registry file after crash | pid dead or creation time mismatch | never registered (tested) |
| Transcript deleted by `cleanupPeriodDays` | `find_transcript` None | restore plan reports it; recovery_state manual_intervention |
| Hook config invalid JSON | `load_settings` raises | installer refuses to write |

## 4. Parameter / Config Boundaries

| Parameter | Value | Notes |
|---|---|---|
| hook DB busy timeout | 700 ms | SessionEnd hooks share a 1.5 s budget; hook itself ~166 ms median |
| hook timeout in settings | 10 s | collector normally ~70–130 ms |
| heartbeat interval | 12 s | 20 sessions ≈ 1.7 row updates/s, batched in one tx |
| restore bind timeout | 120 s | launched execution not seen alive → recovery failed (explicit) |

## 5. Change Log

| Date | Change | Why | Commit |
|---|---|---|---|
| 2026-12-12 | Phase 0 docs + Phase 1 core | initial build | (uncommitted) |
