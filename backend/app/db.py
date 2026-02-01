"""Tiny SQLite layer — no ORM, just readable functions.

Three tables:
  conversations(id, title, model_id, created_at)
  messages(id, conversation_id, role, content, model_id, created_at)
  settings(key, value)        -- runtime overrides, e.g. the Ollama host
"""

import sqlite3
import time
from contextlib import contextmanager
from typing import Iterator

from .config import DB_PATH


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def _cursor() -> Iterator[sqlite3.Cursor]:
    conn = _connect()
    try:
        yield conn.cursor()
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with _cursor() as cur:
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                title      TEXT NOT NULL DEFAULT 'New chat',
                model_id   TEXT,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                role            TEXT NOT NULL,
                content         TEXT NOT NULL,
                model_id        TEXT,
                created_at      REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )


# --- settings ---------------------------------------------------------------

def get_setting(key: str, default: str | None = None) -> str | None:
    with _cursor() as cur:
        row = cur.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


# --- conversations ----------------------------------------------------------

def create_conversation(title: str = "New chat", model_id: str | None = None) -> dict:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO conversations(title, model_id, created_at) VALUES(?, ?, ?)",
            (title, model_id, time.time()),
        )
        cid = cur.lastrowid
    return get_conversation(cid)


def list_conversations() -> list[dict]:
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT * FROM conversations ORDER BY created_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_conversation(cid: int) -> dict | None:
    with _cursor() as cur:
        conv = cur.execute(
            "SELECT * FROM conversations WHERE id = ?", (cid,)
        ).fetchone()
        if conv is None:
            return None
        msgs = cur.execute(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id", (cid,)
        ).fetchall()
    out = dict(conv)
    out["messages"] = [dict(m) for m in msgs]
    return out


def delete_conversation(cid: int) -> None:
    with _cursor() as cur:
        cur.execute("DELETE FROM conversations WHERE id = ?", (cid,))


def rename_conversation(cid: int, title: str) -> None:
    with _cursor() as cur:
        cur.execute("UPDATE conversations SET title = ? WHERE id = ?", (title, cid))


def set_conversation_model(cid: int, model_id: str) -> None:
    with _cursor() as cur:
        cur.execute("UPDATE conversations SET model_id = ? WHERE id = ?", (model_id, cid))


# --- messages ---------------------------------------------------------------

def add_message(cid: int, role: str, content: str, model_id: str | None = None) -> dict:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO messages(conversation_id, role, content, model_id, created_at) "
            "VALUES(?, ?, ?, ?, ?)",
            (cid, role, content, model_id, time.time()),
        )
        mid = cur.lastrowid
        row = cur.execute("SELECT * FROM messages WHERE id = ?", (mid,)).fetchone()
    return dict(row)


def get_messages(cid: int) -> list[dict]:
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY id",
            (cid,),
        ).fetchall()
    return [dict(r) for r in rows]
