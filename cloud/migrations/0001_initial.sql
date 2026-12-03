CREATE TABLE packages (
    code TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    tracker_id TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL DEFAULT 'active',
    milestone TEXT NOT NULL DEFAULT 'pending',
    has_snapshot INTEGER NOT NULL DEFAULT 0,
    snapshot_at TEXT NOT NULL DEFAULT '',
    last_error TEXT
);

CREATE TABLE events (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL REFERENCES packages (code),
    event_key TEXT NOT NULL,
    description TEXT NOT NULL,
    location TEXT NOT NULL,
    occurred TEXT NOT NULL,
    pending INTEGER NOT NULL,
    UNIQUE (code, event_key)
);

CREATE INDEX events_pending ON events (pending, code, id);
CREATE INDEX events_history ON events (code, occurred DESC, id DESC);

CREATE TABLE processed_commands (update_id INTEGER PRIMARY KEY);
