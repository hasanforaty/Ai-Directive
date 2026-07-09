"""Tiny SQLite layer — no ORM, just readable functions.

Tables:
  conversations(id, title, model_id, created_at)
  messages(id, conversation_id, role, content, model_id, created_at)
  settings(key, value)        -- runtime overrides, e.g. the Ollama host
  provider_secrets(provider, env_name, ciphertext, updated_at)
  provider_profiles(provider, label, profile_json, created_at, updated_at)
  api_connections(name, token_hash, model_alias, route_type, route_config, ...)
  api_connection_events(connection_id, model_alias, route_type, status, ...)
  embed_chats(name, public_key_hash, connection_id, allowed_origins, ...)
  embed_chat_transcripts(chat_id, connection_id, status, user_message, ...)
  remote_nodes(slug, base_url, token_ciphertext, ...) -- trusted AI Directive nodes
  mcp_tool_calls(server, tool, mutates, status, input_summary, output_summary, ...)
  memory_notes(...)          -- derived index over file-backed Second Mind notes
  memory_proposals(...)      -- reviewed auto-extraction queue
  library(name, ...)          -- the user's editable local-model list
"""

import json
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from . import usage
from .config import DB_PATH


SCHEMA_VERSION = 10
BACKUP_DIR_NAME = "backups"
_SECRET_RE = re.compile(
    r"(?i)\b(bearer\s+)[a-z0-9._~+/=-]+|"
    r"\b(api[_-]?key|token|password|secret)\s*[:=]\s*[^\s,;]+"
)


class DatabaseIntegrityError(RuntimeError):
    """Raised when SQLite reports a corrupt or unreadable database."""


class UnsupportedSchemaVersion(RuntimeError):
    """Raised when the DB was created by newer code than this checkout."""


# sqlite-vec is a loadable extension for in-SQL vector KNN. Optional at
# runtime: if the wheel or extension loading is unavailable on this platform,
# RAG falls back to the in-Python cosine scan (correct, just slower at scale).
try:
    import sqlite_vec as _sqlite_vec
    _VEC_IMPORTABLE = True
except Exception:                       # pragma: no cover - platform dependent
    _sqlite_vec = None
    _VEC_IMPORTABLE = False
_vec_loadable: bool | None = None       # resolved on first connection


def rag_vec_available() -> bool:
    return bool(_VEC_IMPORTABLE and _vec_loadable)


def _try_load_vec(conn: sqlite3.Connection) -> None:
    global _vec_loadable
    if not _VEC_IMPORTABLE or _vec_loadable is False:
        return
    try:
        conn.enable_load_extension(True)
        _sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        _vec_loadable = True
    except Exception:                   # pragma: no cover - platform dependent
        _vec_loadable = False


def _configure_connection(conn: sqlite3.Connection) -> None:
    _try_load_vec(conn)
    conn.execute("PRAGMA foreign_keys = ON")
    # Concurrency hardening: several SSE patterns + the scheduler write at once.
    # WAL lets readers and a writer coexist; busy_timeout makes a contending
    # connection wait briefly instead of failing with "database is locked";
    # synchronous=NORMAL is the safe, faster pairing with WAL.
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA synchronous = NORMAL")


def _user_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _ensure_supported_version(conn: sqlite3.Connection) -> None:
    version = _user_version(conn)
    if version > SCHEMA_VERSION:
        raise UnsupportedSchemaVersion(
            f"SQLite schema version {version} is newer than this code supports "
            f"({SCHEMA_VERSION}); refusing to open {DB_PATH}"
        )


def _connect(*, validate_version: bool = True,
             configure_pragmas: bool = True) -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if validate_version:
        try:
            _ensure_supported_version(conn)
        except Exception:
            conn.close()
            raise
    if configure_pragmas:
        _configure_connection(conn)
    return conn


@contextmanager
def _cursor() -> Iterator[sqlite3.Cursor]:
    conn = _connect()
    try:
        yield conn.cursor()
        conn.commit()
    finally:
        conn.close()


def _quick_check(conn: sqlite3.Connection) -> None:
    try:
        rows = conn.execute("PRAGMA quick_check").fetchall()
    except sqlite3.DatabaseError as exc:
        raise DatabaseIntegrityError(f"SQLite quick_check failed for {DB_PATH}: {exc}") from exc
    problems = [str(row[0]) for row in rows if str(row[0]).lower() != "ok"]
    if problems:
        detail = "; ".join(problems[:3])
        raise DatabaseIntegrityError(f"SQLite quick_check failed for {DB_PATH}: {detail}")


def _backup_path(from_version: int, to_version: int) -> Path:
    backup_dir = DB_PATH.parent / BACKUP_DIR_NAME
    backup_dir.mkdir(parents=True, exist_ok=True)
    timestamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    base = f"{DB_PATH.stem}.schema-v{from_version}-to-v{to_version}.{timestamp}.sqlite3"
    candidate = backup_dir / base
    if not candidate.exists():
        return candidate
    for i in range(1, 10_000):
        candidate = backup_dir / (
            f"{DB_PATH.stem}.schema-v{from_version}-to-v{to_version}."
            f"{timestamp}-{i}.sqlite3"
        )
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"Could not find a free SQLite backup path under {backup_dir}")


def _backup_before_upgrade(conn: sqlite3.Connection, from_version: int,
                           to_version: int) -> Path:
    target = _backup_path(from_version, to_version)
    conn.execute("VACUUM INTO ?", (str(target),))
    return target


def init_db() -> None:
    existed = DB_PATH.exists() and DB_PATH.stat().st_size > 0
    conn = _connect(validate_version=False, configure_pragmas=False)
    try:
        if existed:
            _quick_check(conn)
        version = _user_version(conn)
        if version > SCHEMA_VERSION:
            raise UnsupportedSchemaVersion(
                f"SQLite schema version {version} is newer than this code supports "
                f"({SCHEMA_VERSION}); refusing to open {DB_PATH}"
            )
        if existed and version < SCHEMA_VERSION:
            _backup_before_upgrade(conn, version, SCHEMA_VERSION)
        _configure_connection(conn)
        cur = conn.cursor()
        _apply_schema(cur)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _apply_schema(cur: sqlite3.Cursor) -> None:
    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS conversations (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            title           TEXT NOT NULL DEFAULT 'New chat',
            model_id        TEXT,
            kind            TEXT NOT NULL DEFAULT 'chat',  -- 'chat' | 'council'
            summary         TEXT,           -- rolling summary of old turns
            summary_through INTEGER DEFAULT 0,  -- last message id folded into summary
            system_prompt   TEXT,           -- optional per-conversation system message
            temperature     REAL,           -- optional sampling override (0..2)
            created_at      REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS messages (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            role            TEXT NOT NULL,
            content         TEXT NOT NULL,
            model_id        TEXT,
            meta            TEXT,           -- JSON: council panel for council turns
            created_at      REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (
            key   TEXT PRIMARY KEY,
            value TEXT
        );
        CREATE TABLE IF NOT EXISTS provider_secrets (
            provider   TEXT PRIMARY KEY,
            env_name   TEXT NOT NULL,
            ciphertext TEXT NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS provider_profiles (
            provider     TEXT PRIMARY KEY,
            label        TEXT NOT NULL,
            profile_json TEXT NOT NULL,
            created_at   REAL NOT NULL,
            updated_at   REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS api_connections (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            name             TEXT NOT NULL,
            token_hash       TEXT NOT NULL,
            token_prefix     TEXT NOT NULL,
            enabled          INTEGER NOT NULL DEFAULT 1,
            api_style        TEXT NOT NULL DEFAULT 'openai',
            model_alias      TEXT NOT NULL UNIQUE,
            route_type       TEXT NOT NULL,
            route_config     TEXT NOT NULL DEFAULT '{}',
            limits           TEXT NOT NULL DEFAULT '{}',
            token_rotated_at REAL NOT NULL,
            created_at       REAL NOT NULL,
            updated_at       REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS api_connection_events (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            connection_id  INTEGER REFERENCES api_connections(id) ON DELETE SET NULL,
            connection_name TEXT,
            model_alias    TEXT,
            route_type     TEXT,
            status         TEXT NOT NULL,
            error          TEXT,
            latency_ms     INTEGER,
            usage          TEXT NOT NULL DEFAULT '{}',
            created_at     REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS embed_chats (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            name              TEXT NOT NULL,
            public_key_hash   TEXT NOT NULL,
            public_key_prefix TEXT NOT NULL,
            enabled           INTEGER NOT NULL DEFAULT 1,
            connection_id     INTEGER NOT NULL REFERENCES api_connections(id) ON DELETE CASCADE,
            allowed_origins   TEXT NOT NULL DEFAULT '[]',
            widget_config     TEXT NOT NULL DEFAULT '{}',
            limits            TEXT NOT NULL DEFAULT '{}',
            key_rotated_at    REAL NOT NULL,
            created_at        REAL NOT NULL,
            updated_at        REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS embed_chat_transcripts (
            id                 INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id            INTEGER REFERENCES embed_chats(id) ON DELETE CASCADE,
            chat_name          TEXT,
            connection_id      INTEGER REFERENCES api_connections(id) ON DELETE SET NULL,
            connection_name    TEXT,
            origin             TEXT,
            session_id         TEXT,
            status             TEXT NOT NULL,
            user_message       TEXT,
            assistant_response TEXT,
            error              TEXT,
            sources            TEXT NOT NULL DEFAULT '[]',
            usage              TEXT NOT NULL DEFAULT '{}',
            created_at         REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS remote_nodes (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            slug             TEXT NOT NULL UNIQUE,
            name             TEXT NOT NULL,
            base_url         TEXT NOT NULL,
            token_ciphertext TEXT NOT NULL,
            enabled          INTEGER NOT NULL DEFAULT 1,
            timeout_seconds  REAL NOT NULL DEFAULT 120,
            max_request_bytes INTEGER NOT NULL DEFAULT 1048576,
            last_status      TEXT,
            last_error       TEXT,
            last_checked_at  REAL,
            last_latency_ms  INTEGER,
            last_model_count INTEGER,
            created_at       REAL NOT NULL,
            updated_at       REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS remote_node_events (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            node_id     INTEGER REFERENCES remote_nodes(id) ON DELETE SET NULL,
            node_slug   TEXT,
            event       TEXT NOT NULL,
            status      TEXT NOT NULL,
            error       TEXT,
            latency_ms  INTEGER,
            model_count INTEGER,
            created_at  REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS mcp_tool_calls (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            server         TEXT NOT NULL,
            tool           TEXT NOT NULL,
            mutates        INTEGER NOT NULL,
            status         TEXT NOT NULL,
            error          TEXT,
            input_summary  TEXT,
            output_summary TEXT,
            created_at     REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS workflows (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT NOT NULL DEFAULT 'New workflow',
            schedule    TEXT,            -- cron string, or NULL for manual-only
            created_at  REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS workflow_steps (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            workflow_id   INTEGER NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
            position      INTEGER NOT NULL,
            type          TEXT NOT NULL,   -- 'ai' | 'code' | 'tool'
            label         TEXT,
            config        TEXT,            -- JSON: ai={model_id,instruction} code={source} tool={tool,params}
            input_schema  TEXT,            -- JSON schema documenting this step's expected input (or NULL)
            output_schema TEXT             -- JSON schema for this step's output (or NULL)
        );
        CREATE TABLE IF NOT EXISTS workflow_runs (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            workflow_id  INTEGER NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
            status       TEXT NOT NULL,    -- 'running' | 'ok' | 'error'
            log          TEXT,             -- JSON: per-step {label,type,input,output,error}
            error        TEXT,
            started_at   REAL NOT NULL,
            finished_at  REAL
        );
        CREATE TABLE IF NOT EXISTS schemas (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            name       TEXT NOT NULL,
            schema     TEXT NOT NULL,   -- JSON schema
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS agent_sessions (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            goal        TEXT NOT NULL,
            model_id    TEXT NOT NULL,
            mode        TEXT NOT NULL,    -- 'auto' | 'approve'
            workspace   TEXT,             -- workspace dir (build/run sessions)
            status      TEXT NOT NULL,    -- 'running'|'await_approval'|'ok'|'error'|'cancelled'
            steps       TEXT,             -- JSON: [{thought,action,action_input,observation,...}]
            answer      TEXT,             -- final answer when finished
            error       TEXT,
            started_at  REAL NOT NULL,
            finished_at REAL
        );
        CREATE TABLE IF NOT EXISTS tts_voices (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT NOT NULL,
            kind        TEXT NOT NULL,    -- 'designed' | 'cloned'
            instruct    TEXT,             -- designed: the voice description
            model       TEXT,             -- Qwen3-TTS size hint used
            seed        INTEGER,          -- optional fixed seed for reproducibility
            asset_path  TEXT,             -- cloned (Phase 2): saved speaker embedding
            sensitive   INTEGER NOT NULL DEFAULT 0,  -- cloned voices: never exported
            created_at  REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS library (
            name        TEXT PRIMARY KEY,
            label       TEXT,
            params      TEXT,
            size_gb     REAL,
            min_ram_gb  INTEGER,
            family      TEXT,
            tags        TEXT,           -- JSON array
            description TEXT,
            source      TEXT,           -- 'seed' | 'user'
            created_at  REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS rag_documents (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            title       TEXT NOT NULL,
            source      TEXT,           -- url / file path / 'text'
            -- how vectors were produced: "<model>|prefix" or "<model>|plain";
            -- '' means pre-scheme rows (current model, plain text)
            embedding_scheme TEXT NOT NULL DEFAULT '',
            created_at  REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS rag_tags (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT NOT NULL UNIQUE,
            created_at  REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS rag_document_tags (
            doc_id      INTEGER NOT NULL REFERENCES rag_documents(id) ON DELETE CASCADE,
            tag_id      INTEGER NOT NULL REFERENCES rag_tags(id) ON DELETE CASCADE,
            PRIMARY KEY(doc_id, tag_id)
        );
        CREATE TABLE IF NOT EXISTS rag_chunks (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id      INTEGER NOT NULL REFERENCES rag_documents(id) ON DELETE CASCADE,
            ordinal     INTEGER NOT NULL,   -- chunk index within the document
            text        TEXT NOT NULL,
            context     TEXT,               -- optional model-generated situating context
            embedding   TEXT NOT NULL,      -- JSON float array (cosine KNN in Python)
            dims        INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS memory_notes (
            id           TEXT PRIMARY KEY,
            title        TEXT NOT NULL,
            scope        TEXT NOT NULL,      -- app | project
            project_path TEXT,
            path         TEXT NOT NULL,
            body         TEXT NOT NULL,
            tags         TEXT NOT NULL DEFAULT '[]',
            links        TEXT NOT NULL DEFAULT '[]',
            pinned       INTEGER NOT NULL DEFAULT 0,
            importance   REAL NOT NULL DEFAULT 0,
            source       TEXT,
            source_ref   TEXT,
            created_at   REAL NOT NULL,
            updated_at   REAL NOT NULL,
            indexed_at   REAL NOT NULL,
            mtime        REAL,
            content_hash TEXT
        );
        CREATE TABLE IF NOT EXISTS memory_recall_events (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            query        TEXT NOT NULL,
            note_ids     TEXT NOT NULL,
            scores       TEXT NOT NULL,
            scope        TEXT NOT NULL,
            project_path TEXT,
            created_at   REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS memory_proposals (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            status      TEXT NOT NULL DEFAULT 'pending',
            operation   TEXT NOT NULL,
            note_id     TEXT,
            payload     TEXT NOT NULL,
            reason      TEXT,
            source      TEXT,
            source_ref  TEXT,
            created_at  REAL NOT NULL,
            decided_at  REAL
        );
        CREATE INDEX IF NOT EXISTS idx_messages_conversation_id ON messages(conversation_id);
        CREATE INDEX IF NOT EXISTS idx_api_connections_enabled ON api_connections(enabled);
        CREATE INDEX IF NOT EXISTS idx_api_connection_events_created_at ON api_connection_events(created_at);
        CREATE INDEX IF NOT EXISTS idx_api_connection_events_connection_id ON api_connection_events(connection_id);
        CREATE INDEX IF NOT EXISTS idx_embed_chats_connection_id ON embed_chats(connection_id);
        CREATE INDEX IF NOT EXISTS idx_embed_chats_enabled ON embed_chats(enabled);
        CREATE INDEX IF NOT EXISTS idx_embed_chat_transcripts_chat_created ON embed_chat_transcripts(chat_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_embed_chat_transcripts_connection_created ON embed_chat_transcripts(connection_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_mcp_tool_calls_created_at ON mcp_tool_calls(created_at);
        CREATE INDEX IF NOT EXISTS idx_mcp_tool_calls_server_tool ON mcp_tool_calls(server, tool);
        CREATE INDEX IF NOT EXISTS idx_rag_chunks_doc ON rag_chunks(doc_id);
        CREATE INDEX IF NOT EXISTS idx_rag_document_tags_tag ON rag_document_tags(tag_id);
        CREATE INDEX IF NOT EXISTS idx_memory_notes_scope ON memory_notes(scope, project_path);
        CREATE INDEX IF NOT EXISTS idx_memory_notes_updated_at ON memory_notes(updated_at);
        CREATE INDEX IF NOT EXISTS idx_memory_recall_created_at ON memory_recall_events(created_at);
        CREATE INDEX IF NOT EXISTS idx_memory_proposals_status ON memory_proposals(status, created_at);
        """
    )
    # Migrations: add newer columns to a pre-existing conversations table.
    cols = [r[1] for r in cur.execute("PRAGMA table_info(conversations)").fetchall()]
    if "system_prompt" not in cols:
        cur.execute("ALTER TABLE conversations ADD COLUMN system_prompt TEXT")
    if "temperature" not in cols:
        cur.execute("ALTER TABLE conversations ADD COLUMN temperature REAL")
    if "kind" not in cols:
        cur.execute("ALTER TABLE conversations ADD COLUMN kind TEXT NOT NULL DEFAULT 'chat'")
    if "summary" not in cols:
        cur.execute("ALTER TABLE conversations ADD COLUMN summary TEXT")
    if "summary_through" not in cols:
        cur.execute("ALTER TABLE conversations ADD COLUMN summary_through INTEGER DEFAULT 0")
    mcols = [r[1] for r in cur.execute("PRAGMA table_info(messages)").fetchall()]
    if "meta" not in mcols:
        cur.execute("ALTER TABLE messages ADD COLUMN meta TEXT")
    rncols = [r[1] for r in cur.execute("PRAGMA table_info(remote_nodes)").fetchall()]
    if "timeout_seconds" not in rncols:
        cur.execute("ALTER TABLE remote_nodes ADD COLUMN timeout_seconds REAL NOT NULL DEFAULT 120")
    if "max_request_bytes" not in rncols:
        cur.execute("ALTER TABLE remote_nodes ADD COLUMN max_request_bytes INTEGER NOT NULL DEFAULT 1048576")
    if "last_latency_ms" not in rncols:
        cur.execute("ALTER TABLE remote_nodes ADD COLUMN last_latency_ms INTEGER")
    if "last_model_count" not in rncols:
        cur.execute("ALTER TABLE remote_nodes ADD COLUMN last_model_count INTEGER")
    wcols = [r[1] for r in cur.execute("PRAGMA table_info(workflow_steps)").fetchall()]
    if "input_schema" not in wcols:
        cur.execute("ALTER TABLE workflow_steps ADD COLUMN input_schema TEXT")
    if "output_schema" not in wcols:
        cur.execute("ALTER TABLE workflow_steps ADD COLUMN output_schema TEXT")
    rdcols = [r[1] for r in cur.execute("PRAGMA table_info(rag_documents)").fetchall()]
    if "embedding_scheme" not in rdcols:
        cur.execute("ALTER TABLE rag_documents ADD COLUMN embedding_scheme TEXT NOT NULL DEFAULT ''")
    rccols = [r[1] for r in cur.execute("PRAGMA table_info(rag_chunks)").fetchall()]
    if "context" not in rccols:
        cur.execute("ALTER TABLE rag_chunks ADD COLUMN context TEXT")
    # Lexical index for RAG candidate narrowing at scale (rowid = chunk id).
    # FTS5 ships with SQLite; the vector twin (rag_vec) is created lazily by
    # _ensure_rag_vec because sqlite-vec needs fixed dimensions per model.
    cur.execute("CREATE VIRTUAL TABLE IF NOT EXISTS rag_fts USING fts5(text, title, source)")
    # Full-text search over chat history (rowid = message id). Maintained by
    # add/update/delete_message and delete_conversation; backfilled here.
    cur.execute("CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(content)")
    cur.execute(
        "INSERT INTO messages_fts(rowid, content) "
        "SELECT id, content FROM messages WHERE id NOT IN (SELECT rowid FROM messages_fts)"
    )
    cur.execute(
        "INSERT INTO rag_fts(rowid, text, title, source) "
        "SELECT c.id, c.text, d.title, COALESCE(d.source, '') "
        "FROM rag_chunks c JOIN rag_documents d ON d.id = c.doc_id "
        "WHERE c.id NOT IN (SELECT rowid FROM rag_fts)"
    )


# --- Second Mind memory -----------------------------------------------------

def _row_to_memory_note(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["tags"] = json.loads(d.get("tags") or "[]")
    d["links"] = json.loads(d.get("links") or "[]")
    d["pinned"] = bool(d.get("pinned"))
    return d


def upsert_memory_note(note: dict) -> dict:
    now = time.time()
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO memory_notes(id, title, scope, project_path, path, body, tags, links, pinned, "
            "importance, source, source_ref, created_at, updated_at, indexed_at, mtime, content_hash) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET title=excluded.title, scope=excluded.scope, "
            "project_path=excluded.project_path, path=excluded.path, body=excluded.body, "
            "tags=excluded.tags, links=excluded.links, pinned=excluded.pinned, "
            "importance=excluded.importance, source=excluded.source, source_ref=excluded.source_ref, "
            "updated_at=excluded.updated_at, indexed_at=excluded.indexed_at, mtime=excluded.mtime, "
            "content_hash=excluded.content_hash",
            (
                note["id"], note["title"], note["scope"], note.get("project_path"), note["path"],
                note.get("body") or "", json.dumps(note.get("tags") or []),
                json.dumps(note.get("links") or []), 1 if note.get("pinned") else 0,
                float(note.get("importance") or 0), note.get("source"), note.get("source_ref"),
                float(note.get("created_at") or now), float(note.get("updated_at") or now),
                now, note.get("mtime"), note.get("content_hash"),
            ),
        )
        row = cur.execute("SELECT * FROM memory_notes WHERE id = ?", (note["id"],)).fetchone()
    return _row_to_memory_note(row)


def delete_memory_note(note_id: str) -> None:
    with _cursor() as cur:
        cur.execute("DELETE FROM memory_notes WHERE id = ?", (note_id,))


def get_memory_note(note_id: str) -> dict | None:
    with _cursor() as cur:
        row = cur.execute("SELECT * FROM memory_notes WHERE id = ?", (note_id,)).fetchone()
    return _row_to_memory_note(row) if row else None


def list_memory_notes(scope: str | None = None, project_path: str | None = None,
                      tags: list[str] | None = None) -> list[dict]:
    where: list[str] = []
    params: list[object] = []
    if scope:
        where.append("scope = ?")
        params.append(scope)
    if project_path:
        where.append("project_path = ?")
        params.append(project_path)
    sql = "SELECT * FROM memory_notes"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY pinned DESC, updated_at DESC"
    with _cursor() as cur:
        rows = cur.execute(sql, params).fetchall()
    notes = [_row_to_memory_note(r) for r in rows]
    wanted = {str(t).strip().lower() for t in (tags or []) if str(t).strip()}
    if wanted:
        notes = [n for n in notes if wanted.intersection(set(n.get("tags") or []))]
    return notes


def replace_memory_index(notes: list[dict], *, scope: str, project_path: str | None = None) -> None:
    keep = {n["id"] for n in notes}
    with _cursor() as cur:
        if project_path:
            existing = cur.execute(
                "SELECT id FROM memory_notes WHERE scope = ? AND project_path = ?",
                (scope, project_path),
            ).fetchall()
        else:
            existing = cur.execute(
                "SELECT id FROM memory_notes WHERE scope = ? AND project_path IS NULL",
                (scope,),
            ).fetchall()
        for row in existing:
            if row["id"] not in keep:
                cur.execute("DELETE FROM memory_notes WHERE id = ?", (row["id"],))
    for note in notes:
        upsert_memory_note(note)


def add_memory_recall_event(*, query: str, notes: list[dict], scope: str,
                            project_path: str | None = None) -> dict:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO memory_recall_events(query, note_ids, scores, scope, project_path, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (
                query,
                json.dumps([n["id"] for n in notes]),
                json.dumps({n["id"]: n.get("score", 0) for n in notes}),
                scope,
                project_path,
                time.time(),
            ),
        )
        row = cur.execute("SELECT * FROM memory_recall_events WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def list_memory_recall_events(note_id: str | None = None, limit: int = 20) -> list[dict]:
    requested_limit = max(1, min(200, int(limit)))
    fetch_limit = 1000 if note_id else requested_limit
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT * FROM memory_recall_events ORDER BY created_at DESC LIMIT ?",
            (fetch_limit,),
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["note_ids"] = json.loads(item.get("note_ids") or "[]")
        item["scores"] = json.loads(item.get("scores") or "{}")
        if note_id and note_id not in item["note_ids"]:
            continue
        out.append(item)
        if len(out) >= requested_limit:
            break
    return out


def add_memory_proposal(*, operation: str, payload: dict, note_id: str | None = None,
                        reason: str | None = None, source: str | None = None,
                        source_ref: str | None = None) -> dict:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO memory_proposals(status, operation, note_id, payload, reason, source, source_ref, created_at) "
            "VALUES('pending', ?, ?, ?, ?, ?, ?, ?)",
            (operation, note_id, json.dumps(payload), reason, source, source_ref, time.time()),
        )
        row = cur.execute("SELECT * FROM memory_proposals WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_memory_proposal(row)


def _row_to_memory_proposal(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["payload"] = json.loads(d.get("payload") or "{}")
    return d


def list_memory_proposals(status: str | None = "pending") -> list[dict]:
    with _cursor() as cur:
        if status:
            rows = cur.execute(
                "SELECT * FROM memory_proposals WHERE status = ? ORDER BY created_at DESC",
                (status,),
            ).fetchall()
        else:
            rows = cur.execute("SELECT * FROM memory_proposals ORDER BY created_at DESC").fetchall()
    return [_row_to_memory_proposal(r) for r in rows]


def set_memory_proposal_status(proposal_id: int, status: str) -> dict | None:
    with _cursor() as cur:
        cur.execute(
            "UPDATE memory_proposals SET status = ?, decided_at = ? WHERE id = ?",
            (status, time.time(), proposal_id),
        )
        row = cur.execute("SELECT * FROM memory_proposals WHERE id = ?", (proposal_id,)).fetchone()
    return _row_to_memory_proposal(row) if row else None


# --- library (the editable model list) --------------------------------------

def _row_to_lib(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["tags"] = json.loads(d.get("tags") or "[]")
    return d


def list_library() -> list[dict]:
    with _cursor() as cur:
        rows = cur.execute("SELECT * FROM library ORDER BY created_at").fetchall()
    return [_row_to_lib(r) for r in rows]


def add_library(entry: dict, source: str = "user") -> dict:
    """Insert a model into the list (no-op upsert if it already exists)."""
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO library(name, label, params, size_gb, min_ram_gb, family, "
            "tags, description, source, created_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(name) DO NOTHING",
            (
                entry["name"],
                entry.get("label") or entry["name"],
                entry.get("params"),
                entry.get("size_gb"),
                entry.get("min_ram_gb"),
                entry.get("family"),
                json.dumps(entry.get("tags") or []),
                entry.get("description"),
                source,
                time.time(),
            ),
        )
        row = cur.execute("SELECT * FROM library WHERE name = ?", (entry["name"],)).fetchone()
    return _row_to_lib(row)


def forget_library(name: str) -> None:
    """Remove an entry from the list (does NOT uninstall weights)."""
    with _cursor() as cur:
        cur.execute("DELETE FROM library WHERE name = ?", (name,))


def update_library_meta(name: str, *, params=None, family=None, size_gb=None) -> None:
    """Backfill metadata learned after a model is installed (from /api/show)."""
    with _cursor() as cur:
        cur.execute(
            "UPDATE library SET "
            "params = COALESCE(?, params), "
            "family = COALESCE(?, family), "
            "size_gb = COALESCE(?, size_gb) "
            "WHERE name = ?",
            (params, family, size_gb, name),
        )


def seed_library(entries: list[dict]) -> None:
    """Seed curated models. Adds each name only once ever — so new catalog
    entries appear on upgrade, but models the user removed are NOT resurrected.
    """
    seeded = set(json.loads(get_setting("library_seeded_names") or "[]"))
    changed = False
    for e in entries:
        if e["name"] not in seeded:
            add_library(e, source="seed")
            seeded.add(e["name"])
            changed = True
    if changed:
        set_setting("library_seeded_names", json.dumps(sorted(seeded)))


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


def delete_setting(key: str) -> None:
    with _cursor() as cur:
        cur.execute("DELETE FROM settings WHERE key = ?", (key,))


# --- encrypted provider secrets --------------------------------------------

def list_provider_secrets() -> list[dict]:
    with _cursor() as cur:
        rows = cur.execute("SELECT * FROM provider_secrets ORDER BY provider").fetchall()
    return [dict(r) for r in rows]


def get_provider_secret(provider: str) -> dict | None:
    with _cursor() as cur:
        row = cur.execute("SELECT * FROM provider_secrets WHERE provider = ?", (provider,)).fetchone()
    return dict(row) if row else None


def set_provider_secret(provider: str, env_name: str, ciphertext: str) -> None:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO provider_secrets(provider, env_name, ciphertext, updated_at) VALUES(?, ?, ?, ?) "
            "ON CONFLICT(provider) DO UPDATE SET env_name = excluded.env_name, "
            "ciphertext = excluded.ciphertext, updated_at = excluded.updated_at",
            (provider, env_name, ciphertext, time.time()),
        )


def delete_provider_secret(provider: str) -> None:
    with _cursor() as cur:
        cur.execute("DELETE FROM provider_secrets WHERE provider = ?", (provider,))


# --- custom provider profiles ----------------------------------------------

def list_provider_profiles() -> list[dict]:
    with _cursor() as cur:
        rows = cur.execute("SELECT * FROM provider_profiles ORDER BY label").fetchall()
    return [dict(r) for r in rows]


def get_provider_profile(provider: str) -> dict | None:
    with _cursor() as cur:
        row = cur.execute("SELECT * FROM provider_profiles WHERE provider = ?", (provider,)).fetchone()
    return dict(row) if row else None


def set_provider_profile(provider: str, label: str, profile_json: str) -> None:
    now = time.time()
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO provider_profiles(provider, label, profile_json, created_at, updated_at) "
            "VALUES(?, ?, ?, ?, ?) "
            "ON CONFLICT(provider) DO UPDATE SET label = excluded.label, "
            "profile_json = excluded.profile_json, updated_at = excluded.updated_at",
            (provider, label, profile_json, now, now),
        )


def delete_provider_profile(provider: str) -> None:
    with _cursor() as cur:
        cur.execute("DELETE FROM provider_profiles WHERE provider = ?", (provider,))
        cur.execute("DELETE FROM provider_secrets WHERE provider = ?", (provider,))


# --- API gateway connections ------------------------------------------------

def _json_or_empty_object(raw: str | None) -> dict:
    try:
        value = json.loads(raw or "{}")
    except Exception:
        return {}
    return value if isinstance(value, dict) else {}


def _redact_event_text(value: str | None, limit: int = 1000) -> str | None:
    if value is None:
        return None
    text = _SECRET_RE.sub(
        lambda m: f"{m.group(1)}[REDACTED]" if m.group(1) and m.group(1).lower().startswith("bearer") else "[REDACTED]",
        str(value),
    )
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "...<truncated>"


def _row_to_api_connection(row: sqlite3.Row) -> dict:
    d = dict(row)
    d.pop("token_hash", None)
    d["enabled"] = bool(d.get("enabled"))
    d["token_configured"] = bool(d.get("token_prefix"))
    d["route_config"] = _json_or_empty_object(d.get("route_config"))
    d["limits"] = _json_or_empty_object(d.get("limits"))
    return d


def create_api_connection(*, name: str, token_hash: str, token_prefix: str,
                          api_style: str, model_alias: str, route_type: str,
                          route_config: dict | None = None,
                          limits: dict | None = None,
                          enabled: bool = True) -> dict:
    now = time.time()
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO api_connections(name, token_hash, token_prefix, enabled, api_style, "
            "model_alias, route_type, route_config, limits, token_rotated_at, created_at, updated_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                name, token_hash, token_prefix, 1 if enabled else 0, api_style, model_alias,
                route_type, json.dumps(route_config or {}), json.dumps(limits or {}),
                now, now, now,
            ),
        )
        row = cur.execute("SELECT * FROM api_connections WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_api_connection(row)


def list_api_connections() -> list[dict]:
    with _cursor() as cur:
        rows = cur.execute("SELECT * FROM api_connections ORDER BY name COLLATE NOCASE").fetchall()
    return [_row_to_api_connection(r) for r in rows]


def get_api_connection(connection_id: int) -> dict | None:
    with _cursor() as cur:
        row = cur.execute("SELECT * FROM api_connections WHERE id = ?", (connection_id,)).fetchone()
    return _row_to_api_connection(row) if row else None


def get_api_connection_by_alias(model_alias: str) -> dict | None:
    with _cursor() as cur:
        row = cur.execute("SELECT * FROM api_connections WHERE model_alias = ?", (model_alias,)).fetchone()
    return _row_to_api_connection(row) if row else None


def list_api_connection_auth_rows() -> list[dict]:
    """Internal auth helper rows. Public API responses must not use this."""
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT id, name, token_hash, token_prefix, enabled, api_style, model_alias, "
            "route_type, route_config, limits, token_rotated_at, created_at, updated_at "
            "FROM api_connections ORDER BY id"
        ).fetchall()
    out = []
    for row in rows:
        d = dict(row)
        d["enabled"] = bool(d.get("enabled"))
        d["route_config"] = _json_or_empty_object(d.get("route_config"))
        d["limits"] = _json_or_empty_object(d.get("limits"))
        out.append(d)
    return out


def update_api_connection(connection_id: int, **updates) -> dict | None:
    allowed = {"name", "enabled", "api_style", "model_alias", "route_type", "route_config", "limits"}
    fields: list[str] = []
    values: list[object] = []
    for key, value in updates.items():
        if key not in allowed or value is None:
            continue
        fields.append(f"{key} = ?")
        if key == "enabled":
            values.append(1 if value else 0)
        elif key in {"route_config", "limits"}:
            values.append(json.dumps(value or {}))
        else:
            values.append(value)
    if fields:
        fields.append("updated_at = ?")
        values.extend([time.time(), connection_id])
        with _cursor() as cur:
            cur.execute(f"UPDATE api_connections SET {', '.join(fields)} WHERE id = ?", values)
    return get_api_connection(connection_id)


def rotate_api_connection_token(connection_id: int, *, token_hash: str,
                                token_prefix: str) -> dict | None:
    now = time.time()
    with _cursor() as cur:
        cur.execute(
            "UPDATE api_connections SET token_hash = ?, token_prefix = ?, "
            "token_rotated_at = ?, updated_at = ? WHERE id = ?",
            (token_hash, token_prefix, now, now, connection_id),
        )
    return get_api_connection(connection_id)


def delete_api_connection(connection_id: int) -> bool:
    with _cursor() as cur:
        cur.execute("DELETE FROM api_connections WHERE id = ?", (connection_id,))
        return cur.rowcount > 0


def add_api_connection_event(*, connection_id: int | None,
                             connection_name: str | None = None,
                             model_alias: str | None = None,
                             route_type: str | None = None,
                             status: str,
                             error: str | None = None,
                             latency_ms: int | None = None,
                             usage: dict | None = None) -> dict:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO api_connection_events(connection_id, connection_name, model_alias, route_type, "
            "status, error, latency_ms, usage, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                connection_id, connection_name, model_alias, route_type, status,
                _redact_event_text(error), latency_ms, json.dumps(usage or {}), time.time(),
            ),
        )
        row = cur.execute("SELECT * FROM api_connection_events WHERE id = ?", (cur.lastrowid,)).fetchone()
    out = dict(row)
    out["usage"] = _json_or_empty_object(out.get("usage"))
    return out


def list_api_connection_events(limit: int = 50,
                               connection_id: int | None = None) -> list[dict]:
    safe_limit = max(1, min(200, int(limit)))
    params: list[object] = []
    sql = "SELECT * FROM api_connection_events"
    if connection_id is not None:
        sql += " WHERE connection_id = ?"
        params.append(connection_id)
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(safe_limit)
    with _cursor() as cur:
        rows = cur.execute(sql, params).fetchall()
    out = []
    for row in rows:
        d = dict(row)
        d["usage"] = _json_or_empty_object(d.get("usage"))
        out.append(d)
    return out


# --- Embedded website chats -------------------------------------------------

def _json_or_empty_list(raw: str | None) -> list:
    try:
        value = json.loads(raw or "[]")
    except Exception:
        return []
    return value if isinstance(value, list) else []


def _row_to_embed_chat(row: sqlite3.Row) -> dict:
    d = dict(row)
    d.pop("public_key_hash", None)
    d["enabled"] = bool(d.get("enabled"))
    d["public_key_configured"] = bool(d.get("public_key_prefix"))
    d["allowed_origins"] = _json_or_empty_list(d.get("allowed_origins"))
    d["widget_config"] = _json_or_empty_object(d.get("widget_config"))
    d["limits"] = _json_or_empty_object(d.get("limits"))
    return d


def create_embed_chat(*, name: str, public_key_hash: str, public_key_prefix: str,
                      connection_id: int, allowed_origins: list[str] | None = None,
                      widget_config: dict | None = None, limits: dict | None = None,
                      enabled: bool = True) -> dict:
    now = time.time()
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO embed_chats(name, public_key_hash, public_key_prefix, enabled, connection_id, "
            "allowed_origins, widget_config, limits, key_rotated_at, created_at, updated_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                name, public_key_hash, public_key_prefix, 1 if enabled else 0, connection_id,
                json.dumps(allowed_origins or []), json.dumps(widget_config or {}),
                json.dumps(limits or {}), now, now, now,
            ),
        )
        row = cur.execute("SELECT * FROM embed_chats WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_embed_chat(row)


def list_embed_chats() -> list[dict]:
    with _cursor() as cur:
        rows = cur.execute(
            """
            SELECT e.*, c.name AS connection_name, c.model_alias, c.route_type
            FROM embed_chats e
            LEFT JOIN api_connections c ON c.id = e.connection_id
            ORDER BY e.name COLLATE NOCASE
            """
        ).fetchall()
    return [_row_to_embed_chat(r) for r in rows]


def get_embed_chat(chat_id: int) -> dict | None:
    with _cursor() as cur:
        row = cur.execute(
            """
            SELECT e.*, c.name AS connection_name, c.model_alias, c.route_type
            FROM embed_chats e
            LEFT JOIN api_connections c ON c.id = e.connection_id
            WHERE e.id = ?
            """,
            (chat_id,),
        ).fetchone()
    return _row_to_embed_chat(row) if row else None


def list_embed_chat_auth_rows() -> list[dict]:
    """Internal auth helper rows. Public API responses must not use this."""
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT * FROM embed_chats ORDER BY id"
        ).fetchall()
    out = []
    for row in rows:
        d = dict(row)
        d["enabled"] = bool(d.get("enabled"))
        d["allowed_origins"] = _json_or_empty_list(d.get("allowed_origins"))
        d["widget_config"] = _json_or_empty_object(d.get("widget_config"))
        d["limits"] = _json_or_empty_object(d.get("limits"))
        out.append(d)
    return out


def update_embed_chat(chat_id: int, **updates) -> dict | None:
    allowed = {"name", "enabled", "connection_id", "allowed_origins", "widget_config", "limits"}
    fields: list[str] = []
    values: list[object] = []
    for key, value in updates.items():
        if key not in allowed or value is None:
            continue
        fields.append(f"{key} = ?")
        if key == "enabled":
            values.append(1 if value else 0)
        elif key in {"allowed_origins"}:
            values.append(json.dumps(value or []))
        elif key in {"widget_config", "limits"}:
            values.append(json.dumps(value or {}))
        else:
            values.append(value)
    if fields:
        fields.append("updated_at = ?")
        values.extend([time.time(), chat_id])
        with _cursor() as cur:
            cur.execute(f"UPDATE embed_chats SET {', '.join(fields)} WHERE id = ?", values)
    return get_embed_chat(chat_id)


def rotate_embed_chat_key(chat_id: int, *, public_key_hash: str,
                          public_key_prefix: str) -> dict | None:
    now = time.time()
    with _cursor() as cur:
        cur.execute(
            "UPDATE embed_chats SET public_key_hash = ?, public_key_prefix = ?, "
            "key_rotated_at = ?, updated_at = ? WHERE id = ?",
            (public_key_hash, public_key_prefix, now, now, chat_id),
        )
    return get_embed_chat(chat_id)


def delete_embed_chat(chat_id: int) -> bool:
    with _cursor() as cur:
        cur.execute("DELETE FROM embed_chats WHERE id = ?", (chat_id,))
        return cur.rowcount > 0


def _row_to_embed_transcript(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["sources"] = _json_or_empty_list(d.get("sources"))
    d["usage"] = _json_or_empty_object(d.get("usage"))
    return d


def add_embed_chat_transcript(*, chat: dict, connection: dict | None,
                              origin: str | None = None,
                              session_id: str | None = None,
                              status: str,
                              user_message: str | None = None,
                              assistant_response: str | None = None,
                              error: str | None = None,
                              sources: list[dict] | None = None,
                              usage: dict | None = None,
                              max_rows: int | None = None,
                              max_storage_bytes: int | None = None) -> dict:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO embed_chat_transcripts(chat_id, chat_name, connection_id, connection_name, "
            "origin, session_id, status, user_message, assistant_response, error, sources, usage, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                chat.get("id"),
                chat.get("name"),
                connection.get("id") if connection else chat.get("connection_id"),
                connection.get("name") if connection else chat.get("connection_name"),
                _redact_event_text(origin, 300),
                _redact_event_text(session_id, 160),
                status,
                _redact_event_text(user_message, 10_000),
                _redact_event_text(assistant_response, 10_000),
                _redact_event_text(error, 1000),
                json.dumps(sources or []),
                json.dumps(usage or {}),
                time.time(),
            ),
        )
        row_id = cur.lastrowid
        _prune_embed_transcripts(cur, int(chat.get("id")), max_rows=max_rows, max_storage_bytes=max_storage_bytes)
        row = cur.execute("SELECT * FROM embed_chat_transcripts WHERE id = ?", (row_id,)).fetchone()
    return _row_to_embed_transcript(row) if row else {}


def _prune_embed_transcripts(cur: sqlite3.Cursor, chat_id: int,
                             max_rows: int | None = None,
                             max_storage_bytes: int | None = None) -> None:
    if max_rows is not None:
        safe_rows = max(1, int(max_rows))
        cur.execute(
            """
            DELETE FROM embed_chat_transcripts
            WHERE chat_id = ?
              AND id NOT IN (
                SELECT id FROM embed_chat_transcripts
                WHERE chat_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT ?
              )
            """,
            (chat_id, chat_id, safe_rows),
        )
    if max_storage_bytes is not None:
        safe_bytes = max(1024, int(max_storage_bytes))
        rows = cur.execute(
            """
            SELECT id,
                   length(coalesce(user_message, '')) +
                   length(coalesce(assistant_response, '')) +
                   length(coalesce(error, '')) +
                   length(coalesce(sources, '')) +
                   length(coalesce(usage, '')) AS approx_bytes
            FROM embed_chat_transcripts
            WHERE chat_id = ?
            ORDER BY created_at DESC, id DESC
            """,
            (chat_id,),
        ).fetchall()
        total = 0
        delete_ids: list[int] = []
        for index, row in enumerate(rows):
            total += int(row["approx_bytes"] or 0)
            if index > 0 and total > safe_bytes:
                delete_ids.append(int(row["id"]))
        if delete_ids:
            placeholders = ",".join("?" for _ in delete_ids)
            cur.execute(f"DELETE FROM embed_chat_transcripts WHERE id IN ({placeholders})", delete_ids)


def list_embed_chat_transcripts(chat_id: int, limit: int = 25) -> list[dict]:
    safe_limit = max(1, min(100, int(limit)))
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT * FROM embed_chat_transcripts WHERE chat_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
            (chat_id, safe_limit),
        ).fetchall()
    return [_row_to_embed_transcript(row) for row in rows]


def count_embed_chat_transcripts(chat_id: int) -> int:
    with _cursor() as cur:
        row = cur.execute("SELECT count(*) FROM embed_chat_transcripts WHERE chat_id = ?", (chat_id,)).fetchone()
    return int(row[0]) if row else 0


def delete_embed_chat_transcripts(chat_id: int) -> int:
    with _cursor() as cur:
        cur.execute("DELETE FROM embed_chat_transcripts WHERE chat_id = ?", (chat_id,))
        return cur.rowcount


# --- remote AI Directive nodes ---------------------------------------------

def _row_to_remote_node(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["enabled"] = bool(d["enabled"])
    return d


def list_remote_nodes() -> list[dict]:
    with _cursor() as cur:
        rows = cur.execute("SELECT * FROM remote_nodes ORDER BY name COLLATE NOCASE").fetchall()
    return [_row_to_remote_node(r) for r in rows]


def get_remote_node(node_id: int) -> dict | None:
    with _cursor() as cur:
        row = cur.execute("SELECT * FROM remote_nodes WHERE id = ?", (node_id,)).fetchone()
    return _row_to_remote_node(row) if row else None


def get_remote_node_by_slug(slug: str) -> dict | None:
    with _cursor() as cur:
        row = cur.execute("SELECT * FROM remote_nodes WHERE slug = ?", (slug,)).fetchone()
    return _row_to_remote_node(row) if row else None


def create_remote_node(*, name: str, slug: str, base_url: str,
                       token_ciphertext: str, enabled: bool = True,
                       timeout_seconds: float = 120,
                       max_request_bytes: int = 1_048_576) -> dict:
    now = time.time()
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO remote_nodes(slug, name, base_url, token_ciphertext, enabled, timeout_seconds, max_request_bytes, created_at, updated_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (slug, name, base_url, token_ciphertext, 1 if enabled else 0, timeout_seconds, max_request_bytes, now, now),
        )
        node_id = cur.lastrowid
    return get_remote_node(node_id)


def update_remote_node(node_id: int, **updates) -> dict | None:
    allowed = {"name", "slug", "base_url", "token_ciphertext", "enabled", "timeout_seconds", "max_request_bytes"}
    fields: list[str] = []
    values: list[object] = []
    for key, value in updates.items():
        if key not in allowed or value is None:
            continue
        fields.append(f"{key} = ?")
        values.append(1 if key == "enabled" and value else 0 if key == "enabled" else value)
    if fields:
        fields.append("updated_at = ?")
        values.extend([time.time(), node_id])
        with _cursor() as cur:
            cur.execute(f"UPDATE remote_nodes SET {', '.join(fields)} WHERE id = ?", values)
    return get_remote_node(node_id)


def update_remote_node_status(node_id: int, *, status: str | None,
                              error: str | None = None,
                              latency_ms: int | None = None,
                              model_count: int | None = None) -> dict | None:
    with _cursor() as cur:
        cur.execute(
            "UPDATE remote_nodes SET last_status = ?, last_error = ?, "
            "last_checked_at = ?, last_latency_ms = ?, last_model_count = ?, updated_at = ? WHERE id = ?",
            (status, error, time.time(), latency_ms, model_count, time.time(), node_id),
        )
    return get_remote_node(node_id)


def add_remote_node_event(*, node_id: int | None, node_slug: str | None,
                          event: str, status: str, error: str | None = None,
                          latency_ms: int | None = None,
                          model_count: int | None = None) -> dict:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO remote_node_events(node_id, node_slug, event, status, error, latency_ms, model_count, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (node_id, node_slug, event, status, error, latency_ms, model_count, time.time()),
        )
        event_id = cur.lastrowid
        row = cur.execute("SELECT * FROM remote_node_events WHERE id = ?", (event_id,)).fetchone()
    return dict(row)


def list_remote_node_events(limit: int = 50) -> list[dict]:
    safe_limit = max(1, min(200, int(limit)))
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT * FROM remote_node_events ORDER BY created_at DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
    return [dict(r) for r in rows]


# --- MCP tool-call audit ----------------------------------------------------

def add_mcp_tool_call(*, server: str, tool: str, mutates: bool, status: str,
                      error: str | None = None, input_summary: str | None = None,
                      output_summary: str | None = None) -> dict:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO mcp_tool_calls(server, tool, mutates, status, error, input_summary, output_summary, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (server, tool, 1 if mutates else 0, status, error, input_summary, output_summary, time.time()),
        )
        call_id = cur.lastrowid
        row = cur.execute("SELECT * FROM mcp_tool_calls WHERE id = ?", (call_id,)).fetchone()
    out = dict(row)
    out["mutates"] = bool(out["mutates"])
    return out


def list_mcp_tool_calls(limit: int = 50) -> list[dict]:
    safe_limit = max(1, min(200, int(limit)))
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT * FROM mcp_tool_calls ORDER BY created_at DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
    out = []
    for row in rows:
        d = dict(row)
        d["mutates"] = bool(d["mutates"])
        out.append(d)
    return out


def delete_remote_node(node_id: int) -> bool:
    with _cursor() as cur:
        cur.execute("DELETE FROM remote_nodes WHERE id = ?", (node_id,))
        return cur.rowcount > 0


# --- conversations ----------------------------------------------------------

def create_conversation(title: str = "New chat", model_id: str | None = None,
                        kind: str = "chat") -> dict:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO conversations(title, model_id, kind, created_at) VALUES(?, ?, ?, ?)",
            (title, model_id, kind, time.time()),
        )
        cid = cur.lastrowid
    return get_conversation(cid)


def list_conversations(kind: str | None = None) -> list[dict]:
    with _cursor() as cur:
        if kind is not None:
            rows = cur.execute(
                "SELECT * FROM conversations WHERE kind = ? ORDER BY created_at DESC", (kind,)
            ).fetchall()
            return [dict(r) for r in rows]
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
    out["messages"] = [_hydrate_message(dict(m)) for m in msgs]
    return out


def _hydrate_message(m: dict) -> dict:
    """Turn stored message metadata into ready-to-render frontend fields."""
    raw = m.pop("meta", None)
    if raw:
        try:
            meta = json.loads(raw)
        except Exception:
            meta = None
        if meta and meta.get("attachments"):
            m["attachments"] = [
                {
                    **a,
                    **({"url": f"/api/chat/attachments/{a.get('id')}/content"} if a.get("kind") == "image" else {}),
                }
                for a in meta.get("attachments", [])
            ]
        if meta and meta.get("pattern") == "council":
            m["council"] = {
                "phase": "done",
                "persisted": True,
                "memberOrder": meta.get("memberOrder", []),
                "judgeId": meta.get("judgeId"),
                "members": {
                    mid: {"text": txt, "status": "done"}
                    for mid, txt in (meta.get("members") or {}).items()
                },
                "judge": {"text": m.get("content", ""), "status": "done"},
            }
        if meta and meta.get("sources"):
            m["sources"] = meta["sources"]      # grounding sources reload with the turn
        if meta and meta.get("tool_calls"):
            m["tool_calls"] = meta["tool_calls"]
        if meta and meta.get("usage"):
            m["usage"] = meta["usage"]
        if meta and meta.get("status") == "running":
            m["pending"] = True
    return m


def _attachment_ids_from_meta(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        meta = json.loads(raw)
    except Exception:
        return []
    return [
        a["id"] for a in meta.get("attachments", [])
        if isinstance(a, dict) and isinstance(a.get("id"), str)
    ]


def conversation_attachment_ids(cid: int) -> list[str]:
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT meta FROM messages WHERE conversation_id = ? AND meta IS NOT NULL", (cid,)
        ).fetchall()
    return sorted({aid for r in rows for aid in _attachment_ids_from_meta(r["meta"])})


def all_attachment_ids() -> set[str]:
    with _cursor() as cur:
        rows = cur.execute("SELECT meta FROM messages WHERE meta IS NOT NULL").fetchall()
    return {aid for r in rows for aid in _attachment_ids_from_meta(r["meta"])}


def delete_conversation(cid: int) -> None:
    with _cursor() as cur:
        # Messages cascade via FK; the FTS twin needs explicit cleanup.
        cur.execute("DELETE FROM messages_fts WHERE rowid IN "
                    "(SELECT id FROM messages WHERE conversation_id = ?)", (cid,))
        cur.execute("DELETE FROM conversations WHERE id = ?", (cid,))


def search_conversations(query: str, kind: str | None = None, limit: int = 20) -> list[dict]:
    """Full-text search across chat history, best-matching conversations first.

    Returns one row per conversation with an FTS-highlighted `snippet` from its
    best-ranked message. Empty/no-term queries return []."""
    terms = re.findall(r"[\w-]+", query.lower())
    if not terms:
        return []
    match = " OR ".join('"' + t.replace('"', "") + '"' for t in terms[:12])
    with _cursor() as cur:
        try:
            # bm25() is only valid in the FTS query itself, so rank per message
            # in a subquery, then keep each conversation's best-ranked hit
            # (MIN + bare columns picks that row's snippet/message id).
            rows = cur.execute(
                "SELECT ranked.conversation_id, c.title, c.kind, c.created_at, "
                "ranked.message_id, ranked.snippet, MIN(ranked.rank) AS rank "
                "FROM (SELECT m.conversation_id, m.id AS message_id, "
                "  snippet(messages_fts, 0, '[', ']', '…', 12) AS snippet, "
                "  bm25(messages_fts) AS rank "
                "  FROM messages_fts JOIN messages m ON m.id = messages_fts.rowid "
                "  WHERE messages_fts MATCH ? ORDER BY rank LIMIT 200) AS ranked "
                "JOIN conversations c ON c.id = ranked.conversation_id "
                + ("WHERE c.kind = ? " if kind else "") +
                "GROUP BY ranked.conversation_id ORDER BY rank LIMIT ?",
                (match, kind, limit) if kind else (match, limit),
            ).fetchall()
        except sqlite3.Error:
            return []
    return [dict(r) for r in rows]


def update_conversation_settings(cid: int, *, system_prompt: str | None = ...,
                                 temperature: float | None = ...) -> dict | None:
    """Set/clear the per-conversation system prompt and sampling temperature.

    Pass None to clear a field; leave the default (Ellipsis) to keep it."""
    updates: list[str] = []
    values: list[object] = []
    if system_prompt is not ...:
        updates.append("system_prompt = ?")
        values.append(system_prompt)
    if temperature is not ...:
        updates.append("temperature = ?")
        values.append(temperature)
    if not updates:
        return get_conversation(cid)
    with _cursor() as cur:
        values.append(cid)
        cur.execute(f"UPDATE conversations SET {', '.join(updates)} WHERE id = ?", values)
    return get_conversation(cid)


def rename_conversation(cid: int, title: str) -> None:
    with _cursor() as cur:
        cur.execute("UPDATE conversations SET title = ? WHERE id = ?", (title, cid))


def set_conversation_model(cid: int, model_id: str) -> None:
    with _cursor() as cur:
        cur.execute("UPDATE conversations SET model_id = ? WHERE id = ?", (model_id, cid))


# --- messages ---------------------------------------------------------------

def add_message(cid: int, role: str, content: str, model_id: str | None = None,
               meta: str | None = None) -> dict:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO messages(conversation_id, role, content, model_id, meta, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (cid, role, content, model_id, meta, time.time()),
        )
        mid = cur.lastrowid
        cur.execute("INSERT INTO messages_fts(rowid, content) VALUES(?, ?)", (mid, content))
        row = cur.execute("SELECT * FROM messages WHERE id = ?", (mid,)).fetchone()
    return dict(row)


def delete_message(mid: int) -> None:
    with _cursor() as cur:
        cur.execute("DELETE FROM messages_fts WHERE rowid = ?", (mid,))
        cur.execute("DELETE FROM messages WHERE id = ?", (mid,))


def update_message(mid: int, *, content: str | None = None,
                   model_id: str | None = None, meta: str | None = None) -> dict | None:
    updates: list[str] = []
    values: list[object] = []
    if content is not None:
        updates.append("content = ?")
        values.append(content)
    if model_id is not None:
        updates.append("model_id = ?")
        values.append(model_id)
    if meta is not None:
        updates.append("meta = ?")
        values.append(meta)
    if not updates:
        return None
    with _cursor() as cur:
        values.append(mid)
        cur.execute(f"UPDATE messages SET {', '.join(updates)} WHERE id = ?", values)
        if content is not None:
            cur.execute("DELETE FROM messages_fts WHERE rowid = ?", (mid,))
            cur.execute("INSERT INTO messages_fts(rowid, content) VALUES(?, ?)", (mid, content))
        row = cur.execute("SELECT * FROM messages WHERE id = ?", (mid,)).fetchone()
    return dict(row) if row is not None else None


def get_messages(cid: int) -> list[dict]:
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY id",
            (cid,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_messages_with_ids(cid: int) -> list[dict]:
    """Messages including their ids — needed to track the rolling-summary boundary."""
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT id, role, content FROM messages WHERE conversation_id = ? ORDER BY id",
            (cid,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_summary(cid: int) -> tuple[str | None, int]:
    with _cursor() as cur:
        row = cur.execute(
            "SELECT summary, summary_through FROM conversations WHERE id = ?", (cid,)
        ).fetchone()
    if row is None:
        return None, 0
    return row["summary"], row["summary_through"] or 0


def set_summary(cid: int, summary: str, through_id: int) -> None:
    with _cursor() as cur:
        cur.execute(
            "UPDATE conversations SET summary = ?, summary_through = ? WHERE id = ?",
            (summary, through_id, cid),
        )


# --- workflows --------------------------------------------------------------

def _row_to_step(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["config"] = json.loads(d.get("config") or "{}")
    d["input_schema"] = json.loads(d["input_schema"]) if d.get("input_schema") else None
    d["output_schema"] = json.loads(d["output_schema"]) if d.get("output_schema") else None
    return d


def create_workflow(name: str = "New workflow", schedule: str | None = None) -> dict:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO workflows(name, schedule, created_at) VALUES(?, ?, ?)",
            (name, schedule, time.time()),
        )
        wid = cur.lastrowid
    return get_workflow(wid)


def list_workflows() -> list[dict]:
    with _cursor() as cur:
        rows = cur.execute("SELECT * FROM workflows ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]


def get_workflow(wid: int) -> dict | None:
    with _cursor() as cur:
        wf = cur.execute("SELECT * FROM workflows WHERE id = ?", (wid,)).fetchone()
        if wf is None:
            return None
        steps = cur.execute(
            "SELECT * FROM workflow_steps WHERE workflow_id = ? ORDER BY position", (wid,)
        ).fetchall()
    out = dict(wf)
    out["steps"] = [_row_to_step(s) for s in steps]
    return out


def update_workflow(wid: int, name: str, schedule: str | None) -> None:
    with _cursor() as cur:
        cur.execute("UPDATE workflows SET name = ?, schedule = ? WHERE id = ?", (name, schedule, wid))


def delete_workflow(wid: int) -> None:
    with _cursor() as cur:
        cur.execute("DELETE FROM workflows WHERE id = ?", (wid,))


def set_steps(wid: int, steps: list[dict]) -> None:
    """Replace all steps for a workflow (simplest editing model)."""
    with _cursor() as cur:
        cur.execute("DELETE FROM workflow_steps WHERE workflow_id = ?", (wid,))
        for i, s in enumerate(steps):
            cur.execute(
                "INSERT INTO workflow_steps(workflow_id, position, type, label, config, input_schema, output_schema) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)",
                (
                    wid, i, s["type"], s.get("label"),
                    json.dumps(s.get("config") or {}),
                    json.dumps(s["input_schema"]) if s.get("input_schema") else None,
                    json.dumps(s["output_schema"]) if s.get("output_schema") else None,
                ),
            )


# --- workflow runs ----------------------------------------------------------

def start_run(wid: int) -> int:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO workflow_runs(workflow_id, status, started_at) VALUES(?, 'running', ?)",
            (wid, time.time()),
        )
        return cur.lastrowid


def update_run_log(run_id: int, log: list[dict]) -> None:
    """Write progress mid-run so the UI can watch steps complete."""
    with _cursor() as cur:
        cur.execute("UPDATE workflow_runs SET log = ? WHERE id = ?", (json.dumps(log), run_id))


def finish_run(run_id: int, status: str, log: list[dict], error: str | None = None) -> None:
    with _cursor() as cur:
        cur.execute(
            "UPDATE workflow_runs SET status = ?, log = ?, error = ?, finished_at = ? WHERE id = ?",
            (status, json.dumps(log), error, time.time(), run_id),
        )


def _usage_from_log(log: list[dict]) -> dict | None:
    return usage.rollup([entry.get("usage") for entry in log if isinstance(entry, dict) and entry.get("usage")])


def list_runs(wid: int, limit: int = 20) -> list[dict]:
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT id, status, error, started_at, finished_at, log FROM workflow_runs "
            "WHERE workflow_id = ? ORDER BY id DESC LIMIT ?", (wid, limit),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        log = json.loads(d.pop("log")) if d.get("log") else []
        run_usage = _usage_from_log(log)
        if run_usage:
            d["usage"] = run_usage
        out.append(d)
    return out


def delete_run(run_id: int) -> None:
    with _cursor() as cur:
        cur.execute("DELETE FROM workflow_runs WHERE id = ?", (run_id,))


def get_run(run_id: int) -> dict | None:
    with _cursor() as cur:
        row = cur.execute("SELECT * FROM workflow_runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["log"] = json.loads(d["log"]) if d.get("log") else []
    run_usage = _usage_from_log(d["log"])
    if run_usage:
        d["usage"] = run_usage
    return d


# --- agent sessions ---------------------------------------------------------

def start_agent_session(goal: str, model_id: str, mode: str, workspace: str | None = None) -> int:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO agent_sessions(goal, model_id, mode, workspace, status, started_at) "
            "VALUES(?, ?, ?, ?, 'running', ?)",
            (goal, model_id, mode, workspace, time.time()),
        )
        return cur.lastrowid


def set_agent_workspace(sid: int, workspace: str) -> None:
    with _cursor() as cur:
        cur.execute("UPDATE agent_sessions SET workspace = ? WHERE id = ?", (workspace, sid))


def update_agent_session(sid: int, *, status: str | None = None, steps: list[dict] | None = None) -> None:
    """Write progress mid-run so the UI can watch the agent's steps live."""
    sets, vals = [], []
    if status is not None:
        sets.append("status = ?"); vals.append(status)
    if steps is not None:
        sets.append("steps = ?"); vals.append(json.dumps(steps, default=str))
    if not sets:
        return
    vals.append(sid)
    with _cursor() as cur:
        cur.execute(f"UPDATE agent_sessions SET {', '.join(sets)} WHERE id = ?", vals)


def finish_agent_session(sid: int, status: str, steps: list[dict],
                         answer: str | None = None, error: str | None = None) -> None:
    with _cursor() as cur:
        cur.execute(
            "UPDATE agent_sessions SET status = ?, steps = ?, answer = ?, error = ?, finished_at = ? "
            "WHERE id = ?",
            (status, json.dumps(steps, default=str), answer, error, time.time(), sid),
        )


def list_agent_sessions(limit: int = 30) -> list[dict]:
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT id, goal, model_id, mode, status, error, started_at, finished_at, steps "
            "FROM agent_sessions ORDER BY id DESC LIMIT ?", (limit,),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        steps = json.loads(d.pop("steps")) if d.get("steps") else []
        session_usage = _usage_from_log(steps)
        if session_usage:
            d["usage"] = session_usage
        out.append(d)
    return out


def get_agent_session(sid: int) -> dict | None:
    with _cursor() as cur:
        row = cur.execute("SELECT * FROM agent_sessions WHERE id = ?", (sid,)).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["steps"] = json.loads(d["steps"]) if d.get("steps") else []
    session_usage = _usage_from_log(d["steps"])
    if session_usage:
        d["usage"] = session_usage
    return d


def delete_agent_session(sid: int) -> None:
    with _cursor() as cur:
        cur.execute("DELETE FROM agent_sessions WHERE id = ?", (sid,))


# --- reusable schemas -------------------------------------------------------

def list_schemas() -> list[dict]:
    with _cursor() as cur:
        rows = cur.execute("SELECT * FROM schemas ORDER BY name").fetchall()
    return [{"id": r["id"], "name": r["name"], "schema": json.loads(r["schema"])} for r in rows]


def create_schema(name: str, schema: dict) -> dict:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO schemas(name, schema, created_at) VALUES(?, ?, ?)",
            (name, json.dumps(schema), time.time()),
        )
        sid = cur.lastrowid
    return {"id": sid, "name": name, "schema": schema}


def delete_schema(sid: int) -> None:
    with _cursor() as cur:
        cur.execute("DELETE FROM schemas WHERE id = ?", (sid,))


# --- voice bank (TTS designed/cloned voices) --------------------------------

def _voice_row(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["sensitive"] = bool(d.get("sensitive"))
    return d


def list_tts_voices() -> list[dict]:
    with _cursor() as cur:
        rows = cur.execute("SELECT * FROM tts_voices ORDER BY created_at DESC").fetchall()
    return [_voice_row(r) for r in rows]


def get_tts_voice(vid: int) -> dict | None:
    with _cursor() as cur:
        row = cur.execute("SELECT * FROM tts_voices WHERE id = ?", (vid,)).fetchone()
    return _voice_row(row) if row else None


def create_tts_voice(name: str, kind: str, *, instruct: str | None = None,
                     model: str | None = None, seed: int | None = None,
                     asset_path: str | None = None, sensitive: bool = False) -> dict:
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO tts_voices(name, kind, instruct, model, seed, asset_path, sensitive, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (name, kind, instruct, model, seed, asset_path, int(sensitive), time.time()),
        )
        vid = cur.lastrowid
    return get_tts_voice(vid)


def delete_tts_voice(vid: int) -> None:
    with _cursor() as cur:
        cur.execute("DELETE FROM tts_voices WHERE id = ?", (vid,))


# --- RAG documents + chunks -------------------------------------------------

def _normalize_tag_name(name: str) -> str:
    return " ".join(str(name).strip().lower().split())[:80]


def _tag_names(names: list[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in names or []:
        name = _normalize_tag_name(raw)
        if name and name not in seen:
            out.append(name)
            seen.add(name)
    return out


def _ensure_tag(cur: sqlite3.Cursor, name: str) -> int:
    cur.execute("INSERT OR IGNORE INTO rag_tags(name, created_at) VALUES(?, ?)", (name, time.time()))
    row = cur.execute("SELECT id FROM rag_tags WHERE name = ?", (name,)).fetchone()
    return int(row["id"])


def _delete_orphan_rag_tags(cur: sqlite3.Cursor) -> None:
    cur.execute(
        "DELETE FROM rag_tags WHERE id NOT IN (SELECT DISTINCT tag_id FROM rag_document_tags)"
    )


_RAG_VEC_DIMS_KEY = "rag_vec_dims"


def _ensure_rag_vec(cur: sqlite3.Cursor, dims: int) -> bool:
    """Create/recreate the vec0 KNN table for `dims`, repopulating from stored
    JSON vectors on dimension change (model switch). False when vec is off."""
    if not rag_vec_available() or dims <= 0:
        return False
    row = cur.execute("SELECT value FROM settings WHERE key = ?", (_RAG_VEC_DIMS_KEY,)).fetchone()
    current = int(row["value"]) if row and str(row["value"]).isdigit() else 0
    exists = cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'rag_vec'"
    ).fetchone() is not None
    if exists and current == dims:
        return True
    if exists:
        cur.execute("DROP TABLE rag_vec")
    cur.execute(f"CREATE VIRTUAL TABLE rag_vec USING vec0(embedding float[{dims}] distance_metric=cosine)")
    cur.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", (_RAG_VEC_DIMS_KEY, str(dims)))
    rows = cur.execute("SELECT id, embedding, dims FROM rag_chunks").fetchall()
    for r in rows:
        if int(r["dims"]) == dims:
            cur.execute("INSERT INTO rag_vec(rowid, embedding) VALUES (?, ?)", (r["id"], r["embedding"]))
    return True


def _vec_upsert(cur: sqlite3.Cursor, chunk_id: int, embedding_json: str, dims: int) -> None:
    if not _ensure_rag_vec(cur, dims):
        return
    cur.execute("DELETE FROM rag_vec WHERE rowid = ?", (chunk_id,))
    cur.execute("INSERT INTO rag_vec(rowid, embedding) VALUES (?, ?)", (chunk_id, embedding_json))


def rag_chunk_count() -> int:
    with _cursor() as cur:
        return int(cur.execute("SELECT COUNT(*) FROM rag_chunks").fetchone()[0])


def rag_candidate_ids(qvec: list[float] | None, terms: list[str], limit: int = 80) -> set[int]:
    """Candidate chunk ids from the vec KNN and FTS5 BM25 indexes (union).

    Used to bound scoring work on large corpora; the hybrid scorer then ranks
    only these. Either index may be unavailable — callers treat an empty result
    as "fall back to the full scan"."""
    ids: set[int] = set()
    with _cursor() as cur:
        if qvec is not None and rag_vec_available():
            try:
                rows = cur.execute(
                    "SELECT rowid FROM rag_vec WHERE embedding MATCH ? AND k = ?",
                    (json.dumps(qvec), limit),
                ).fetchall()
                ids.update(int(r["rowid"]) for r in rows)
            except sqlite3.Error:
                pass
        if terms:
            match = " OR ".join('"' + t.replace('"', '') + '"' for t in terms[:12])
            try:
                rows = cur.execute(
                    "SELECT rowid FROM rag_fts WHERE rag_fts MATCH ? ORDER BY bm25(rag_fts) LIMIT ?",
                    (match, limit),
                ).fetchall()
                ids.update(int(r["rowid"]) for r in rows)
            except sqlite3.Error:
                pass
    return ids


def rag_chunks_by_ids(ids: set[int], tags: list[str] | None = None) -> list[dict]:
    """Load specific chunks (with doc metadata), optionally tag-scoped."""
    if not ids:
        return []
    names = _tag_names(tags)
    id_list = sorted(ids)
    placeholders = ",".join("?" for _ in id_list)
    with _cursor() as cur:
        if names:
            tag_placeholders = ",".join("?" for _ in names)
            rows = cur.execute(
                "SELECT c.id, c.doc_id, c.ordinal, c.text, c.context, c.embedding, d.title, d.source, d.embedding_scheme "
                "FROM rag_chunks c JOIN rag_documents d ON d.id = c.doc_id "
                "JOIN rag_document_tags dt ON dt.doc_id = d.id "
                "JOIN rag_tags t ON t.id = dt.tag_id "
                f"WHERE c.id IN ({placeholders}) AND t.name IN ({tag_placeholders}) "
                "GROUP BY c.id",
                (*id_list, *names),
            ).fetchall()
        else:
            rows = cur.execute(
                "SELECT c.id, c.doc_id, c.ordinal, c.text, c.context, c.embedding, d.title, d.source, d.embedding_scheme "
                f"FROM rag_chunks c JOIN rag_documents d ON d.id = c.doc_id WHERE c.id IN ({placeholders})",
                id_list,
            ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["embedding"] = json.loads(d["embedding"])
        out.append(d)
    return out


def create_rag_document(title: str, source: str | None, chunks: list[tuple[str, list[float]]],
                        tags: list[str] | None = None, embedding_scheme: str = "",
                        contexts: list[str | None] | None = None) -> dict:
    """Insert a document and its (text, embedding) chunks in one transaction.

    `contexts` (optional, parallel to chunks) stores model-generated situating
    context per chunk; it is lexically indexed with the chunk but the original
    text stays what users see. Returns ingestion observability counts.
    """
    dims = len(chunks[0][1]) if chunks else 0
    contexts = contexts or [None] * len(chunks)
    with _cursor() as cur:
        cur.execute("INSERT INTO rag_documents(title, source, embedding_scheme, created_at) VALUES(?, ?, ?, ?)",
                    (title, source, embedding_scheme, time.time()))
        doc_id = cur.lastrowid
        for i, (text, vec) in enumerate(chunks):
            context = (contexts[i] or "").strip() or None
            cur.execute(
                "INSERT INTO rag_chunks(doc_id, ordinal, text, context, embedding, dims) VALUES(?, ?, ?, ?, ?, ?)",
                (doc_id, i, text, context, json.dumps(vec), len(vec)),
            )
            chunk_id = cur.lastrowid
            fts_text = f"{context}\n{text}" if context else text
            cur.execute("INSERT INTO rag_fts(rowid, text, title, source) VALUES(?, ?, ?, ?)",
                        (chunk_id, fts_text, title, source or ""))
            _vec_upsert(cur, chunk_id, json.dumps(vec), len(vec))
        for tag in _tag_names(tags):
            tag_id = _ensure_tag(cur, tag)
            cur.execute("INSERT OR IGNORE INTO rag_document_tags(doc_id, tag_id) VALUES(?, ?)", (doc_id, tag_id))
    return {"id": doc_id, "chunks": len(chunks), "dims": dims, "tags": _tag_names(tags)}


def list_rag_tags() -> list[dict]:
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT t.id, t.name, COUNT(dt.doc_id) AS documents "
            "FROM rag_tags t LEFT JOIN rag_document_tags dt ON dt.tag_id = t.id "
            "GROUP BY t.id ORDER BY t.name"
        ).fetchall()
    return [dict(r) for r in rows]


def set_rag_document_tags(doc_id: int, tags: list[str]) -> list[str]:
    names = _tag_names(tags)
    with _cursor() as cur:
        exists = cur.execute("SELECT id FROM rag_documents WHERE id = ?", (doc_id,)).fetchone()
        if not exists:
            raise KeyError(doc_id)
        cur.execute("DELETE FROM rag_document_tags WHERE doc_id = ?", (doc_id,))
        for name in names:
            tag_id = _ensure_tag(cur, name)
            cur.execute("INSERT OR IGNORE INTO rag_document_tags(doc_id, tag_id) VALUES(?, ?)", (doc_id, tag_id))
        _delete_orphan_rag_tags(cur)
    return names


def list_rag_documents() -> list[dict]:
    """Documents with their chunk counts (ingestion observability)."""
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT d.id, d.title, d.source, d.created_at, d.embedding_scheme, "
            "COUNT(c.id) AS chunks, COALESCE(MAX(c.dims), 0) AS dims "
            "FROM rag_documents d LEFT JOIN rag_chunks c ON c.doc_id = d.id "
            "GROUP BY d.id ORDER BY d.id DESC"
        ).fetchall()
        tag_rows = cur.execute(
            "SELECT dt.doc_id, t.name FROM rag_document_tags dt "
            "JOIN rag_tags t ON t.id = dt.tag_id ORDER BY t.name"
        ).fetchall()
    tags_by_doc: dict[int, list[str]] = {}
    for row in tag_rows:
        tags_by_doc.setdefault(row["doc_id"], []).append(row["name"])
    out = []
    for r in rows:
        d = dict(r)
        d["tags"] = tags_by_doc.get(d["id"], [])
        out.append(d)
    return out


def all_rag_chunks(tags: list[str] | None = None) -> list[dict]:
    """Every chunk with its embedding, for in-Python cosine KNN."""
    names = _tag_names(tags)
    with _cursor() as cur:
        if names:
            placeholders = ",".join("?" for _ in names)
            rows = cur.execute(
                "SELECT c.id, c.doc_id, c.ordinal, c.text, c.context, c.embedding, d.title, d.source, d.embedding_scheme "
                "FROM rag_chunks c JOIN rag_documents d ON d.id = c.doc_id "
                "JOIN rag_document_tags dt ON dt.doc_id = d.id "
                "JOIN rag_tags t ON t.id = dt.tag_id "
                f"WHERE t.name IN ({placeholders}) "
                "GROUP BY c.id",
                names,
            ).fetchall()
        else:
            rows = cur.execute(
                "SELECT c.id, c.doc_id, c.ordinal, c.text, c.context, c.embedding, "
                "d.title, d.source, d.embedding_scheme FROM rag_chunks c JOIN rag_documents d ON d.id = c.doc_id"
            ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["embedding"] = json.loads(d["embedding"])
        out.append(d)
    return out


def rag_doc_chunk_texts(doc_id: int) -> list[str]:
    """Embeddable chunk texts of one document in ordinal order (for
    re-embedding). Includes the stored situating context when present, matching
    what was embedded at ingest."""
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT text, context FROM rag_chunks WHERE doc_id = ? ORDER BY ordinal", (doc_id,)
        ).fetchall()
    return [f"{r['context']}\n\n{r['text']}" if r["context"] else r["text"] for r in rows]


def update_rag_doc_embeddings(doc_id: int, vectors: list[list[float]], embedding_scheme: str) -> None:
    """Replace a document's chunk vectors (ordinal order) and its scheme marker."""
    with _cursor() as cur:
        rows = cur.execute(
            "SELECT id FROM rag_chunks WHERE doc_id = ? ORDER BY ordinal", (doc_id,)
        ).fetchall()
        if len(rows) != len(vectors):
            raise ValueError(f"vector count {len(vectors)} != chunk count {len(rows)} for doc {doc_id}")
        for row, vec in zip(rows, vectors):
            cur.execute("UPDATE rag_chunks SET embedding = ?, dims = ? WHERE id = ?",
                        (json.dumps(vec), len(vec), row["id"]))
            _vec_upsert(cur, int(row["id"]), json.dumps(vec), len(vec))
        cur.execute("UPDATE rag_documents SET embedding_scheme = ? WHERE id = ?",
                    (embedding_scheme, doc_id))


def delete_rag_document(doc_id: int) -> None:
    with _cursor() as cur:
        chunk_ids = [r["id"] for r in cur.execute(
            "SELECT id FROM rag_chunks WHERE doc_id = ?", (doc_id,)).fetchall()]
        if chunk_ids:
            placeholders = ",".join("?" for _ in chunk_ids)
            cur.execute(f"DELETE FROM rag_fts WHERE rowid IN ({placeholders})", chunk_ids)
            if rag_vec_available():
                try:
                    cur.execute(f"DELETE FROM rag_vec WHERE rowid IN ({placeholders})", chunk_ids)
                except sqlite3.Error:
                    pass
        cur.execute("DELETE FROM rag_chunks WHERE doc_id = ?", (doc_id,))
        cur.execute("DELETE FROM rag_document_tags WHERE doc_id = ?", (doc_id,))
        cur.execute("DELETE FROM rag_documents WHERE id = ?", (doc_id,))
        _delete_orphan_rag_tags(cur)
