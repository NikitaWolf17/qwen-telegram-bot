"""SQLite-хранилище истории и памяти Квена.

Совместимо с уже существующей БД, в которой есть таблицы dialogs/messages.
Старые таблицы не удаляются и не пересоздаются.
"""
import os
import sqlite3
from pathlib import Path
from datetime import datetime, timezone
from typing import Any

BOT_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("QWEN_DB_PATH", str(BOT_DIR / "data" / "memory.db")))


def get_db_connection() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def create_tables() -> bool:
    try:
        with get_db_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS dialogs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    username TEXT,
                    first_name TEXT,
                    is_private INTEGER NOT NULL DEFAULT 1,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dialog_id INTEGER NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('user','assistant','system')),
                    content TEXT NOT NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(dialog_id) REFERENCES dialogs(id)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    chat_id INTEGER,
                    category TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT DEFAULT '',
                    importance INTEGER NOT NULL DEFAULT 3
                        CHECK(importance BETWEEN 1 AND 10),
                    confidence REAL NOT NULL DEFAULT 1.0,
                    created_at TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'user',
                    UNIQUE(user_id, category, content)
                )
            """)
            # Добавляем user_id в старую таблицу messages без потери истории.
            message_columns = _columns(conn, "messages")
            if "user_id" not in message_columns:
                conn.execute("ALTER TABLE messages ADD COLUMN user_id INTEGER")
            if "username" not in message_columns:
                conn.execute("ALTER TABLE messages ADD COLUMN username TEXT")
            if "first_name" not in message_columns:
                conn.execute("ALTER TABLE messages ADD COLUMN first_name TEXT")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_dialog_id ON messages(dialog_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_user_id ON memories(user_id)")
        return True
    except sqlite3.Error as exc:
        print(f"Ошибка инициализации SQLite: {exc}")
        return False


def _dialog_id(conn: sqlite3.Connection, chat_id: int, username: str | None,
               first_name: str | None, is_private: bool) -> int:
    row = conn.execute(
        "SELECT id FROM dialogs WHERE chat_id=? ORDER BY id LIMIT 1", (chat_id,)
    ).fetchone()
    if row:
        return int(row["id"])
    cur = conn.execute(
        """INSERT INTO dialogs(chat_id, username, first_name, is_private)
           VALUES(?,?,?,?)""",
        (chat_id, username, first_name, int(is_private)),
    )
    return int(cur.lastrowid)


def add_message(chat_id: int, role: str, content: str, user_id: int | None = None,
                username: str | None = None, first_name: str | None = None,
                is_private: bool = True) -> bool:
    if role not in {"user", "assistant", "system"}:
        raise ValueError(f"Недопустимая роль: {role}")
    try:
        with get_db_connection() as conn:
            dialog_id = _dialog_id(conn, chat_id, username, first_name, is_private)
            conn.execute(
                """INSERT INTO messages(
                       dialog_id, role, content, created_at,
                       user_id, username, first_name
                   ) VALUES(?,?,?,?,?,?,?)""",
                (
                    dialog_id, role, content,
                    datetime.now(timezone.utc).isoformat(),
                    user_id,
                    username if role == "user" else None,
                    first_name if role == "user" else None,
                ),
            )
            # Ограничиваем историю в рамках конкретного диалога.
            conn.execute(
                """DELETE FROM messages
                   WHERE dialog_id=? AND id NOT IN
                     (SELECT id FROM messages WHERE dialog_id=? ORDER BY id DESC LIMIT 40)""",
                (dialog_id, dialog_id),
            )
        return True
    except sqlite3.Error as exc:
        print(f"Ошибка добавления сообщения: {exc}")
        return False


def get_chat_history(chat_id: int, limit: int = 20) -> list[dict[str, Any]]:
    try:
        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT id FROM dialogs WHERE chat_id=? ORDER BY id LIMIT 1", (chat_id,)
            ).fetchone()
            if not row:
                return []
            rows = conn.execute(
                """SELECT role, content, created_at, user_id, username, first_name
                   FROM messages
                   WHERE dialog_id=? ORDER BY id DESC LIMIT ?""",
                (row["id"], max(1, min(limit, 40))),
            ).fetchall()
            return [
                {
                    "role": item["role"],
                    "content": item["content"],
                    "created_at": item["created_at"],
                    "user_id": item["user_id"],
                    "username": item["username"],
                    "first_name": item["first_name"],
                }
                for item in reversed(rows)
            ]
    except sqlite3.Error as exc:
        print(f"Ошибка чтения истории: {exc}")
        return []


def reset_chat_history(chat_id: int) -> bool:
    try:
        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT id FROM dialogs WHERE chat_id=? ORDER BY id LIMIT 1", (chat_id,)
            ).fetchone()
            if row:
                conn.execute("DELETE FROM messages WHERE dialog_id=?", (row["id"],))
        return True
    except sqlite3.Error as exc:
        print(f"Ошибка сброса истории: {exc}")
        return False


def save_user_memory(user_id: int, category: str, content: str, tags: str = "",
                     importance: int = 5, confidence: float = 1.0,
                     chat_id: int | None = None) -> bool:
    try:
        importance = max(1, min(10, int(importance)))
        confidence = max(0.0, min(1.0, float(confidence)))
        with get_db_connection() as conn:
            conn.execute(
                """INSERT INTO memories
                   (user_id, chat_id, category, content, tags, importance,
                    confidence, created_at, source)
                   VALUES(?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(user_id, category, content) DO UPDATE SET
                     tags=excluded.tags, importance=excluded.importance,
                     confidence=excluded.confidence, created_at=excluded.created_at""",
                (user_id, chat_id, category, content, tags, importance, confidence,
                 datetime.now(timezone.utc).isoformat(), "user"),
            )
        return True
    except sqlite3.Error as exc:
        print(f"Ошибка сохранения памяти: {exc}")
        return False


def get_user_memories(user_id: int, limit: int = 10) -> list[dict[str, Any]]:
    try:
        with get_db_connection() as conn:
            rows = conn.execute(
                """SELECT category, content, importance, tags, confidence, created_at
                   FROM memories WHERE user_id=?
                   ORDER BY importance DESC, created_at DESC LIMIT ?""",
                (user_id, max(1, min(limit, 50))),
            ).fetchall()
            return [dict(row) for row in rows]
    except sqlite3.Error as exc:
        print(f"Ошибка получения памяти: {exc}")
        return []


def ensure_tables_exist() -> bool:
    return create_tables()


ensure_tables_exist()
