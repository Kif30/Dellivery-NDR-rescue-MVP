import sqlite3

import pytest
from pydantic import ValidationError

from app import main
from app.db import store


def test_brand_settings_are_isolated_and_persist(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "brands.db")
    store.init_db()
    a = main.BrandRequest(id="brand_a", name="Brand A", supported_languages=["en", "hi"], default_language="hi", reattempt_window_days=1)
    b = main.BrandRequest(id="brand_b", name="Brand B", supported_languages=["ta"], default_language="ta", reminder_after_hours=48)
    store.save_brand(a.id, a.name, a.enabled, a.model_dump(exclude={"id", "name", "enabled"}))
    store.save_brand(b.id, b.name, b.enabled, b.model_dump(exclude={"id", "name", "enabled"}))
    brands = {row["id"]: row for row in store.list_brands()}
    assert brands["brand_a"]["config"]["default_language"] == "hi"
    assert brands["brand_a"]["config"]["reminder_after_hours"] == 24
    assert brands["brand_b"]["config"]["default_language"] == "ta"
    assert brands["brand_b"]["config"]["reminder_after_hours"] == 48


def test_brand_rejects_invalid_language_and_window():
    with pytest.raises(ValidationError):
        main.BrandRequest(id="brand_x", name="X", supported_languages=["fr"], default_language="fr")
    with pytest.raises(ValidationError):
        main.BrandRequest(id="brand_x", name="X", reattempt_window_days=4)


def test_existing_database_migration_removes_conversation_api_key(monkeypatch, tmp_path):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE conversations (id TEXT PRIMARY KEY, awb TEXT NOT NULL, tms_api_key TEXT NOT NULL,
          language TEXT NOT NULL DEFAULT 'en', reason TEXT NOT NULL DEFAULT 'unknown', state TEXT NOT NULL DEFAULT 'started',
          outcome_json TEXT, opted_out INTEGER NOT NULL DEFAULT 0, human_takeover INTEGER NOT NULL DEFAULT 0,
          reminder_sent INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        db.execute("INSERT INTO conversations(id,awb,tms_api_key,created_at,updated_at) VALUES('old','A','secret',?,?)", (store.now_iso(), store.now_iso()))
    monkeypatch.setattr(store, "DB_PATH", path)
    store.init_db()
    with store.connect() as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(conversations)")}
        assert "tms_api_key" not in columns
        assert db.execute("SELECT id FROM conversations WHERE id='old'").fetchone()[0] == "old"
