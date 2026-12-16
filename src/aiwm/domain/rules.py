"""Pure decision rules: hook event -> activity, termination classification, recovery state."""
from __future__ import annotations

from collections import namedtuple

from .states import Activity, OperationOutcome, RecoveryState, Termination

# OS System-log event ids (Windows)
EVT_PLANNED_SHUTDOWN = 1074          # User32: process initiated restart/shutdown
EVT_UNEXPECTED = frozenset({41, 6008})  # Kernel-Power 41 / EventLog 6008 "previous shutdown unexpected"

# Hook event -> activity the conversation enters. None = no activity change.
_EVENT_ACTIVITY: dict[str, Activity | None] = {
    "SessionStart": Activity.IDLE,
    "UserPromptSubmit": Activity.PROCESSING,
    "PreToolUse": Activity.EXECUTING_TOOL,
    "PostToolUse": Activity.PROCESSING,
    "PostToolUseFailure": Activity.PROCESSING,
    "PostToolBatch": Activity.PROCESSING,
    "PermissionRequest": Activity.WAITING_PERMISSION,
    "PreCompact": Activity.COMPACTING,
    "PostCompact": Activity.IDLE,
    "Stop": Activity.IDLE,          # a finished response — NOT a completed task
    "StopFailure": Activity.FAILED,
    "Interrupt": Activity.INTERRUPTED,
    "SessionEnd": Activity.IDLE,
}

_NOTIFICATION_ACTIVITY: dict[str, Activity] = {
    "permission_prompt": Activity.WAITING_PERMISSION,
    "idle_prompt": Activity.WAITING_INPUT,
    "agent_needs_input": Activity.WAITING_INPUT,
    "elicitation_dialog": Activity.WAITING_INPUT,
    "elicitation_url_dialog": Activity.WAITING_INPUT,
}


def activity_for_event(event: str, notification_type: str | None = None) -> Activity | None:
    """Map a Claude Code hook event to the activity the conversation enters (None = unchanged)."""
    if event == "Notification":
        return _NOTIFICATION_ACTIVITY.get(notification_type or "")
    return _EVENT_ACTIVITY.get(event)


def activity_from_agent_status(current: Activity, status: str | None) -> Activity | None:
    """Reconcile a coarse ``claude agents --json`` status with the finer hook-derived activity.

    The CLI only knows busy/idle; hooks know more. Only fill gaps — never overwrite a more
    specific hook-derived state (e.g. waiting_permission is reported as idle/busy by the CLI).
    """
    if status == "busy" and current in (Activity.IDLE, Activity.UNKNOWN, Activity.INTERRUPTED, Activity.FAILED):
        return Activity.PROCESSING
    if status == "idle" and current in (Activity.PROCESSING, Activity.UNKNOWN):
        return Activity.IDLE
    return None


def activity_on_loss(current: Activity) -> Activity:
    """Activity to record when the process disappears without a normal exit."""
    if current in (Activity.PROCESSING, Activity.EXECUTING_TOOL, Activity.COMPACTING):
        return Activity.INTERRUPTED
    return current


def operation_outcome_for(event: str, is_interrupt: bool = False) -> OperationOutcome | None:
    """Outcome an operation receives from a completion event."""
    if event == "PostToolUse":
        return OperationOutcome.SUCCEEDED
    if event == "PostToolUseFailure":
        return OperationOutcome.INTERRUPTED if is_interrupt else OperationOutcome.FAILED
    return None


# A Windows System-log event relevant to shutdown classification (at_ms: epoch ms UTC).
OsEvent = namedtuple("OsEvent", ["event_id", "at_ms"])


def classify_termination(session_end_seen: bool, os_events: list[OsEvent], window_start_ms: int, window_end_ms: int) -> tuple[Termination, str]:
    """Classify why an execution's process is gone. Conservative: no evidence -> suspected.

    Args:
        session_end_seen: a SessionEnd hook was recorded for this execution.
        os_events: candidate OS events (any time); filtered to the window here.
        window_start_ms: last time the process was observed alive (epoch ms).
        window_end_ms: time the absence was detected (epoch ms).
    Returns:
        (termination, human-readable evidence).
    """
    if session_end_seen:
        return Termination.NORMAL_EXIT_CONFIRMED, "SessionEnd hook recorded"
    in_window = [e for e in os_events if window_start_ms <= e.at_ms <= window_end_ms]
    if any(e.event_id == EVT_PLANNED_SHUTDOWN for e in in_window):
        return Termination.SYSTEM_SHUTDOWN_OBSERVED, "Windows planned shutdown/restart (event 1074) after last observation"
    if any(e.event_id in EVT_UNEXPECTED for e in in_window):
        return Termination.SYSTEM_SHUTDOWN_OBSERVED, "Windows recorded an unexpected shutdown (event 41/6008) after last observation"
    return Termination.UNEXPECTED_TERMINATION_SUSPECTED, "process gone without SessionEnd; no OS shutdown evidence"


def recovery_state_for(termination: Termination, unknown_operations: int, resources_missing: bool) -> RecoveryState:
    """Decide the recovery state of a conversation after its execution ended."""
    if resources_missing:
        return RecoveryState.MANUAL_INTERVENTION
    if termination != Termination.NORMAL_EXIT_CONFIRMED or unknown_operations > 0:
        return RecoveryState.RECOMMENDED
    return RecoveryState.NOT_REQUIRED
