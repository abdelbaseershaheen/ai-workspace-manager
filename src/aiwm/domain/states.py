"""State dimensions for AI Workspace Manager (pure; no I/O). See docs/STATE_MODEL.md."""
from __future__ import annotations

from enum import StrEnum


class ProcessState(StrEnum):
    NOT_STARTED = "not_started"
    STARTING = "starting"
    RUNNING = "running"
    CLOSING = "closing"
    EXITED = "exited"
    MISSING = "missing"
    UNKNOWN = "unknown"


OPEN_PROCESS_STATES = frozenset({ProcessState.STARTING, ProcessState.RUNNING, ProcessState.CLOSING, ProcessState.UNKNOWN})
TERMINAL_PROCESS_STATES = frozenset({ProcessState.EXITED, ProcessState.MISSING})


class Activity(StrEnum):
    IDLE = "idle"
    PROCESSING = "processing"
    EXECUTING_TOOL = "executing_tool"
    WAITING_INPUT = "waiting_input"
    WAITING_PERMISSION = "waiting_permission"
    COMPACTING = "compacting"
    FAILED = "failed"
    INTERRUPTED = "interrupted"
    UNKNOWN = "unknown"


WORKING_ACTIVITIES = frozenset({Activity.PROCESSING, Activity.EXECUTING_TOOL, Activity.COMPACTING})
WAITING_ACTIVITIES = frozenset({Activity.WAITING_INPUT, Activity.WAITING_PERMISSION})


class TaskState(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    AWAITING_VERIFICATION = "awaiting_verification"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"
    UNKNOWN = "unknown"


class Termination(StrEnum):
    NORMAL_EXIT_CONFIRMED = "normal_exit_confirmed"
    NONZERO_EXIT_OBSERVED = "nonzero_exit_observed"
    UNEXPECTED_TERMINATION_SUSPECTED = "unexpected_termination_suspected"
    SYSTEM_SHUTDOWN_OBSERVED = "system_shutdown_observed"
    EXIT_REASON_UNKNOWN = "exit_reason_unknown"


class RecoveryState(StrEnum):
    NOT_REQUIRED = "not_required"
    AVAILABLE = "available"
    RECOMMENDED = "recommended"
    RESTORING = "restoring"
    RESTORED = "restored"
    FAILED = "failed"
    MANUAL_INTERVENTION = "manual_intervention"


class OperationOutcome(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    INTERRUPTED = "interrupted"
    UNKNOWN = "unknown"


class Provenance(StrEnum):
    HOOK = "hook"
    PROCESS_PROBE = "process_probe"
    AGENT_CLI = "agent_cli"
    REGISTRY = "registry"
    TRANSCRIPT = "transcript"
    OS_EVENTLOG = "os_eventlog"
    LAUNCHER = "launcher"
    USER = "user"
    AI = "ai"


_PS = ProcessState
ALLOWED_PROCESS_TRANSITIONS: dict[ProcessState, frozenset[ProcessState]] = {
    _PS.NOT_STARTED: frozenset({_PS.STARTING, _PS.RUNNING, _PS.MISSING, _PS.UNKNOWN}),
    _PS.STARTING: frozenset({_PS.RUNNING, _PS.EXITED, _PS.MISSING, _PS.UNKNOWN}),
    _PS.RUNNING: frozenset({_PS.CLOSING, _PS.EXITED, _PS.MISSING, _PS.UNKNOWN}),
    _PS.CLOSING: frozenset({_PS.EXITED, _PS.MISSING}),
    _PS.UNKNOWN: frozenset({_PS.RUNNING, _PS.EXITED, _PS.MISSING}),
    _PS.EXITED: frozenset({_PS.RUNNING}),  # only: SessionStart in the SAME process (/clear then /resume)
    _PS.MISSING: frozenset({_PS.EXITED}),  # late SessionEnd may upgrade missing -> exited (normal)
}


def can_transition(old: ProcessState, new: ProcessState) -> bool:
    """Return True if ``old -> new`` is an allowed execution process-state transition."""
    return old == new or new in ALLOWED_PROCESS_TRANSITIONS[old]
