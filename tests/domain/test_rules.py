from aiwm.domain.rules import (OsEvent, activity_for_event, activity_from_agent_status, activity_on_loss,
                               classify_termination, recovery_state_for)
from aiwm.domain.states import Activity, ProcessState, RecoveryState, Termination, can_transition


def test_stop_means_idle_not_completed():
    assert activity_for_event("Stop") == Activity.IDLE


def test_notification_types():
    assert activity_for_event("Notification", "permission_prompt") == Activity.WAITING_PERMISSION
    assert activity_for_event("Notification", "idle_prompt") == Activity.WAITING_INPUT
    assert activity_for_event("Notification", "auth_success") is None


def test_classify_normal_exit_wins():
    t, _ = classify_termination(True, [OsEvent(41, 50)], 0, 100)
    assert t == Termination.NORMAL_EXIT_CONFIRMED


def test_classify_planned_shutdown_in_window():
    t, ev = classify_termination(False, [OsEvent(1074, 50)], 0, 100)
    assert t == Termination.SYSTEM_SHUTDOWN_OBSERVED and "1074" in ev


def test_classify_unexpected_power_loss():
    t, ev = classify_termination(False, [OsEvent(41, 50)], 0, 100)
    assert t == Termination.SYSTEM_SHUTDOWN_OBSERVED and "unexpected" in ev


def test_classify_events_outside_window_ignored():
    t, _ = classify_termination(False, [OsEvent(1074, 500)], 0, 100)
    assert t == Termination.UNEXPECTED_TERMINATION_SUSPECTED


def test_classify_no_evidence_is_suspected_not_failed():
    t, _ = classify_termination(False, [], 0, 100)
    assert t == Termination.UNEXPECTED_TERMINATION_SUSPECTED


def test_activity_on_loss():
    assert activity_on_loss(Activity.EXECUTING_TOOL) == Activity.INTERRUPTED
    assert activity_on_loss(Activity.WAITING_PERMISSION) == Activity.WAITING_PERMISSION
    assert activity_on_loss(Activity.IDLE) == Activity.IDLE


def test_agent_status_never_overrides_specific_waiting_state():
    assert activity_from_agent_status(Activity.WAITING_PERMISSION, "idle") is None
    assert activity_from_agent_status(Activity.WAITING_PERMISSION, "busy") is None
    assert activity_from_agent_status(Activity.UNKNOWN, "busy") == Activity.PROCESSING
    assert activity_from_agent_status(Activity.PROCESSING, "idle") == Activity.IDLE


def test_recovery_state():
    assert recovery_state_for(Termination.NORMAL_EXIT_CONFIRMED, 0, False) == RecoveryState.NOT_REQUIRED
    assert recovery_state_for(Termination.NORMAL_EXIT_CONFIRMED, 2, False) == RecoveryState.RECOMMENDED
    assert recovery_state_for(Termination.UNEXPECTED_TERMINATION_SUSPECTED, 0, False) == RecoveryState.RECOMMENDED
    assert recovery_state_for(Termination.UNEXPECTED_TERMINATION_SUSPECTED, 0, True) == RecoveryState.MANUAL_INTERVENTION


def test_process_transitions():
    assert can_transition(ProcessState.RUNNING, ProcessState.MISSING)
    assert can_transition(ProcessState.MISSING, ProcessState.EXITED)
    assert can_transition(ProcessState.EXITED, ProcessState.RUNNING)  # same-process re-entry only
    assert not can_transition(ProcessState.CLOSING, ProcessState.RUNNING)
