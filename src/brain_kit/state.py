"""The persistent queue and counters (SQLite, survives restarts)."""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import date

SCHEMA = """
CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY, name TEXT, path TEXT, sha TEXT, status TEXT,
  attempts INTEGER DEFAULT 0, next_try REAL DEFAULT 0, reason TEXT DEFAULT '',
  plan TEXT, raw_path TEXT, op_id TEXT, added REAL, updated REAL);
CREATE INDEX IF NOT EXISTS items_sha ON items(sha);
CREATE TABLE IF NOT EXISTS calls(day TEXT PRIMARY KEY, n INTEGER);
CREATE TABLE IF NOT EXISTS cooldown(agent TEXT PRIMARY KEY, until REAL, fails INTEGER, reason TEXT);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""
# queued/waiting: still in inbox. done/review/held/duplicate: filed somewhere. skipped: left in inbox.


class State:
    def __init__(self, brain):
        brain.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        for d in ("held", "duplicates", "pending-saves", "failed-saves", "cache"):
            (brain.state / d).mkdir(exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(brain.state / "state.db", timeout=30, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    # items
    def add(self, name, path, sha, status="queued", **kw):
        now = time.time()
        cur = self.db.execute("INSERT INTO items(name,path,sha,status,added,updated) VALUES(?,?,?,?,?,?)",
                              (name, str(path), sha, status, now, now))
        if kw:
            self.set(cur.lastrowid, **kw)
        return self.get(cur.lastrowid)

    def set(self, item_id, **kw):
        if isinstance(kw.get("plan"), dict):
            kw["plan"] = json.dumps(kw["plan"])
        kw["updated"] = time.time()
        self.db.execute(f"UPDATE items SET {','.join(k + '=?' for k in kw)} WHERE id=?", (*kw.values(), item_id))

    def get(self, item_id):
        return self.db.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()

    def find(self, **kw):
        where = " AND ".join(f"{k}=?" for k in kw) or "1"
        return self.db.execute(f"SELECT * FROM items WHERE {where} ORDER BY id", tuple(kw.values())).fetchall()

    # daily call budget
    def calls_today(self):
        row = self.db.execute("SELECT n FROM calls WHERE day=?", (date.today().isoformat(),)).fetchone()
        return row["n"] if row else 0

    def count_call(self, by=1):
        self.db.execute("INSERT INTO calls VALUES(?,?) ON CONFLICT(day) DO UPDATE SET n=max(0, n+excluded.n)",
                        (date.today().isoformat(), by))

    # agents that recently failed rest for a while, longer each time
    def cooling(self, agent):
        row = self.db.execute("SELECT * FROM cooldown WHERE agent=?", (agent,)).fetchone()
        return row if row and row["until"] > time.time() else None

    def agent_failed(self, agent, reason):
        row = self.db.execute("SELECT fails FROM cooldown WHERE agent=?", (agent,)).fetchone()
        fails = (row["fails"] if row else 0) + 1
        until = time.time() + min(60 * 2 ** (fails - 1), 7200)
        self.db.execute("INSERT OR REPLACE INTO cooldown VALUES(?,?,?,?)", (agent, until, fails, reason[:300]))

    def agent_ok(self, agent):
        self.db.execute("DELETE FROM cooldown WHERE agent=?", (agent,))

    def retry_now(self):
        self.db.execute("DELETE FROM cooldown")
        self.db.execute("UPDATE items SET next_try=0 WHERE status='waiting'")

    # small values
    def meta(self, key, default=None):
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_meta(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, json.dumps(value)))

    def allowed(self) -> set[str]:
        return set(self.meta("allowed_secrets", []))
