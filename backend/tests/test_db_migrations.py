import sqlite3
from pathlib import Path

import pytest

from app import db


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def _legacy_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = _connect(path)
    try:
        conn.executescript(
            """
            CREATE TABLE conversations (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                title           TEXT NOT NULL DEFAULT 'New chat',
                model_id        TEXT,
                created_at      REAL NOT NULL
            );
            CREATE TABLE messages (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                role            TEXT NOT NULL,
                content         TEXT NOT NULL,
                model_id        TEXT,
                created_at      REAL NOT NULL
            );
            INSERT INTO conversations(id, title, model_id, created_at)
            VALUES(1, 'Legacy chat', 'llama3', 1.0);
            INSERT INTO messages(conversation_id, role, content, model_id, created_at)
            VALUES(1, 'user', 'keep me', NULL, 2.0);
            """
        )
        conn.commit()
    finally:
        conn.close()


def _user_version(path: Path) -> int:
    conn = _connect(path)
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


def _message_indexes(path: Path) -> set[str]:
    conn = _connect(path)
    try:
        return {row["name"] for row in conn.execute("PRAGMA index_list(messages)").fetchall()}
    finally:
        conn.close()


def _tables(path: Path) -> set[str]:
    conn = _connect(path)
    try:
        return {row["name"] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()}
    finally:
        conn.close()


def test_fresh_db_initializes_schema_version_and_message_index(tmp_path, monkeypatch):
    path = tmp_path / "fresh.db"
    monkeypatch.setattr(db, "DB_PATH", path)

    db.init_db()

    assert _user_version(path) == db.SCHEMA_VERSION
    assert "idx_messages_conversation_id" in _message_indexes(path)
    assert "mcp_tool_calls" in _tables(path)
    assert "api_connections" in _tables(path)
    assert "api_connection_events" in _tables(path)
    assert not (tmp_path / db.BACKUP_DIR_NAME).exists()


def test_older_db_upgrades_and_creates_one_backup(tmp_path, monkeypatch):
    path = tmp_path / "app.db"
    _legacy_db(path)
    monkeypatch.setattr(db, "DB_PATH", path)

    db.init_db()

    backups = list((tmp_path / db.BACKUP_DIR_NAME).glob("*.sqlite3"))
    assert len(backups) == 1
    assert _user_version(path) == db.SCHEMA_VERSION
    assert "idx_messages_conversation_id" in _message_indexes(path)


def test_newer_db_refuses_to_open(tmp_path, monkeypatch):
    path = tmp_path / "future.db"
    conn = _connect(path)
    try:
        conn.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 1}")
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setattr(db, "DB_PATH", path)

    with pytest.raises(db.UnsupportedSchemaVersion, match="newer than this code supports"):
        db.init_db()
    with pytest.raises(db.UnsupportedSchemaVersion):
        db._connect()


def test_failed_quick_check_refuses_database(tmp_path, monkeypatch):
    path = tmp_path / "corrupt.db"
    path.write_bytes(b"not a sqlite database")
    monkeypatch.setattr(db, "DB_PATH", path)

    with pytest.raises(db.DatabaseIntegrityError, match="quick_check failed"):
        db.init_db()


def test_backup_path_does_not_overwrite_existing_backup(tmp_path, monkeypatch):
    path = tmp_path / "odd name ' quoted.db"
    _legacy_db(path)
    monkeypatch.setattr(db, "DB_PATH", path)
    monkeypatch.setattr(db.time, "strftime", lambda *args: "20260629-120000")
    backup_dir = tmp_path / db.BACKUP_DIR_NAME
    backup_dir.mkdir()
    first = backup_dir / f"odd name ' quoted.schema-v0-to-v{db.SCHEMA_VERSION}.20260629-120000.sqlite3"
    first.write_text("existing backup")

    db.init_db()

    assert first.read_text() == "existing backup"
    assert (backup_dir / f"odd name ' quoted.schema-v0-to-v{db.SCHEMA_VERSION}.20260629-120000-1.sqlite3").exists()


def test_existing_data_remains_readable_after_upgrade(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    _legacy_db(path)
    monkeypatch.setattr(db, "DB_PATH", path)

    db.init_db()

    conversation = db.get_conversation(1)
    assert conversation is not None
    assert conversation["title"] == "Legacy chat"
    assert conversation["kind"] == "chat"
    assert conversation["messages"] == [
        {
            "id": 1,
            "conversation_id": 1,
            "role": "user",
            "content": "keep me",
            "model_id": None,
            "created_at": 2.0,
        }
    ]
