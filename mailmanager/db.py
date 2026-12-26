"""SQLite-Speicher. E-Mail-Texte werden NICHT gespeichert, nur Metadaten und
gesalzene Wort-Prüfsummen (für das Lernen aus Korrekturen)."""
import json
import os
import secrets
import sqlite3
import threading
import time

from .config import DEFAULTS

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, folder TEXT NOT NULL, uidvalidity INTEGER NOT NULL, uid INTEGER NOT NULL,
  key TEXT NOT NULL, message_id TEXT, from_name TEXT, from_addr TEXT, domain TEXT, subject TEXT,
  date INTEGER, size INTEGER, seen INTEGER, flagged INTEGER, text_hash TEXT, list_id TEXT,
  features BLOB, base TEXT NOT NULL, llm TEXT,
  category TEXT, confidence REAL, reason TEXT, also TEXT, important INTEGER DEFAULT 0,
  protected INTEGER DEFAULT 0, review INTEGER DEFAULT 0, pending INTEGER DEFAULT 0, decided_by TEXT, is_new INTEGER DEFAULT 0, seen_at INTEGER,
  UNIQUE(folder, uidvalidity, uid));
CREATE INDEX IF NOT EXISTS m_key ON messages(key);
CREATE INDEX IF NOT EXISTS m_cat ON messages(category);
CREATE INDEX IF NOT EXISTS m_from ON messages(from_addr);
CREATE TABLE IF NOT EXISTS contacts(addr TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS feedback(key TEXT PRIMARY KEY, category TEXT, important INTEGER,
  from_addr TEXT, base_category TEXT, subject TEXT, features BLOB, ts INTEGER);
CREATE TABLE IF NOT EXISTS senders(addr TEXT PRIMARY KEY, relevance INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY, from_addr TEXT, base_category TEXT,
  category TEXT, enabled INTEGER DEFAULT 1, support INTEGER, ts INTEGER, UNIQUE(from_addr, base_category));
CREATE TABLE IF NOT EXISTS categories(key TEXT PRIMARY KEY, label TEXT, keywords TEXT, protected INTEGER);
CREATE TABLE IF NOT EXISTS folders(id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, active INTEGER DEFAULT 0, note TEXT);
CREATE TABLE IF NOT EXISTS mappings(category TEXT, sub TEXT NOT NULL DEFAULT '', folder_id INTEGER NOT NULL,
  PRIMARY KEY(category, sub));
CREATE TABLE IF NOT EXISTS actions(id INTEGER PRIMARY KEY, ts INTEGER, kind TEXT, origin TEXT, summary TEXT,
  count INTEGER DEFAULT 0, undoable INTEGER DEFAULT 0, undone INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS action_items(action_id INTEGER, key TEXT, subject TEXT, from_folder TEXT,
  to_folder TEXT, to_uidvalidity INTEGER, to_uid INTEGER, undone INTEGER DEFAULT 0,
  state TEXT DEFAULT 'offen', reason TEXT);
CREATE INDEX IF NOT EXISTS ai_key ON action_items(key);
CREATE TABLE IF NOT EXISTS pinned(key TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY, created INTEGER, last INTEGER, device TEXT);
CREATE INDEX IF NOT EXISTS ai_act ON action_items(action_id);
CREATE TABLE IF NOT EXISTS errors(id INTEGER PRIMARY KEY, ts INTEGER, area TEXT, message TEXT);
"""


class DB:
    def __init__(self, path):
        self.lock = threading.RLock()
        path = str(path)
        if path != ":memory:" and not os.path.exists(path):
            os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
        self.c = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA journal_mode=WAL")
        self.c.execute("PRAGMA secure_delete=ON")
        self.c.executescript(SCHEMA)
        if not self.get("salt"):
            self.put("salt", secrets.token_hex(16))

    def q(self, sql, *a):
        with self.lock:
            return self.c.execute(sql, a).fetchall()

    def one(self, sql, *a):
        with self.lock:
            return self.c.execute(sql, a).fetchone()

    def x(self, sql, *a):
        with self.lock:
            return self.c.execute(sql, a)

    def tx(self):
        return _Tx(self)

    def get(self, k, default=None):
        r = self.one("SELECT v FROM kv WHERE k=?", k)
        return json.loads(r["v"]) if r else default

    def put(self, k, v):
        self.x("INSERT INTO kv VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", k, json.dumps(v))

    def settings(self) -> dict:
        return {**DEFAULTS, **self.get("settings", {})}

    def update_settings(self, changes: dict):
        with self.lock:
            s = self.get("settings", {})
            s.update(changes)
            self.put("settings", s)

    def error(self, area, message):
        self.x("INSERT INTO errors(ts,area,message) VALUES(?,?,?)", int(time.time()), area, str(message)[:600])
        self.x("DELETE FROM errors WHERE id <= (SELECT MAX(id) FROM errors) - 1000")

    def action(self, kind, summary, origin="Nutzer", count=0, undoable=0) -> int:
        return self.x("INSERT INTO actions(ts,kind,origin,summary,count,undoable) VALUES(?,?,?,?,?,?)",
                      int(time.time()), kind, origin, summary, count, undoable).lastrowid

    def wipe(self):
        """Alle Analyse- und Zugangsdaten entfernen. Das App-Passwort bleibt bestehen."""
        with self.lock:
            auth = self.get("auth")
            for t in ("kv messages contacts feedback senders rules categories folders mappings actions "
                      "action_items errors pinned").split():
                self.c.execute(f"DELETE FROM {t}")
            self.put("salt", secrets.token_hex(16))
            self.put("auth", auth)
            self.c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self.c.execute("VACUUM")


class _Tx:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.lock.acquire()
        self.nested = self.db.c.in_transaction
        if not self.nested:
            self.db.c.execute("BEGIN")
        return self.db

    def __exit__(self, et, *_):
        try:
            if not self.nested:
                self.db.c.execute("ROLLBACK" if et else "COMMIT")
        finally:
            self.db.lock.release()
