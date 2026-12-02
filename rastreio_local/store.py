import sqlite3
import time


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA foreign_keys = ON;

            CREATE TABLE IF NOT EXISTS packages (
                code TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                tracker_id TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'active',
                milestone TEXT NOT NULL DEFAULT 'pending',
                has_snapshot INTEGER NOT NULL DEFAULT 0,
                last_error TEXT
            );

            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL REFERENCES packages (code),
                event_key TEXT NOT NULL,
                description TEXT NOT NULL,
                location TEXT NOT NULL,
                occurred TEXT NOT NULL,
                pending INTEGER NOT NULL,
                UNIQUE (code, event_key)
            );

            CREATE INDEX IF NOT EXISTS events_pending ON events (pending, code, id);
            CREATE INDEX IF NOT EXISTS events_history ON events (code, id);
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
        """)

    def close(self):
        self.db.close()

    def offset(self, bot_id):
        row = self.db.execute(
            "SELECT value FROM settings WHERE key = ?", (f"telegram_offset:{bot_id}",)
        ).fetchone()
        last_update = self.db.execute(
            "SELECT value FROM settings WHERE key = ?", (f"telegram_offset_at:{bot_id}",)
        ).fetchone()
        if row and last_update and time.time() - last_update["value"] < 6 * 86400:
            return row["value"]
        return 0

    def save_offset(self, bot_id, value):
        with self.db:
            self.db.executemany("INSERT OR REPLACE INTO settings VALUES (?, ?)", (
                (f"telegram_offset:{bot_id}", value),
                (f"telegram_offset_at:{bot_id}", int(time.time())),
            ))

    def package(self, code):
        return self.db.execute("SELECT * FROM packages WHERE code = ?", (code,)).fetchone()

    def add(self, code, label, tracker_id):
        with self.db:
            self.db.execute(
                "INSERT INTO packages (code, label, tracker_id) VALUES (?, ?, ?)",
                (code, label, tracker_id),
            )

    def packages(self, active_only=False):
        sql = "SELECT * FROM packages"
        if active_only:
            sql += " WHERE state = 'active'"
        return self.db.execute(sql + " ORDER BY rowid DESC").fetchall()

    def set_state(self, code, state):
        with self.db:
            self.db.execute("UPDATE packages SET state = ? WHERE code = ?", (state, code))

    def set_error(self, code, error):
        with self.db:
            self.db.execute("UPDATE packages SET last_error = ? WHERE code = ?", (error, code))

    def record(self, package, snapshot):
        code = package["code"]
        events = snapshot.events
        milestone = snapshot.milestone
        if not events and milestone == "pending":
            milestone = package["milestone"]
        state = "delivered" if milestone == "delivered" and events else "active"
        with self.db:
            self.db.executemany("""
                INSERT OR IGNORE INTO events
                    (code, event_key, description, location, occurred, pending)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                (code, event.key, event.description, event.location, event.occurred,
                 int(package["has_snapshot"] or index == len(events) - 1))
                for index, event in enumerate(events)
            ))
            self.db.execute("""
                UPDATE packages
                SET milestone = ?, state = ?, has_snapshot = 1, last_error = NULL
                WHERE code = ?
            """, (milestone, state, code))

    def history(self, code, limit=5):
        return self.db.execute(
            "SELECT * FROM events WHERE code = ? ORDER BY occurred DESC, id DESC LIMIT ?", (code, limit)
        ).fetchall()

    def latest_location(self, code):
        return self.db.execute("""
            SELECT location, occurred FROM events
            WHERE code = ? AND location != ''
            ORDER BY occurred DESC, id DESC LIMIT 1
        """, (code,)).fetchone()

    def pending(self):
        return self.db.execute("""
            SELECT events.*, packages.label
            FROM events JOIN packages USING (code)
            WHERE events.pending = 1 AND packages.state != 'paused'
            ORDER BY code, id
        """).fetchall()

    def mark_sent(self, ids):
        with self.db:
            self.db.executemany(
                "UPDATE events SET pending = 0 WHERE id = ?", ((event_id,) for event_id in ids)
            )
