# AI Workspace Manager — Phase 0: Discovery & Architecture

**Date:** 2026-12-12 · **Environment probed:** Windows 11 Pro 10.0.26300, Claude Code 2.1.346,
Python 3.14.5 (venv) / 3.12.10 (system), Git 2.45.1, Windows Terminal (`wt.exe` app alias).

> Every claim below marked **[verified]** was observed on this machine during Phase 0.
> **[docs]** = from official Claude Code docs. **[assumed]** = not yet verified — tracked in §5.
> Session ids / project names in examples are synthetic.

---

## 1. Problem analysis

The user runs 5–20 concurrent interactive Claude Code sessions across many projects. The
*terminal process* is the only thing that knows "which conversations were open, where, and
doing what". When Windows restarts (updates, power loss, crash) that knowledge is destroyed;
Claude Code persists the *transcripts* but nothing records the *workspace* (the set of open
conversations), their *last operational state*, or the *outcome* of in-flight operations.

So the problem decomposes into three distinct needs, in priority order:

1. **Workspace persistence** — durably know, at every moment, which conversation ids were open
   in which directories. (Deterministic. Phase 1.)
2. **Operational truth** — for each conversation: was it working / waiting / idle; did it exit
   normally; which tool operations started without a recorded outcome. (Deterministic,
   from hooks + process observation. Phase 1.)
3. **Context continuity** — what the project/session was *about*, what's done, what's next.
   (Partly deterministic extraction, optionally AI summarisation. Phases 3–4.)

Needs 1–2 are the "restart problem" and must be solved without any AI service.

## 2. Technical feasibility — verdict: **feasible, using documented interfaces only**

| Need | Mechanism | Status |
|---|---|---|
| Know a session started, its id, cwd, transcript | `SessionStart` hook stdin: `session_id`, `transcript_path`, `cwd`, `source` | **[verified]** payload captured |
| Know Claude's PID for a session | hook process's parent **is `claude.exe`** (exec-form hook) → `os.getppid()` | **[verified]** |
| Defeat PID reuse | process creation time via Win32 `GetProcessTimes` (ctypes, stdlib) / psutil `create_time()` | **[verified]** registry also stores `procStart` as FILETIME |
| Live discovery incl. sessions started before/without hooks | `claude agents --json` → `pid, cwd, kind, startedAt, sessionId, name, status` | **[verified]** lists interactive sessions, 0.2 s |
| Busy / idle signal | `status` field from `agents --json` (`busy`/`idle`); hooks `UserPromptSubmit`→processing, `Stop`→idle | **[verified]** |
| Waiting-for-permission | `PermissionRequest` hook; `Notification` matcher `permission_prompt` / `idle_prompt` | **[docs]** — interactive-only, not yet captured |
| Tool operation start/outcome | `PreToolUse` / `PostToolUse` / `PostToolUseFailure`, joined on `tool_use_id`; failure carries `error`, `is_interrupt`, `duration_ms` | **[verified]** |
| Normal exit evidence | `SessionEnd` with `reason` (`clear`,`resume`,`logout`,`prompt_input_exit`,`other`) | **[verified]** (`other` in `-p` mode) |
| Resume exact conversation | `claude --resume <uuid>` — works even from a different cwd | **[verified]** |
| Create conversation with a pre-known id | `claude --session-id <uuid>`; reusing an existing id → `Error: Session ID … is already in use.` exit 1 | **[verified]** |
| Resume of missing id | prints `No conversation found with session ID: …` | **[verified]** → launcher must pre-validate transcript exists |
| Shutdown cause evidence | System log: 1074 (planned shutdown/restart), 41 / 6008 (unexpected), 42/107 (sleep/resume) readable without admin | **[verified]** |
| Launch terminal in a directory | `wt.exe -w <win> new-tab -d <dir> --title <t> claude.exe --resume <id>` | **[assumed]** standard wt syntax; verify in Phase 1 |
| Durable hook write fast enough | toy probe (py3.12 `-S`, one insert): median 70 ms; append+fsync spool: 101 ms. **Real collector** (py3.14 `-I`, full package, WAL FULL): **median 166 ms, p90 199, max 214** — above the 100 ms target; Python startup alone is ~65 ms | **[verified]** — target NOT met, see R3 |

### Two findings that shape the design
- **`wt.exe` returns immediately**; the launcher never owns Claude's PID. The execution record
  is therefore *bound by session_id* when the `SessionStart` hook (or the next
  `agents --json` poll) reports the real PID — not by the launcher.
- **Fast Startup is enabled** (`HiberbootEnabled=1`): a "shutdown" hibernates the kernel, so
  `LastBootUpTime` may not change across a user shutdown. **Boot identity is corroborating
  evidence only**; the primary liveness test is *PID exists AND creation time matches*.

## 3. Claude Code native capabilities (what we reuse vs. build)

**Reuse (documented):** hooks (35 events; we use ~14), `--resume <id>`, `--session-id`,
`--name`/`-n`, `claude agents --json`, `CLAUDE_CONFIG_DIR`, `cleanupPeriodDays`
(transcript retention), settings precedence (managed > CLI > local > project > user; hook
arrays **merge** across levels; identical handlers dedupe).

**Use but isolate behind the adapter (undocumented, may change):**
- `~/.claude/sessions/<pid>.json` — live registry (`pid, sessionId, cwd, procStart, status,
  name, updatedAt…`). Corroborating evidence for PID-reuse checks; never the sole source.
- `~/.claude/projects/<encoded-cwd>/<session-id>.jsonl` transcripts. Record types observed:
  `user, assistant, system, attachment, ai-title, last-prompt, file-history-*, api-request*,
  session-owner, mode, permission-mode, queue-operation, tools-used, data-flow-records…`.
  **Whitelist only** `user, assistant, system, ai-title, last-prompt` for indexing —
  `api-request-route` / `session-owner` carry credential/account fields.
- **Never read/copy/index:** `~/.claude/.credentials.json`, `~/.claude/sessions/*.key`.

**Hook contract constraints (critical):**
- Plain stdout on `SessionStart` / `UserPromptSubmit` is **injected into Claude's context**;
  exit code 2 **blocks** on many events. ⇒ collector prints **nothing** and **always exits 0**,
  even on internal error (errors go to the manager's own log file).
- `SessionEnd` hooks share a **1.5 s budget** ⇒ collector must be fast; SessionEnd is evidence,
  not the only shutdown mechanism.
- Hooks reload live: a broken global hook affects every running session immediately ⇒
  install is opt-in, previewed, backed up, validated, reversible.
- Hooks fire inside the user's other sessions too ⇒ the collector must never spawn Claude
  (no recursion) and never call the network.

## 4. Existing solutions

| Tool | Platform / stack | Exact-id restore | Crash detection | Live status | Memory | Verdict |
|---|---|---|---|---|---|---|
| terminal-workspace-snapshot (REMvisual) | Windows, PowerShell | yes (`--resume <id>`, wt tabs) | yes (event-log crash time vs. last snapshot) | no | no | borrow ideas |
| ccmanager | Node TUI | no (re-runs presets) | implicit (record survives crash) | busy/waiting/idle | no | borrow ideas |
| claude-squad | Go + tmux, no Windows | no | no | no | no | not applicable |
| ccbrb | Node, macOS/Linux | manual save only | no | no | no | not applicable |
| archeus (ex-claudectl) | Python stdlib | resume/fork | not documented | not documented | strong | borrow memory ideas later |

**Decision:** build; no component is a safe base (none tracks operation outcomes, none
classifies terminations with evidence levels, none is a desktop app with a durable DB).
**Borrowed ideas:** exact-id resume into wt tabs; event-log cross-reference for crash time;
labelled *inferred* vs *observed* rows; incremental (not save-on-exit) persistence; remembered
"don't restore"; skip sessions owned by another live manager instance.

Sources: [claude-workspace-snapshot](https://github.com/REMvisual/claude-workspace-snapshot),
[ccmanager](https://github.com/kbwo/ccmanager), [claude-squad](https://github.com/smtg-ai/claude-squad),
[ccbrb](https://github.com/nomanr/ccbrb), [archeus](https://github.com/babarmuhammad/claudectl),
[Claude Code hooks](https://code.claude.com/docs/en/hooks), [CLI reference](https://code.claude.com/docs/en/cli-reference),
[settings](https://code.claude.com/docs/en/settings).

## 5. Technical risks

| # | Risk | Impact | Mitigation |
|---|---|---|---|
| R1 | Undocumented registry / transcript formats change on upgrade | discovery degrades | adapter isolation; schema-tolerant parsing; documented `agents --json` primary; version recorded per event |
| R2 | Global hook misconfiguration breaks all sessions | high | opt-in install, preview diff, timestamped backup, JSON validation, `--uninstall`, collector always exit 0 + silent |
| R3 | Hook latency (measured 166 ms median per event; a tool call = Pre+Post ≈ 330 ms) | Claude feels slower | stdlib-only, no `dataclasses` on hot path (−22 ms); options if it matters: `async: true` for non-ordering-critical events, or a persistent local collector service with a minimal client — decision pending user feedback |
| R4 | DB locked/corrupt/disk full ⇒ lost events | silent data loss | on write failure, append raw event to a fallback spool file; manager ingests spool on start; failures surfaced in UI |
| R5 | PID reuse / Fast Startup confuse liveness | false "alive" | PID + creation-time match is mandatory; boot id corroborating only |
| R6 | Hook interpreter path breaks (venv moved, packaging) | silent no-events | installer points at a stable runtime; manager self-test detects "no events while sessions live" via `agents --json` divergence |
| R7 | Interactive-only events (PermissionRequest, Notification) not yet captured | waiting-state wrong | capture payloads in Phase 1 interactive test; until then treat as [docs] |
| R8 | `--resume` of an already-live session | duplicate process on one transcript | manager refuses if `agents --json`/registry shows the id live |
| R9 | Confidential transcript content | privacy | privacy mode = metadata only; whitelist record types; redaction before indexing; local-only |
| R10 | `cleanupPeriodDays` deletes transcripts | restore impossible | detect missing transcript → explicit fallback (handover-based new session), never silent |

## 6. Proposed architecture

```
                 ┌──────────────────────── Desktop app (PySide6, Phase 2) ─────────────────────┐
                 │ dashboard · recovery center · tray · settings      (reads via services only) │
                 └──────────────────────────────────▲──────────────────────────────────────────┘
                                                    │
 ┌──────────────── Application services (src/aiwm/services) ───────────────────────────────────┐
 │ ProjectRegistry · SessionOrchestrator · RecoveryEngine · Monitor(heartbeat) · Workspace snap │
 └───────▲───────────────────▲───────────────────────────▲───────────────────────▲─────────────┘
         │ domain (pure)     │ AgentAdapter (port)       │ ProcessProbe (port)   │ GitInspector
 ┌───────┴───────┐  ┌────────┴──────────────────┐ ┌──────┴───────────┐  ┌────────┴────────┐
 │ states, rules,│  │ ClaudeCodeAdapter:        │ │ psutil + Win32   │  │ git CLI, r/o    │
 │ classification│  │ agents --json, registry,  │ │ GetProcessTimes, │  └─────────────────┘
 │ (no I/O)      │  │ transcripts, launch argv, │ │ event log        │
 └───────────────┘  │ hook payload normaliser   │ └──────────────────┘
                    └───────────────────────────┘
 ┌──────────── Persistence (SQLite WAL, versioned migrations, repositories) ───────────────────┐
 └───────▲─────────────────────────────────────────────────────────────────────────────────────┘
         │ direct short transaction (stdlib only)
 ┌───────┴────────────── Hook collector (separate tiny process per event) ─────────────────────┐
 │ claude.exe → python -I hook_entry.py  · validate · normalise · dedupe · insert · exit 0     │
 │ on DB failure → append to spool file (ingested by manager)                                  │
 └─────────────────────────────────────────────────────────────────────────────────────────────┘
```

**Processes:** (1) the *collector* — spawned by Claude per hook event, lives ~70 ms, works
even when the manager is closed; (2) the *manager* — one long-lived process (tray app; also a
headless `aiwm monitor` mode) running the heartbeat monitor and reconciliation; single-instance
via a named lock. Data dir: `%LOCALAPPDATA%\AIWorkspaceManager\` (override `AIWM_HOME`).

**Key technology decisions** (detail + trade-offs in `KNOWLEDGE_BASE.md §1`):
- Direct SQLite from the hook, not a spool-first design — measured faster and simpler; spool is
  the failure fallback only. Handler is an inline `-c` bootstrap that always exits 0: `python -I
  <missing script>` exits **2**, which Claude treats as a blocking hook error [verified].
- Collector is stdlib-only (sqlite3, json, ctypes) so it runs in any interpreter with `-I`.
- `claude agents --json` is the primary live-discovery source; registry file is corroboration.
- Heartbeat = *update* `last_seen_at` on the execution row (not an insert per beat) → bounded
  write amplification (20 sessions / 12 s ≈ 1.7 small updates/s, batched in one transaction).
- PySide6-Essentials only (no WebEngine) to keep footprint small.

## 7. Data model (summary — authoritative DDL: `src/aiwm/persistence/schema.sql`)

Identities kept separate: **project** (normalised path) ⟶ **conversation** (Claude session id,
survives restarts) ⟶ **execution** (one process lifetime: pid + proc_create_time + boot_id)
⟶ **operation** (one tool_use_id). Tasks hang off conversations.

Core tables (Phase 1): `schema_version, app_instances, projects, conversations, executions,
lifecycle_events (dedupe_key UNIQUE), operations (tool_use_id UNIQUE per conversation),
workspace_snapshots, workspace_snapshot_members, recovery_records, audit_events, settings`.
Phase 3–4 add: `tasks, checkpoints, session_summaries, project_memories, decisions,
git_snapshots, transcript_index (+ FTS5)`.

All timestamps UTC ISO-8601 with ms. Every row derived from inference carries
`provenance ∈ {hook, process_probe, agent_cli, registry, transcript, os_eventlog, user, ai}`.

## 8. Session lifecycle specification

Five independent dimensions (full transition table: `docs/STATE_MODEL.md`):

| Dimension | Values | Driven by |
|---|---|---|
| process_state (execution) | not_started, starting, running, closing, exited, missing, unknown | launcher, SessionStart, probe, SessionEnd |
| activity (conversation) | idle, processing, executing_tool, waiting_input, waiting_permission, compacting, failed, interrupted, unknown | hooks, `agents --json status` |
| task_state | pending, in_progress, blocked, awaiting_verification, completed, cancelled, interrupted, unknown | user / TaskCreated/Completed — **never inferred from Stop** |
| termination_outcome | normal_exit_confirmed, nonzero_exit_observed, unexpected_termination_suspected, system_shutdown_observed, exit_reason_unknown | SessionEnd, probe, OS event log |
| recovery_state | not_required, available, recommended, restoring, restored, failed, manual_intervention | recovery engine, user |

Rules: `Stop` ⇒ activity=idle only. `SessionEnd` ⇒ termination=normal_exit_confirmed.
Process gone without SessionEnd ⇒ never "failed" — `unexpected_termination_suspected`, or
`system_shutdown_observed` if a 1074/41/6008 event lies between last_seen and now.
Every transition writes an `audit_events` row in the same transaction.

## 9. Recovery algorithm (startup reconciliation)

```
1  open DB; PRAGMA quick_check (full integrity_check on demand); apply migrations
2  register app_instance(id, pid, create_time, boot_id, started_at); mark previous
   instance rows whose process is dead as 'crashed' (manager-crash detection)
3  ingest spool file (events written while DB unavailable) — idempotent via dedupe_key
4  live = adapter.list_live_sessions()           # agents --json ∪ registry, with procStart
5  for each execution with process_state ∈ {starting, running, closing, unknown}:
     if probe.alive(pid) and probe.create_time(pid) == exec.proc_create_time:
         keep running; refresh last_seen          # manager crashed, Claude survived → reattach
     else:
         process_state = missing
         if SessionEnd recorded for this execution   → normal_exit_confirmed
         elif os_events(last_seen, now) has 1074     → system_shutdown_observed
         elif os_events has 41/6008                  → system_shutdown_observed (unexpected)
         else                                        → unexpected_termination_suspected
         activity at loss: processing/executing_tool → interrupted; waiting_* kept as "was waiting"
         open operations (Pre without Post/Failure)  → outcome = unknown, verification_required
         recovery_state = recommended if (not normal exit) or open ops; else available
6  for each live session with no open execution → create execution (provenance agent_cli)
   (sessions launched outside the manager, or before hooks were installed)
7  sleep handling: a heartbeat gap alone never marks missing; only a failed liveness probe does
8  build recovery report = conversations whose last execution ended non-normally or that were
   members of the last workspace snapshot and are not live now
9  restore(selection): for each → verify dir exists, transcript exists, not live (dup check),
   claude available → wt new-tab -d <cwd> claude --resume <id>; mark restoring; the
   SessionStart(source=resume) event confirms → restored; timeout → recovery_failed (explicit
   fallback offered, never a silent new conversation). Operations are NEVER replayed.
```

Workspace snapshot: maintained continuously (debounced, on every execution start/stop), not
at shutdown — the "last snapshot" is always the pre-crash workspace.

## 10. Implementation roadmap

| Phase | Scope | Exit criterion |
|---|---|---|
| 1 Core | persistence + migrations, collector, adapter (agents/registry/launch), probe, monitor, reconciliation, snapshots, restore, `aiwm` CLI, hook installer w/ backup+rollback | acceptance test A1–A8 pass with simulated agent; one real interactive restore verified by the user |
| 2 Desktop | PySide6 dashboard, recovery center, tray, notifications, startup (Task Scheduler) | UI over the Phase 1 services, no logic in widgets |
| 3 Memory | operational checkpoints, handovers, tasks, decisions, opt-in Markdown export, SessionStart context injection (opt-in) | handover generated for crashed session with zero AI |
| 4 Search/AI | incremental transcript indexer (whitelisted types), FTS5, optional summariser provider w/ per-project policy | search + evidence-linked summaries |
| 5 Hardening | fault injection suite, benchmarks, backup/restore, PyInstaller onedir + stable hook runtime, uninstaller, security review | all §29 scenarios have tests or documented manual procedures |

## 11. Acceptance test plan (Phase 1 core)

Uses a **simulated agent** (a Python process that emits real-shaped hook payloads to the
collector and appears in a fake registry) + temp `AIWM_HOME` and temp Claude config dir.
Real Windows reboot tests are manual and only with user approval.

| ID | Scenario | Expected |
|---|---|---|
| A1 | 3 sessions, 2 projects; SessionStart via collector | 2 projects, 3 conversations, 3 executions running, pid+create_time bound |
| A2 | one session SessionEnd + exits | normal_exit_confirmed, recovery not_required |
| A3 | one session killed mid-tool (Pre without Post) | missing, unexpected_termination_suspected, activity=interrupted, operation outcome=unknown, recovery_recommended |
| A4 | manager killed, sessions keep running, manager restarts | no executions marked missing; no duplicates |
| A5 | PID reused by unrelated process | create_time mismatch ⇒ missing, not alive |
| A6 | duplicate + out-of-order events (Post before Pre, same event twice) | one row per dedupe key; operation resolves correctly |
| A7 | restore plan for snapshot | exact `--resume <id>` argv, original cwd, live sessions excluded, missing dir/transcript reported |
| A8 | DB locked beyond timeout during hook | event lands in spool, collector exits 0 silently, ingested on next start |
| A9 (manual) | real interactive session: launch from `aiwm`, kill terminal, reconcile, restore | correct conversation resumes in correct dir |
