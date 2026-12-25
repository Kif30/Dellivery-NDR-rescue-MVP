"""Small SQLite persistence layer for the time-boxed pilot MVP."""
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path("dellivery.db")
_lock = threading.Lock()


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def connect():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with _lock, connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS conversations (
          id TEXT PRIMARY KEY, awb TEXT NOT NULL, tms_api_key TEXT NOT NULL,
          language TEXT NOT NULL DEFAULT 'en', reason TEXT NOT NULL DEFAULT 'unknown',
          state TEXT NOT NULL DEFAULT 'started', outcome_json TEXT,
          opted_out INTEGER NOT NULL DEFAULT 0, human_takeover INTEGER NOT NULL DEFAULT 0,
          reminder_sent INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS messages (
          id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL,
          sender TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS timeline (
          id INTEGER PRIMARY KEY AUTOINCREMENT, awb TEXT NOT NULL,
          event_type TEXT NOT NULL, details_json TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS writebacks (
          idempotency_key TEXT PRIMARY KEY, awb TEXT NOT NULL, action TEXT NOT NULL,
          payload_hash TEXT NOT NULL, status TEXT NOT NULL, response_json TEXT,
          created_at TEXT NOT NULL
        );
        """)


def create_conversation(cid, awb, key, language, reason):
    with _lock, connect() as db:
        db.execute("INSERT INTO conversations VALUES (?,?,?,?,?,'started',NULL,0,0,0,?,?)",
                   (cid, awb, key, language, reason, now_iso(), now_iso()))


def get_conversation(cid):
    with connect() as db:
        row = db.execute("SELECT * FROM conversations WHERE id=?", (cid,)).fetchone()
        return dict(row) if row else None


def update_conversation(cid, **fields):
    allowed = {"language", "reason", "state", "outcome_json", "opted_out", "human_takeover", "reminder_sent"}
    fields = {k: v for k, v in fields.items() if k in allowed}
    if not fields: return
    fields["updated_at"] = now_iso()
    assignments = ",".join(f"{k}=?" for k in fields)
    with _lock, connect() as db:
        db.execute(f"UPDATE conversations SET {assignments} WHERE id=?", (*fields.values(), cid))


def add_message(cid, sender, text):
    with _lock, connect() as db:
        db.execute("INSERT INTO messages(conversation_id,sender,text,created_at) VALUES(?,?,?,?)",
                   (cid, sender, text, now_iso()))


def get_messages(cid):
    with connect() as db:
        rows = db.execute("SELECT sender,text,created_at FROM messages WHERE conversation_id=? ORDER BY id", (cid,)).fetchall()
        return [dict(r) for r in rows]


def add_timeline(awb, event_type, details):
    with _lock, connect() as db:
        db.execute("INSERT INTO timeline(awb,event_type,details_json,created_at) VALUES(?,?,?,?)",
                   (awb, event_type, json.dumps(details, ensure_ascii=False), now_iso()))


def get_timeline(awb):
    with connect() as db:
        rows = db.execute("SELECT event_type,details_json,created_at FROM timeline WHERE awb=? ORDER BY id", (awb,)).fetchall()
        return [{"event_type": r[0], "details": json.loads(r[1]), "created_at": r[2]} for r in rows]


def list_conversations():
    with connect() as db:
        rows = db.execute("SELECT * FROM conversations ORDER BY updated_at DESC").fetchall()
        return [dict(r) for r in rows]
