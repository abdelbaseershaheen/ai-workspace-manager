-- 0001 core: identity, lifecycle, operations, snapshots, recovery, audit.
-- All *_at columns: UTC ISO-8601 'YYYY-MM-DDTHH:MM:SS.mmmZ'. All *_ft: Win32 FILETIME int.

CREATE TABLE app_instances (
    id              TEXT PRIMARY KEY,           -- uuid4
    pid             INTEGER NOT NULL,
    proc_create_ft  INTEGER,
    boot_ms         INTEGER,
    started_at      TEXT NOT NULL,
    last_seen_at    TEXT NOT NULL,
    stopped_at      TEXT,
    end_state       TEXT                         -- clean | crashed_detected
);

CREATE TABLE projects (
    id              INTEGER PRIMARY KEY,
    name            TEXT NOT NULL,
    path            TEXT NOT NULL,              -- as first observed
    norm_path       TEXT NOT NULL UNIQUE,       -- normcase(normpath(abspath))
    git_root        TEXT,
    category        TEXT,
    tags            TEXT NOT NULL DEFAULT '[]', -- JSON array
    favorite        INTEGER NOT NULL DEFAULT 0,
    archived        INTEGER NOT NULL DEFAULT 0,
    auto_restore    INTEGER NOT NULL DEFAULT 1,
    monitoring      INTEGER NOT NULL DEFAULT 1, -- 0 = confidential: metadata ignored
    privacy_mode    INTEGER NOT NULL DEFAULT 0, -- 1 = no prompt/command text stored
    available       INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    last_activity_at TEXT,
    provenance      TEXT NOT NULL
);

CREATE TABLE conversations (
    id              INTEGER PRIMARY KEY,
    session_id      TEXT NOT NULL UNIQUE,       -- Claude Code session uuid
    agent           TEXT NOT NULL DEFAULT 'claude_code',
    project_id      INTEGER NOT NULL REFERENCES projects(id),
    original_cwd    TEXT NOT NULL,
    current_cwd     TEXT,
    title           TEXT,
    transcript_path TEXT,
    created_at      TEXT NOT NULL,
    last_activity_at TEXT,
    activity        TEXT NOT NULL DEFAULT 'unknown',
    activity_at     TEXT,
    objective       TEXT,                       -- last user prompt (redacted, truncated)
    task_state      TEXT NOT NULL DEFAULT 'unknown',
    recovery_state  TEXT NOT NULL DEFAULT 'not_required',
    archived        INTEGER NOT NULL DEFAULT 0,
    restore_pref    TEXT NOT NULL DEFAULT 'default', -- default | always | never
    provenance      TEXT NOT NULL
);
CREATE INDEX ix_conv_project ON conversations(project_id);

CREATE TABLE executions (
    id              INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id),
    pid             INTEGER,
    proc_create_ft  INTEGER,
    boot_ms         INTEGER,
    app_instance_id TEXT REFERENCES app_instances(id),
    launch_method   TEXT NOT NULL,              -- manager | external | discovered
    process_state   TEXT NOT NULL,
    started_at      TEXT NOT NULL,
    last_seen_at    TEXT,
    ended_at        TEXT,
    exit_code       INTEGER,
    end_reason      TEXT,                       -- SessionEnd.reason when known
    termination     TEXT,
    termination_evidence TEXT,
    last_activity   TEXT,                       -- activity at time of end
    provenance      TEXT NOT NULL,
    UNIQUE (conversation_id, pid, proc_create_ft)
);
CREATE INDEX ix_exec_state ON executions(process_state);
CREATE INDEX ix_exec_conv ON executions(conversation_id);

CREATE TABLE lifecycle_events (
    id              INTEGER PRIMARY KEY,
    dedupe_key      TEXT NOT NULL UNIQUE,
    session_id      TEXT NOT NULL,
    execution_id    INTEGER REFERENCES executions(id),
    event           TEXT NOT NULL,
    subtype         TEXT,                       -- source / reason / notification_type / matcher
    tool_use_id     TEXT,
    received_at     TEXT NOT NULL,
    claude_pid      INTEGER,
    data            TEXT NOT NULL DEFAULT '{}'  -- sanitised normalised fields (JSON)
);
CREATE INDEX ix_ev_session ON lifecycle_events(session_id, received_at);

CREATE TABLE operations (
    id              INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id),
    execution_id    INTEGER REFERENCES executions(id),
    tool_use_id     TEXT NOT NULL,
    tool_name       TEXT,
    description     TEXT,                       -- sanitised
    cwd             TEXT,
    started_at      TEXT,
    completed_at    TEXT,
    outcome         TEXT NOT NULL DEFAULT 'pending',
    error           TEXT,
    duration_ms     INTEGER,
    side_effect_risk TEXT NOT NULL DEFAULT 'unknown', -- none | local | external | unknown
    verification    TEXT NOT NULL DEFAULT 'not_required', -- not_required | required | verified
    UNIQUE (conversation_id, tool_use_id)
);
CREATE INDEX ix_ops_outcome ON operations(outcome);

CREATE TABLE workspace_snapshots (
    id              INTEGER PRIMARY KEY,
    created_at      TEXT NOT NULL,
    reason          TEXT NOT NULL,
    app_instance_id TEXT
);
CREATE TABLE workspace_snapshot_members (
    snapshot_id     INTEGER NOT NULL REFERENCES workspace_snapshots(id) ON DELETE CASCADE,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id),
    execution_id    INTEGER REFERENCES executions(id),
    ordinal         INTEGER NOT NULL,
    cwd             TEXT NOT NULL,
    activity        TEXT,
    PRIMARY KEY (snapshot_id, conversation_id)
);

CREATE TABLE recovery_records (
    id              INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id),
    execution_id    INTEGER REFERENCES executions(id),
    detected_at     TEXT NOT NULL,
    termination     TEXT NOT NULL,
    evidence        TEXT,
    unknown_ops     INTEGER NOT NULL DEFAULT 0,
    state           TEXT NOT NULL,
    resolved_at     TEXT,
    note            TEXT
);

CREATE TABLE audit_events (
    id              INTEGER PRIMARY KEY,
    at              TEXT NOT NULL,
    entity          TEXT NOT NULL,              -- execution | conversation | operation | project | config
    entity_id       TEXT NOT NULL,
    field           TEXT NOT NULL,
    old             TEXT,
    new             TEXT,
    cause           TEXT NOT NULL,
    provenance      TEXT NOT NULL
);
CREATE INDEX ix_audit_entity ON audit_events(entity, entity_id);

CREATE TABLE settings (
    key             TEXT PRIMARY KEY,
    value           TEXT NOT NULL
);
