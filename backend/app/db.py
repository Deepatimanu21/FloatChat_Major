import json
import os
import sqlite3
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal
from enum import Enum
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import BaseModel

try:
    import numpy as np
except ImportError:
    np = None


def _db_path() -> Path:
    configured = os.getenv("FLOATCHAT_DB_PATH")
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parent.parent / "floatchat.db"


def _connect() -> sqlite3.Connection:
    connection = sqlite3.connect(_db_path())
    connection.row_factory = sqlite3.Row
    return connection


def json_compatible(value: Any, *, path: str = "result") -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if value != value:
            return None
        if value in (float("inf"), float("-inf")):
            raise TypeError(f"{path} contains an infinite float value")
        return value
    if isinstance(value, BaseModel):
        return json_compatible(value.model_dump(mode="python"), path=path)
    if isinstance(value, Enum):
        return json_compatible(value.value, path=f"{path}.{value.name}")
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        if value.is_nan():
            return None
        if not value.is_finite():
            raise TypeError(f"{path} contains a non-finite Decimal value")
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if np is not None:
        if isinstance(value, np.integer):
            return int(value)
        if isinstance(value, np.floating):
            number = float(value)
            if number != number:
                return None
            if number in (float("inf"), float("-inf")):
                raise TypeError(f"{path} contains an infinite NumPy float value")
            return number
        if isinstance(value, np.bool_):
            return bool(value)
        if isinstance(value, np.ndarray):
            return json_compatible(value.tolist(), path=path)
    if isinstance(value, Mapping):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"{path} contains a non-string mapping key: {type(key).__name__}")
            normalized[key] = json_compatible(item, path=f"{path}.{key}")
        return normalized
    if isinstance(value, (list, tuple)):
        return [
            json_compatible(item, path=f"{path}[{index}]")
            for index, item in enumerate(value)
        ]
    raise TypeError(f"{path} contains unsupported type {type(value).__name__}")


def init_db() -> None:
    _db_path().parent.mkdir(parents=True, exist_ok=True)
    with _connect() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS threads (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                result_json TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(thread_id) REFERENCES threads(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_messages_thread
            ON messages(thread_id, created_at);
            """
        )


def create_thread(title: str = "New ocean search") -> dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    thread_id = str(uuid.uuid4())
    with _connect() as connection:
        connection.execute(
            "INSERT INTO threads (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (thread_id, title.strip()[:200] or "New ocean search", now, now),
        )
    return get_thread(thread_id)


def list_threads() -> list[dict[str, Any]]:
    with _connect() as connection:
        rows = connection.execute(
            """
            SELECT t.id, t.title, t.created_at, t.updated_at,
                   COUNT(m.id) AS message_count
            FROM threads t
            LEFT JOIN messages m ON m.thread_id = t.id
            GROUP BY t.id
            ORDER BY t.updated_at DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def get_thread(thread_id: str) -> dict[str, Any] | None:
    with _connect() as connection:
        thread = connection.execute(
            "SELECT id, title, created_at, updated_at FROM threads WHERE id = ?",
            (thread_id,),
        ).fetchone()
        if thread is None:
            return None
        messages = connection.execute(
            """
            SELECT id, thread_id, role, content, result_json, created_at
            FROM messages
            WHERE thread_id = ?
            ORDER BY created_at ASC
            """,
            (thread_id,),
        ).fetchall()
    return {
        **dict(thread),
        "messages": [
            {
                **dict(row),
                "result": json.loads(row["result_json"]) if row["result_json"] else None,
            }
            for row in messages
        ],
    }


def add_message(
    thread_id: str,
    role: str,
    content: str,
    result: dict[str, Any] | None = None,
    update_thread_title: bool = True,
) -> dict[str, Any] | None:
    result_json = None
    if result is not None:
        try:
            normalized = json_compatible(result)
            result_json = json.dumps(normalized, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Could not serialize query result for SQLite: {exc}") from exc
    with _connect() as connection:
        thread = connection.execute(
            "SELECT id FROM threads WHERE id = ?", (thread_id,)
        ).fetchone()
        if thread is None:
            return None
        now = datetime.now(timezone.utc).isoformat()
        message_id = str(uuid.uuid4())
        connection.execute(
            """
            INSERT INTO messages (id, thread_id, role, content, result_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                message_id,
                thread_id,
                role,
                content,
                result_json,
                now,
            ),
        )
        if role == "user" and update_thread_title:
            title = content.strip().replace("\n", " ")[:80]
            connection.execute(
                "UPDATE threads SET title = ?, updated_at = ? WHERE id = ?",
                (title or "Ocean search", now, thread_id),
            )
        else:
            connection.execute(
                "UPDATE threads SET updated_at = ? WHERE id = ?", (now, thread_id)
            )
        row = connection.execute(
            """
            SELECT id, thread_id, role, content, result_json, created_at
            FROM messages WHERE id = ?
            """,
            (message_id,),
        ).fetchone()
    message = dict(row)
    message["result"] = json.loads(message["result_json"]) if message["result_json"] else None
    return message


def delete_thread(thread_id: str) -> bool:
    with _connect() as connection:
        cursor = connection.execute("DELETE FROM threads WHERE id = ?", (thread_id,))
        connection.execute("DELETE FROM messages WHERE thread_id = ?", (thread_id,))
    return cursor.rowcount > 0
