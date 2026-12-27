"""Small SQLite persistence layer for the time-boxed pilot MVP."""
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path


def _resolve_db_path() -> Path:
    explicit = os.getenv("DB_PATH", "").strip()
    if explicit:
        return Path(explicit)
    db_url = os.getenv("DATABASE_URL", "").strip()
    if db_url.startswith("sqlite:///"):
        raw = db_url[len("sqlite:///"):]
        if raw and raw != ":memory:":
            return Path(raw)
    return Path("dellivery.db")


DB_PATH = _resolve_db_path()
_lock = threading.Lock()


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def connect():
    if str(DB_PATH) != ":memory:" and DB_PATH.parent != Path("."):
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    removed_legacy_key = False
    with _lock, connect() as db:
        db.execute("PRAGMA secure_delete=ON")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS conversations (
          id TEXT PRIMARY KEY, awb TEXT NOT NULL,
          language TEXT NOT NULL DEFAULT 'en', reason TEXT NOT NULL DEFAULT 'unknown',
          state TEXT NOT NULL DEFAULT 'started', outcome_json TEXT,
          opted_out INTEGER NOT NULL DEFAULT 0, human_takeover INTEGER NOT NULL DEFAULT 0,
          reminder_sent INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          brand_id TEXT NOT NULL DEFAULT 'default', ndr_created_at TEXT, ndr_id TEXT,
          customer_name TEXT, payment_mode TEXT, cod_amount REAL, attempt_number INTEGER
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
        CREATE TABLE IF NOT EXISTS brands (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
          config_json TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS voice_sessions (
          id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, provider TEXT NOT NULL,
          status TEXT NOT NULL, duration_seconds INTEGER NOT NULL DEFAULT 0,
          outcome TEXT, transcript_json TEXT NOT NULL DEFAULT '[]',
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS webhook_events (
          event_id TEXT PRIMARY KEY, source TEXT NOT NULL, event_type TEXT NOT NULL,
          status TEXT NOT NULL, payload_hash TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS audit_logs (
          id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL, action TEXT NOT NULL,
          target_id TEXT, details_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS voice_consent (
          conversation_id TEXT PRIMARY KEY, consented INTEGER NOT NULL DEFAULT 0,
          source TEXT NOT NULL, dnd_status TEXT NOT NULL DEFAULT 'unknown',
          recorded_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sync_jobs (
          id TEXT PRIMARY KEY, status TEXT NOT NULL,
          pages_fetched INTEGER NOT NULL DEFAULT 0,
          records_processed INTEGER NOT NULL DEFAULT 0,
          records_saved INTEGER NOT NULL DEFAULT 0,
          current_page INTEGER NOT NULL DEFAULT 1,
          errors_json TEXT NOT NULL DEFAULT '[]',
          new_awbs_json TEXT NOT NULL DEFAULT '[]',
          started_at TEXT NOT NULL, updated_at TEXT NOT NULL, finished_at TEXT
        );
        """)
        # Safe in-place migrations for databases created by the original MVP.
        columns = {row[1] for row in db.execute("PRAGMA table_info(conversations)")}
        if "brand_id" not in columns:
            db.execute("ALTER TABLE conversations ADD COLUMN brand_id TEXT NOT NULL DEFAULT 'default'")
        if "ndr_created_at" not in columns:
            db.execute("ALTER TABLE conversations ADD COLUMN ndr_created_at TEXT")
        if "ndr_id" not in columns:
            db.execute("ALTER TABLE conversations ADD COLUMN ndr_id TEXT")
        if "customer_name" not in columns:
            db.execute("ALTER TABLE conversations ADD COLUMN customer_name TEXT")
        if "payment_mode" not in columns:
            db.execute("ALTER TABLE conversations ADD COLUMN payment_mode TEXT")
        if "cod_amount" not in columns:
            db.execute("ALTER TABLE conversations ADD COLUMN cod_amount REAL")
        if "attempt_number" not in columns:
            db.execute("ALTER TABLE conversations ADD COLUMN attempt_number INTEGER")
        if "tms_api_key" in columns:
            db.execute("ALTER TABLE conversations DROP COLUMN tms_api_key")
            removed_legacy_key = True
        _backfill_ndr_ids(db)
        _deduplicate_conversations(db)
        db.executescript("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_conversations_ndr_id_unique
          ON conversations(ndr_id) WHERE ndr_id IS NOT NULL AND ndr_id != '';
        CREATE INDEX IF NOT EXISTS idx_conversations_awb ON conversations(awb);
        CREATE INDEX IF NOT EXISTS idx_conversations_state ON conversations(state);
        CREATE INDEX IF NOT EXISTS idx_conversations_brand_id ON conversations(brand_id);
        CREATE INDEX IF NOT EXISTS idx_conversations_created ON conversations(ndr_created_at, created_at);
        CREATE INDEX IF NOT EXISTS idx_messages_conv_id ON messages(conversation_id, id);
        CREATE INDEX IF NOT EXISTS idx_timeline_awb ON timeline(awb, id);
        CREATE INDEX IF NOT EXISTS idx_timeline_event_created ON timeline(event_type, created_at);
        """)
        db.execute("""INSERT OR IGNORE INTO brands(id,name,enabled,config_json,updated_at)
                      VALUES('default','Default brand',1,?,?)""",
                   (json.dumps(default_brand_config()), now_iso()))
    if removed_legacy_key:
        # Rebuild pages after the migration so the old column bytes are not left in free space.
        with _lock, connect() as db:
            db.execute("VACUUM")


def _backfill_ndr_ids(db):
    """Populate missing ndr_id values from timeline conversation_started events."""
    rows = db.execute("SELECT id, awb FROM conversations WHERE ndr_id IS NULL OR ndr_id=''").fetchall()
    if not rows:
        return
    timeline_rows = db.execute(
        "SELECT details_json FROM timeline WHERE event_type='conversation_started'"
    ).fetchall()
    cid_to_ndr = {}
    for tr in timeline_rows:
        try:
            details = json.loads(tr[0] or "{}")
            cid = details.get("conversation_id")
            ndr_id = details.get("ndr_id")
            if cid and ndr_id:
                cid_to_ndr[cid] = str(ndr_id)
        except (TypeError, ValueError):
            continue
    for row in rows:
        ndr_id = cid_to_ndr.get(row["id"])
        if ndr_id:
            db.execute("UPDATE conversations SET ndr_id=? WHERE id=?", (ndr_id, row["id"]))


def _conversation_rank(db, row):
    state_priority = {
        "resolved": 5, "refused": 5, "opted_out": 5,
        "needs_human": 4, "closed_abuse": 4,
        "awaiting_slot_confirmation": 3, "awaiting_address_confirmation": 3,
        "awaiting_prepaid_confirmation": 3, "awaiting_rto_confirmation": 3,
        "awaiting_slot": 2, "awaiting_address": 2, "open": 2, "started": 1,
    }
    msg_count = db.execute("SELECT COUNT(*) FROM messages WHERE conversation_id=?", (row["id"],)).fetchone()[0]
    return (
        state_priority.get(row["state"], 0),
        msg_count,
        int(bool(row["human_takeover"])),
        row["updated_at"] or "",
        row["created_at"] or "",
    )


def _deduplicate_conversations(db):
    """Safely merge duplicate conversations sharing the same ndr_id (or legacy rows sharing awb without ndr_id)."""
    all_rows = [dict(r) for r in db.execute("SELECT * FROM conversations").fetchall()]
    groups = {}
    for row in all_rows:
        ndr_id = (row.get("ndr_id") or "").strip()
        key = ("ndr", ndr_id) if ndr_id else ("legacy_awb", row["awb"])
        groups.setdefault(key, []).append(row)

    for _key, group in groups.items():
        if len(group) <= 1:
            continue
        group_sorted = sorted(group, key=lambda r: _conversation_rank(db, r), reverse=True)
        canonical = group_sorted[0]
        existing_texts = {
            (r[0], r[1])
            for r in db.execute("SELECT sender, text FROM messages WHERE conversation_id=?", (canonical["id"],)).fetchall()
        }
        for dup in group_sorted[1:]:
            db.execute("UPDATE voice_sessions SET conversation_id=? WHERE conversation_id=?", (canonical["id"], dup["id"]))
            dup_msgs = db.execute(
                "SELECT sender, text, created_at FROM messages WHERE conversation_id=? ORDER BY id",
                (dup["id"],),
            ).fetchall()
            for sender, text, created_at in dup_msgs:
                if sender == "customer" or (sender, text) not in existing_texts:
                    db.execute(
                        "INSERT INTO messages(conversation_id,sender,text,created_at) VALUES(?,?,?,?)",
                        (canonical["id"], sender, text, created_at),
                    )
                    existing_texts.add((sender, text))
            db.execute("DELETE FROM messages WHERE conversation_id=?", (dup["id"],))
            db.execute("DELETE FROM conversations WHERE id=?", (dup["id"],))


def create_conversation(
    cid, awb, language, reason, brand_id="default",
    ndr_created_at=None, ndr_id=None,
    customer_name=None, payment_mode=None, cod_amount=None, attempt_number=None,
):
    now = now_iso()
    clean_ndr_id = str(ndr_id).strip() if ndr_id else None
    with _lock, connect() as db:
        db.execute("""INSERT INTO conversations
          (id,awb,language,reason,state,outcome_json,opted_out,human_takeover,reminder_sent,
           created_at,updated_at,brand_id,ndr_created_at,ndr_id,
           customer_name,payment_mode,cod_amount,attempt_number)
          VALUES (?,?,?,?,'started',NULL,0,0,0,?,?,?,?,?,?,?,?,?)""",
                   (cid, awb, language, reason, now, now, brand_id, ndr_created_at or now,
                    clean_ndr_id, customer_name, payment_mode, cod_amount, attempt_number))


def get_conversation(cid):
    with connect() as db:
        row = db.execute("SELECT * FROM conversations WHERE id=?", (cid,)).fetchone()
        return dict(row) if row else None


def get_conversation_by_ndr_id(ndr_id):
    if not ndr_id:
        return None
    with connect() as db:
        row = db.execute("SELECT * FROM conversations WHERE ndr_id=? LIMIT 1", (str(ndr_id).strip(),)).fetchone()
        return dict(row) if row else None


def get_conversation_by_awb(awb):
    with connect() as db:
        row = db.execute("SELECT * FROM conversations WHERE awb=? ORDER BY COALESCE(ndr_created_at, created_at) DESC LIMIT 1", (awb,)).fetchone()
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
        rows = db.execute("SELECT * FROM conversations ORDER BY COALESCE(ndr_created_at, created_at) DESC, created_at DESC, rowid DESC").fetchall()
        return [dict(r) for r in rows]


def default_brand_config():
    return {
        "supported_languages": ["en", "hi", "hinglish", "ta"], "default_language": "en",
        "templates": {}, "reattempt_window_days": 3, "allow_sunday": False,
        "reminder_after_hours": 24, "max_reminders": 1, "tone": "helpful and concise",
        "escalation": {"on_write_failure": True, "on_abuse": True},
    }


def list_brands():
    with connect() as db:
        rows = db.execute("SELECT * FROM brands ORDER BY name").fetchall()
    return [{"id": r["id"], "name": r["name"], "enabled": bool(r["enabled"]),
             "config": json.loads(r["config_json"]), "updated_at": r["updated_at"]} for r in rows]


def get_brand(brand_id="default"):
    try:
        return next((brand for brand in list_brands() if brand["id"] == brand_id), None)
    except sqlite3.OperationalError:
        return {"id": "default", "name": "Default brand", "enabled": True, "config": default_brand_config()}


def save_brand(brand_id, name, enabled, config):
    with _lock, connect() as db:
        db.execute("""INSERT INTO brands(id,name,enabled,config_json,updated_at) VALUES(?,?,?,?,?)
          ON CONFLICT(id) DO UPDATE SET name=excluded.name,enabled=excluded.enabled,
          config_json=excluded.config_json,updated_at=excluded.updated_at""",
          (brand_id, name, int(enabled), json.dumps(config, ensure_ascii=False), now_iso()))


def send_reminder_once(conversation_id, awb, text):
    """Atomically record the one reminder and its timeline event."""
    with _lock, connect() as db:
        cursor = db.execute("""UPDATE conversations SET reminder_sent=1,updated_at=?
          WHERE id=? AND reminder_sent=0 AND opted_out=0 AND human_takeover=0
          AND state IN ('started','awaiting_slot','awaiting_address')""",
          (now_iso(), conversation_id))
        if cursor.rowcount != 1:
            return False
        now = now_iso()
        db.execute("INSERT INTO messages(conversation_id,sender,text,created_at) VALUES(?,?,?,?)",
                   (conversation_id, "agent", text, now))
        db.execute("INSERT INTO timeline(awb,event_type,details_json,created_at) VALUES(?,?,?,?)",
                   (awb, "reminder_sent", json.dumps({"conversation_id": conversation_id}), now))
        return True


def create_voice_session(session_id, conversation_id, provider, status):
    now = now_iso()
    with _lock, connect() as db:
        db.execute("INSERT INTO voice_sessions(id,conversation_id,provider,status,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                   (session_id, conversation_id, provider, status, now, now))


def update_voice_session(session_id, **fields):
    allowed = {"status", "duration_seconds", "outcome", "transcript_json"}
    values = {key: value for key, value in fields.items() if key in allowed}
    if not values:
        return
    values["updated_at"] = now_iso()
    with _lock, connect() as db:
        db.execute("UPDATE voice_sessions SET " + ",".join(f"{k}=?" for k in values) + " WHERE id=?",
                   (*values.values(), session_id))


def list_voice_sessions():
    with connect() as db:
        return [dict(r) for r in db.execute("SELECT * FROM voice_sessions ORDER BY created_at DESC").fetchall()]


def event_counts(start=None, end=None, brand_id=None):
    sql = "SELECT event_type,COUNT(*) AS count FROM timeline WHERE 1=1"
    params = []
    if start:
        sql += " AND created_at >= ?"; params.append(start)
    if end:
        sql += " AND created_at < ?"; params.append(end)
    if brand_id:
        sql += " AND awb IN (SELECT awb FROM conversations WHERE brand_id=?)"; params.append(brand_id)
    sql += " GROUP BY event_type"
    with connect() as db:
        return {row["event_type"]: row["count"] for row in db.execute(sql, params).fetchall()}


def message_count(start=None, end=None, brand_id=None):
    sql = "SELECT COUNT(*) FROM messages m JOIN conversations c ON c.id=m.conversation_id WHERE 1=1"
    params = []
    if start:
        sql += " AND m.created_at >= ?"; params.append(start)
    if end:
        sql += " AND m.created_at < ?"; params.append(end)
    if brand_id:
        sql += " AND c.brand_id=?"; params.append(brand_id)
    with connect() as db:
        return db.execute(sql, params).fetchone()[0]


def contacted_conversation_ids():
    """Return conversation IDs that have at least one outbound agent or operator message."""
    with connect() as db:
        rows = db.execute(
            "SELECT DISTINCT conversation_id FROM messages WHERE sender IN ('agent','operator')"
        ).fetchall()
        return {row[0] for row in rows}


def verified_rescue_awbs():
    """Return AWBs that have a verified rescue timeline event (reattempt/address/payment-mode)."""
    with connect() as db:
        rows = db.execute(
            "SELECT DISTINCT awb, event_type FROM timeline WHERE event_type IN ('reattempt_scheduled','address_updated','payment_mode_updated')"
        ).fetchall()
        result = {}
        for awb, event_type in rows:
            result.setdefault(awb, set()).add(event_type)
        return result


def failed_writeback_awbs(start_utc=None, end_utc=None):
    sql = "SELECT DISTINCT awb FROM timeline WHERE event_type='writeback_failed'"
    params = []
    if start_utc:
        sql += " AND created_at >= ?"; params.append(start_utc)
    if end_utc:
        sql += " AND created_at < ?"; params.append(end_utc)
    with connect() as db:
        return {row[0] for row in db.execute(sql, params).fetchall()}


def get_recent_timeline(limit=15, start_utc=None, end_utc=None):
    sql = "SELECT awb, event_type, details_json, created_at FROM timeline WHERE 1=1"
    params = []
    if start_utc:
        sql += " AND created_at >= ?"; params.append(start_utc)
    if end_utc:
        sql += " AND created_at < ?"; params.append(end_utc)
    sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(limit)
    with connect() as db:
        rows = db.execute(sql, params).fetchall()
        return [
            {"awb": r[0], "event_type": r[1], "details": json.loads(r[2] or "{}"), "created_at": r[3]}
            for r in rows
        ]


def record_webhook_event(event_id, source, event_type, status, payload_hash):
    """Idempotently record an inbound webhook event. Returns False if event_id already exists."""
    with _lock, connect() as db:
        cur = db.execute(
            "INSERT OR IGNORE INTO webhook_events(event_id,source,event_type,status,payload_hash,created_at) VALUES(?,?,?,?,?,?)",
            (event_id, source, event_type, status, payload_hash, now_iso()),
        )
        return cur.rowcount == 1


def webhook_stats():
    with connect() as db:
        rows = db.execute("SELECT source, status, COUNT(*) FROM webhook_events GROUP BY source, status").fetchall()
        total = db.execute("SELECT COUNT(*) FROM webhook_events").fetchone()[0]
    by_source = {}
    for source, status, count in rows:
        by_source.setdefault(source, {})[status] = count
    return {"total": total, "by_source": by_source}


def add_audit_log(actor, action, target_id=None, details=None):
    with _lock, connect() as db:
        db.execute(
            "INSERT INTO audit_logs(actor,action,target_id,details_json,created_at) VALUES(?,?,?,?,?)",
            (str(actor or "operator")[:80], str(action)[:80], str(target_id)[:120] if target_id else None,
             json.dumps(details or {}, ensure_ascii=False), now_iso()),
        )


def list_audit_logs(limit=50):
    with connect() as db:
        rows = db.execute(
            "SELECT id, actor, action, target_id, details_json, created_at FROM audit_logs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [
            {"id": r[0], "actor": r[1], "action": r[2], "target_id": r[3],
             "details": json.loads(r[4] or "{}"), "created_at": r[5]}
            for r in rows
        ]


def set_voice_consent(conversation_id, consented, source, dnd_status="unknown"):
    clean_dnd = dnd_status if dnd_status in ("clear", "blocked", "unknown") else "unknown"
    with _lock, connect() as db:
        db.execute(
            """INSERT INTO voice_consent(conversation_id,consented,source,dnd_status,recorded_at)
               VALUES(?,?,?,?,?)
               ON CONFLICT(conversation_id) DO UPDATE SET
                 consented=excluded.consented, source=excluded.source,
                 dnd_status=excluded.dnd_status, recorded_at=excluded.recorded_at""",
            (conversation_id, int(bool(consented)), str(source)[:80], clean_dnd, now_iso()),
        )


def get_voice_consent(conversation_id):
    with connect() as db:
        row = db.execute("SELECT * FROM voice_consent WHERE conversation_id=?", (conversation_id,)).fetchone()
        return dict(row) if row else None


def create_sync_job(job_id):
    now = now_iso()
    with _lock, connect() as db:
        db.execute(
            """INSERT INTO sync_jobs(id,status,pages_fetched,records_processed,records_saved,current_page,
               errors_json,new_awbs_json,started_at,updated_at,finished_at)
               VALUES(?,'running',0,0,0,1,'[]','[]',?,?,NULL)""",
            (job_id, now, now),
        )


def update_sync_job(job_id, **fields):
    allowed = {
        "status", "pages_fetched", "records_processed", "records_saved",
        "current_page", "errors_json", "new_awbs_json", "finished_at",
    }
    values = {k: v for k, v in fields.items() if k in allowed}
    if not values:
        return
    values["updated_at"] = now_iso()
    assignments = ",".join(f"{k}=?" for k in values)
    with _lock, connect() as db:
        db.execute(f"UPDATE sync_jobs SET {assignments} WHERE id=?", (*values.values(), job_id))


def _format_sync_job(row):
    if not row:
        return None
    d = dict(row)
    return {
        "job_id": d["id"],
        "status": d["status"],
        "pages_fetched": d["pages_fetched"],
        "records_processed": d["records_processed"],
        "records_saved": d["records_saved"],
        "current_page": d["current_page"],
        "errors": json.loads(d["errors_json"] or "[]"),
        "new_awbs": json.loads(d["new_awbs_json"] or "[]"),
        "started_at": d["started_at"],
        "updated_at": d["updated_at"],
        "finished_at": d["finished_at"],
    }


def get_sync_job(job_id):
    with connect() as db:
        row = db.execute("SELECT * FROM sync_jobs WHERE id=?", (job_id,)).fetchone()
        return _format_sync_job(row)


def get_active_sync_job():
    with connect() as db:
        row = db.execute(
            "SELECT * FROM sync_jobs WHERE status='running' ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        return _format_sync_job(row)


def get_latest_sync_job():
    with connect() as db:
        row = db.execute("SELECT * FROM sync_jobs ORDER BY started_at DESC LIMIT 1").fetchone()
        return _format_sync_job(row)


def recover_stale_sync_jobs():
    """Mark any orphaned running sync jobs left by a process restart as failed."""
    now = now_iso()
    with _lock, connect() as db:
        rows = db.execute("SELECT id, errors_json FROM sync_jobs WHERE status='running'").fetchall()
        for row in rows:
            try:
                errs = json.loads(row[1] or "[]")
            except (TypeError, ValueError):
                errs = []
            errs.append({"page": None, "error": "Service restarted during sync; partial progress was saved."})
            db.execute(
                "UPDATE sync_jobs SET status='failed', errors_json=?, updated_at=?, finished_at=? WHERE id=?",
                (json.dumps(errs), now, now, row[0]),
            )
        return len(rows)


def purge_expired_conversations(retention_days):
    """Delete closed conversations older than retention_days when explicitly configured (> 0)."""
    if not retention_days or retention_days <= 0:
        return 0
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(days=int(retention_days))).isoformat()
    with _lock, connect() as db:
        rows = db.execute(
            "SELECT id FROM conversations WHERE state IN ('resolved','refused','opted_out','closed_abuse') AND updated_at < ?",
            (cutoff,),
        ).fetchall()
        ids = [r[0] for r in rows]
        for cid in ids:
            db.execute("DELETE FROM messages WHERE conversation_id=?", (cid,))
            db.execute("DELETE FROM voice_sessions WHERE conversation_id=?", (cid,))
            db.execute("DELETE FROM conversations WHERE id=?", (cid,))
        return len(ids)
