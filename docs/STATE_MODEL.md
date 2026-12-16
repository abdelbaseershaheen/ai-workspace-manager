# State Model & Transition Specification

Authoritative implementation: `src/aiwm/domain/states.py` (enums + allowed transitions) and
`src/aiwm/domain/rules.py` (event → transition mapping). Tests: `tests/domain/`.
Every applied transition writes one `audit_events` row (entity, field, old, new, cause, evidence).
A transition not in the allowed set is **rejected and logged** (never silently applied).

## Event → transition mapping

| Input (provenance) | execution.process_state | conversation.activity | operation | termination |
|---|---|---|---|---|
| launcher spawned wt (launcher) | not_started → starting | — | — | — |
| SessionStart (hook) | starting/unknown/not_started → running | → idle | — | — |
| UserPromptSubmit (hook) | — | → processing; objective := prompt (redacted, truncated) | — | — |
| PreToolUse (hook) | — | → executing_tool | create, outcome=pending | — |
| PostToolUse (hook) | — | → processing | outcome=succeeded | — |
| PostToolUseFailure (hook) | — | → processing | outcome=failed (`is_interrupt` ⇒ interrupted) | — |
| PermissionRequest / Notification(permission_prompt) | — | → waiting_permission | — | — |
| Notification(idle_prompt / agent_needs_input) | — | → waiting_input | — | — |
| PreCompact / PostCompact | — | → compacting / → idle | — | — |
| Stop (hook) | — | → idle  (**task_state unchanged**) | — | — |
| StopFailure (hook) | — | → failed | — | — |
| Interrupt (hook) | — | → interrupted | pending ops stay pending | — |
| SessionEnd (hook) | → exited | → idle | — | normal_exit_confirmed (reason kept) |
| agents --json status=busy/idle (agent_cli) | → running | busy ⇒ processing if activity ∈ {idle, unknown}; idle ⇒ idle only if activity ∈ {processing, unknown} | — | — |
| probe: pid alive & create_time match (process_probe) | last_seen_at := now | — | — | — |
| probe: pid gone or create_time mismatch (process_probe) | running/closing/starting → missing | processing/executing_tool/compacting → interrupted | pending → unknown | see classifier |

## Termination classifier (on `→ missing`)

```
if SessionEnd recorded for execution            → normal_exit_confirmed
elif OS event 1074 in (last_seen, detected_at]  → system_shutdown_observed (planned)
elif OS event 41/6008 in window                 → system_shutdown_observed (unexpected)
else                                            → unexpected_termination_suspected
```
Exit codes are not observable for terminal-hosted Claude (wt owns the process);
`nonzero_exit_observed` is only used when the manager itself is the parent.

## Recovery state

| Condition after reconciliation | recovery_state |
|---|---|
| normal exit, no unknown operations | not_required |
| normal exit, member of last workspace snapshot | available |
| not normal exit, or any operation outcome=unknown | recommended |
| restore requested | restoring → restored (SessionStart source=resume seen) / failed (timeout) |
| dir missing or transcript missing | manual_intervention |

## Invariants
- A conversation has at most one execution in {starting, running, closing}.
- `Stop`, `SessionEnd`, or a successful tool never set task_state=completed.
- Missing evidence ⇒ `unknown`, never a guessed value.
- Out-of-order: an event older than the entity's `last_event_at` updates history/operations
  but does not regress `activity`/`process_state` (except terminal states, which are sticky).
