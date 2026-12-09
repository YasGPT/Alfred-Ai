"""SQLite persistence for chat history, pending action state, and tiered memories.

Uses only the Python standard library — no new dependencies.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
from typing import Any

# Ensure repo root is importable for shared intelligence helpers.
_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import intelligence  # noqa: E402

DB_PATH = os.getenv("ALFRED_DB_PATH") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "alfred.db",
)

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
    tier TEXT NOT NULL DEFAULT 'general',
    fact_text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS session_state (
    session_id TEXT PRIMARY KEY,
    pending_action TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_sessions (
    session_id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT 'New chat',
    pinned INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'auto',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_profile (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _derive_session_title(text: str | None) -> str:
    cleaned = " ".join((text or "").split()).strip()
    if not cleaned:
        return "New chat"
    if len(cleaned) <= 52:
        return cleaned
    cut = cleaned[:49].rsplit(" ", 1)[0].strip()
    return f"{cut or cleaned[:49]}..."


def init_db() -> None:
    parent = os.path.dirname(os.path.abspath(DB_PATH))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with _connect() as conn:
        conn.executescript(SCHEMA)
        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(memories)").fetchall()
        }
        if "tier" not in cols:
            conn.execute("ALTER TABLE memories ADD COLUMN tier TEXT NOT NULL DEFAULT 'general'")
        if "updated_at" not in cols:
            conn.execute("ALTER TABLE memories ADD COLUMN updated_at TEXT")

        # Backfill chat_sessions for any legacy chat_messages rows
        missing_sessions = conn.execute(
            "SELECT session_id, MIN(created_at) AS first_ts, MAX(created_at) AS last_ts"
            " FROM chat_messages"
            " WHERE session_id NOT IN (SELECT session_id FROM chat_sessions)"
            " GROUP BY session_id"
        ).fetchall()
        for row in missing_sessions:
            sid = row["session_id"]
            first_user = conn.execute(
                "SELECT content FROM chat_messages"
                " WHERE session_id = ? AND role = 'user' ORDER BY id ASC LIMIT 1",
                (sid,),
            ).fetchone()
            title = _derive_session_title(first_user["content"] if first_user else None)
            now = _now()
            conn.execute(
                "INSERT OR IGNORE INTO chat_sessions"
                " (session_id, title, pinned, mode, created_at, updated_at)"
                " VALUES (?, ?, 0, 'auto', ?, ?)",
                (sid, title, row["first_ts"] or now, row["last_ts"] or now),
            )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------- chat ----------

def save_message(session_id: str, role: str, content: str) -> int:
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO chat_messages (session_id, role, content, created_at)"
            " VALUES (?, ?, ?, ?)",
            (session_id, role, content, _now()),
        )
        return int(cur.lastrowid or 0)


def get_history(session_id: str, limit: int = 24) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT role, content FROM chat_messages"
            " WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
    return [
        {"role": r["role"], "content": r["content"]}
        for r in reversed(rows)
    ]


def get_full_history(session_id: str, limit: int = 100) -> list[dict]:
    """Return chronological persisted messages including timestamps for client restore."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, role, content, created_at FROM chat_messages"
            " WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "role": r["role"],
            "content": r["content"],
            "created_at": r["created_at"],
        }
        for r in reversed(rows)
    ]


def clear_session(session_id: str) -> int:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM chat_messages WHERE session_id = ?", (session_id,)
        )
        conn.execute(
            "DELETE FROM session_state WHERE session_id = ?", (session_id,)
        )
        conn.execute(
            "DELETE FROM chat_sessions WHERE session_id = ?", (session_id,)
        )
        return int(cur.rowcount or 0)


def touch_session(
    session_id: str,
    *,
    title_hint: str | None = None,
    mode: str | None = None,
) -> dict[str, Any]:
    now = _now()
    clean_mode = mode if mode in ("auto", "fast", "deep") else "auto"
    derived = _derive_session_title(title_hint)
    with _connect() as conn:
        row = conn.execute(
            "SELECT session_id, title, pinned, mode, created_at, updated_at"
            " FROM chat_sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if not row:
            conn.execute(
                "INSERT INTO chat_sessions (session_id, title, pinned, mode, created_at, updated_at)"
                " VALUES (?, ?, 0, ?, ?, ?)",
                (session_id, derived, clean_mode, now, now),
            )
            return {
                "session_id": session_id,
                "title": derived,
                "pinned": False,
                "mode": clean_mode,
                "created_at": now,
                "updated_at": now,
            }

        next_title = row["title"]
        if (not next_title or next_title == "New chat") and title_hint:
            next_title = derived
        next_mode = clean_mode if mode in ("auto", "fast", "deep") else row["mode"]
        conn.execute(
            "UPDATE chat_sessions SET title = ?, mode = ?, updated_at = ? WHERE session_id = ?",
            (next_title, next_mode, now, session_id),
        )
        return {
            "session_id": session_id,
            "title": next_title,
            "pinned": bool(row["pinned"]),
            "mode": next_mode,
            "created_at": row["created_at"],
            "updated_at": now,
        }


def list_sessions(query: str = "", limit: int = 60) -> list[dict[str, Any]]:
    clean_q = " ".join((query or "").split()).strip().lower()
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT
                s.session_id,
                s.title,
                s.pinned,
                s.mode,
                s.created_at,
                s.updated_at,
                COUNT(m.id) AS message_count,
                COALESCE(
                    (SELECT content FROM chat_messages m2
                     WHERE m2.session_id = s.session_id
                     ORDER BY m2.id DESC LIMIT 1),
                    ''
                ) AS preview
            FROM chat_sessions s
            LEFT JOIN chat_messages m ON m.session_id = s.session_id
            GROUP BY s.session_id
            ORDER BY s.pinned DESC, s.updated_at DESC
            LIMIT ?
            """,
            (max(1, min(int(limit), 200)),),
        ).fetchall()

        results: list[dict[str, Any]] = []
        for r in rows:
            if clean_q:
                hay = f"{r['title']} {r['preview']}".lower()
                if clean_q not in hay:
                    msg_hit = conn.execute(
                        "SELECT 1 FROM chat_messages"
                        " WHERE session_id = ? AND LOWER(content) LIKE ? LIMIT 1",
                        (r["session_id"], f"%{clean_q}%"),
                    ).fetchone()
                    if not msg_hit:
                        continue
            results.append(
                {
                    "session_id": r["session_id"],
                    "title": r["title"] or "New chat",
                    "pinned": bool(r["pinned"]),
                    "mode": r["mode"] or "auto",
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                    "message_count": int(r["message_count"] or 0),
                    "preview": " ".join(str(r["preview"] or "").split())[:90],
                }
            )
        return results


def update_session(
    session_id: str,
    *,
    title: str | None = None,
    pinned: bool | None = None,
    mode: str | None = None,
) -> dict[str, Any] | None:
    now = _now()
    with _connect() as conn:
        row = conn.execute(
            "SELECT session_id, title, pinned, mode, created_at, updated_at"
            " FROM chat_sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if not row:
            return None
        next_title = (
            " ".join(title.split()).strip()[:80]
            if isinstance(title, str) and title.strip()
            else row["title"]
        )
        next_pinned = int(bool(pinned)) if pinned is not None else int(row["pinned"])
        next_mode = mode if mode in ("auto", "fast", "deep") else row["mode"]
        conn.execute(
            "UPDATE chat_sessions SET title = ?, pinned = ?, mode = ?, updated_at = ?"
            " WHERE session_id = ?",
            (next_title, next_pinned, next_mode, now, session_id),
        )
        return {
            "session_id": session_id,
            "title": next_title,
            "pinned": bool(next_pinned),
            "mode": next_mode,
            "created_at": row["created_at"],
            "updated_at": now,
        }


def rewind_last_turn(session_id: str, expected_user_message: str | None = None) -> int:
    """Remove the latest user turn (and its reply) before regenerating or editing."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, role, content FROM chat_messages"
            " WHERE session_id = ? ORDER BY id DESC LIMIT 12",
            (session_id,),
        ).fetchall()
        if not rows:
            return 0
        target_user_id: int | None = None
        clean_expected = " ".join((expected_user_message or "").split()).strip()
        for r in rows:
            if r["role"] == "user":
                if not clean_expected or " ".join(r["content"].split()).strip() == clean_expected:
                    target_user_id = int(r["id"])
                    break
        if target_user_id is None:
            for r in rows:
                if r["role"] == "user":
                    target_user_id = int(r["id"])
                    break
        if target_user_id is None:
            return 0
        cur = conn.execute(
            "DELETE FROM chat_messages WHERE session_id = ? AND id >= ?",
            (session_id, target_user_id),
        )
        conn.execute("DELETE FROM session_state WHERE session_id = ?", (session_id,))
        return int(cur.rowcount or 0)


def get_pending_action(session_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT pending_action FROM session_state WHERE session_id = ?",
            (session_id,),
        ).fetchone()
    if not row or not row["pending_action"]:
        return None
    try:
        parsed = json.loads(row["pending_action"])
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def set_pending_action(session_id: str, pending_action: dict[str, Any] | None) -> None:
    payload = json.dumps(pending_action) if pending_action else None
    with _connect() as conn:
        if payload is None:
            conn.execute(
                "DELETE FROM session_state WHERE session_id = ?",
                (session_id,),
            )
        else:
            conn.execute(
                "INSERT INTO session_state (session_id, pending_action, updated_at)"
                " VALUES (?, ?, ?)"
                " ON CONFLICT(session_id) DO UPDATE SET"
                " pending_action = excluded.pending_action,"
                " updated_at = excluded.updated_at",
                (session_id, payload, _now()),
            )


# ---------- memory ----------

def add_memory(category: str, fact_text: str) -> int:
    clean_fact = (fact_text or "").strip()
    if not clean_fact:
        raise ValueError("Memory text cannot be empty")
    if intelligence.is_sensitive_fact(clean_fact):
        raise ValueError("Refusing to store sensitive secrets, passwords, OTPs, or API keys in memory")

    clean_cat = (category or "general").strip()[:64] or "general"
    tier = intelligence.classify_memory_tier(clean_cat, clean_fact)
    now = _now()

    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, category, tier, fact_text FROM memories ORDER BY id DESC LIMIT 200"
        ).fetchall()
        existing = [dict(r) for r in rows]
        match_id, reason = intelligence.find_duplicate_or_conflict(
            existing, clean_fact, text_key="fact_text", id_key="id"
        )
        if match_id is not None:
            conn.execute(
                "UPDATE memories SET category = ?, tier = ?, fact_text = ?, updated_at = ? WHERE id = ?",
                (clean_cat, tier, clean_fact, now, int(match_id)),
            )
            return int(match_id)

        cur = conn.execute(
            "INSERT INTO memories (category, tier, fact_text, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (clean_cat, tier, clean_fact, now, now),
        )
        return int(cur.lastrowid or 0)


def update_memory(
    memory_id: int,
    fact_text: str,
    category: str | None = None,
) -> dict | None:
    clean_fact = (fact_text or "").strip()
    if not clean_fact:
        raise ValueError("Memory text cannot be empty")
    if intelligence.is_sensitive_fact(clean_fact):
        raise ValueError("Refusing to store sensitive secrets, passwords, OTPs, or API keys in memory")

    now = _now()
    with _connect() as conn:
        row = conn.execute(
            "SELECT id, category, tier, fact_text, created_at FROM memories WHERE id = ?",
            (memory_id,),
        ).fetchone()
        if not row:
            return None
        next_cat = (category.strip()[:64] if category and category.strip() else row["category"])
        next_tier = intelligence.classify_memory_tier(next_cat, clean_fact)
        conn.execute(
            "UPDATE memories SET category = ?, tier = ?, fact_text = ?, updated_at = ? WHERE id = ?",
            (next_cat, next_tier, clean_fact, now, memory_id),
        )
        return {
            "id": int(memory_id),
            "category": next_cat,
            "tier": next_tier,
            "fact_text": clean_fact,
            "created_at": row["created_at"],
            "updated_at": now,
        }


def list_memories(limit: int = 100) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, category, COALESCE(tier, 'general') AS tier, fact_text, created_at,"
            " COALESCE(updated_at, created_at) AS updated_at"
            " FROM memories ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def delete_memory(memory_id: int) -> bool:
    with _connect() as conn:
        cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        return int(cur.rowcount or 0) > 0


# ---------- custom instructions / user profile ----------

def get_custom_instructions() -> dict[str, str]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT key, value FROM user_profile WHERE key IN ('about_user', 'response_style')"
        ).fetchall()
    out = {"about_user": "", "response_style": ""}
    for r in rows:
        if r["key"] in out:
            out[r["key"]] = str(r["value"] or "")
    return out


def set_custom_instructions(about_user: str, response_style: str) -> dict[str, str]:
    clean_about = (about_user or "").strip()[:1200]
    clean_style = (response_style or "").strip()[:1200]
    now = _now()
    with _connect() as conn:
        for k, v in (("about_user", clean_about), ("response_style", clean_style)):
            conn.execute(
                "INSERT INTO user_profile (key, value, updated_at)"
                " VALUES (?, ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET"
                " value = excluded.value, updated_at = excluded.updated_at",
                (k, v, now),
            )
    return {"about_user": clean_about, "response_style": clean_style}
