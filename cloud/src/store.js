import { eventKey } from "./services.js";

export class Store {
  constructor(db) {
    this.db = db;
  }

  async query(sql, ...params) {
    return (await this.db.prepare(sql).bind(...params).all()).results;
  }

  package(code) {
    return this.db.prepare("SELECT * FROM packages WHERE code = ?").bind(code).first();
  }

  byTracker(id) {
    return this.db.prepare("SELECT * FROM packages WHERE tracker_id = ?").bind(id).first();
  }

  packages() {
    return this.query(`
      SELECT packages.*, (
        SELECT location FROM events WHERE code = packages.code AND location != ''
        ORDER BY occurred DESC, id DESC LIMIT 1
      ) AS location, (
        SELECT occurred FROM events WHERE code = packages.code AND location != ''
        ORDER BY occurred DESC, id DESC LIMIT 1
      ) AS location_date
      FROM packages ORDER BY rowid DESC
    `);
  }

  add(code, label, trackerId) {
    return this.db.prepare("INSERT INTO packages (code, label, tracker_id) VALUES (?, ?, ?)")
      .bind(code, label, trackerId).run();
  }

  setState(code, state) {
    return this.db.prepare("UPDATE packages SET state = ? WHERE code = ?").bind(state, code).run();
  }

  setError(code, error) {
    return this.db.prepare("UPDATE packages SET last_error = ? WHERE code = ?").bind(error, code).run();
  }

  async record(pkg, snapshot, initialHistory = false) {
    const events = [...snapshot.events].sort((a, b) =>
      a.occurred.localeCompare(b.occurred) || a.order - b.order);
    const inserts = await Promise.all(events.map(async (event, i) => this.db.prepare(`
      INSERT INTO events (code, event_key, description, location, occurred, pending)
      VALUES (?, ?, ?, ?, ?, ?)
      ON CONFLICT (code, event_key) DO UPDATE SET
        location = COALESCE(NULLIF(excluded.location, ''), events.location)
    `).bind(pkg.code, await eventKey(event), event.description, event.location, event.occurred,
      Number(!initialHistory || pkg.has_snapshot || i === events.length - 1))));
    // The provider timestamp orders webhooks. A live GET is the newest snapshot
    // known at the time of the request. Old events can still be added to history.
    const snapshotAt = snapshot.generatedAt || new Date().toISOString();
    const milestone = snapshot.milestone === "pending" ? pkg.milestone : snapshot.milestone;
    inserts.push(this.db.prepare(`
      UPDATE packages
      SET milestone = ?,
          state = CASE WHEN state = 'paused' THEN state
                       WHEN ? = 'delivered' AND EXISTS (SELECT 1 FROM events WHERE code = ?) THEN 'delivered'
                       ELSE state END,
          has_snapshot = 1, snapshot_at = ?, last_error = NULL
      WHERE code = ? AND snapshot_at <= ?
    `).bind(milestone, milestone, pkg.code, snapshotAt, pkg.code, snapshotAt));
    await this.db.batch(inserts);
  }

  history(code) {
    return this.query("SELECT * FROM events WHERE code = ? ORDER BY occurred DESC, id DESC LIMIT 5", code);
  }

  pending(code) {
    return this.query(`
      SELECT events.* FROM events JOIN packages USING (code)
      WHERE code = ? AND pending = 1 AND state != 'paused'
      ORDER BY occurred, id
    `, code);
  }

  markSent(ids) {
    return this.db.batch(ids.map((id) =>
      this.db.prepare("UPDATE events SET pending = 0 WHERE id = ?").bind(id)));
  }

  processed(updateId) {
    return this.db.prepare("SELECT 1 FROM processed_commands WHERE update_id = ?").bind(updateId).first();
  }

  markProcessed(updateId) {
    return this.db.prepare("INSERT OR IGNORE INTO processed_commands VALUES (?)").bind(updateId).run();
  }
}
