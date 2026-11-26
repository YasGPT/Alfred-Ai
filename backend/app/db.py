"""SQLite persistence for chat history and memories.

Uses only the Python standard library — no new dependencies.
Single-user local backend: one database file, no auth tables.
"""
import os
import sqlite3
from datetime import datetime, timezone

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "alfred.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_session
    ON chat_messages (session_id, id);

CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL DEFAULT 'general',
    fact_text TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(SCHEMA)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------- chat ----------

def save_message(session_id: str, role: str, content: str) -> int:
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO chat_messages (session_id, role, content, created_at)"
            " VALUES (?, ?, ?, ?)",
            (session_id, role, content, _now()))
        return cur.lastrowid


def get_history(session_id: str, limit: int = 24) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT role, content FROM chat_messages"
            " WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit)).fetchall()
    return [{"role": r["role"], "content": r["content"]}
            for r in reversed(rows)]


def clear_session(session_id: str) -> int:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM chat_messages WHERE session_id = ?", (session_id,))
        return cur.rowcount


# ---------- memory ----------

def add_memory(category: str, fact_text: str) -> int:
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO memories (category, fact_text, created_at)"
            " VALUES (?, ?, ?)",
            (category or "general", fact_text, _now()))
        return cur.lastrowid


def list_memories(limit: int = 100) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, category, fact_text, created_at FROM memories"
            " ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def delete_memory(memory_id: int) -> bool:
    with _connect() as conn:
        cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        return cur.rowcount > 0
