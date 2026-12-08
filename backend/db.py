"""SQLite persistence: morning briefings, study tasks, chat history and KV."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS briefings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    scheduled_for TEXT,
    delivered_at TEXT,
    meta TEXT
);
CREATE INDEX IF NOT EXISTS idx_briefings_status ON briefings(status);

CREATE TABLE IF NOT EXISTS study_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    due_date TEXT,
    notes TEXT,
    done INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_study_done ON study_tasks(done);

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_session ON chat_messages(session_id, id);

CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.path), timeout=20)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=10000")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    # ------------------------------------------------------------------ kv
    def get_kv(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_kv(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO kv(key, value, updated_at) VALUES(?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (key, value, utc_now()),
            )

    # ------------------------------------------------------------ briefings
    def queue_briefing(
        self,
        content: str,
        scheduled_for: Optional[str] = None,
        meta: Optional[Dict[str, Any]] = None,
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO briefings(content, status, created_at, scheduled_for, meta) "
                "VALUES(?, 'pending', ?, ?, ?)",
                (content, utc_now(), scheduled_for, json.dumps(meta or {}, ensure_ascii=False)),
            )
            return int(cur.lastrowid)

    def pending_briefing(self, mark_delivered: bool = True) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM briefings WHERE status = 'pending' ORDER BY id ASC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            if mark_delivered:
                now = utc_now()
                conn.execute(
                    "UPDATE briefings SET status='delivered', delivered_at=? WHERE id=?",
                    (now, row["id"]),
                )
                row = conn.execute("SELECT * FROM briefings WHERE id=?", (row["id"],)).fetchone()
        return self._briefing_row(row)

    def mark_briefing_delivered(self, briefing_id: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE briefings SET status='delivered', delivered_at=? WHERE id=?",
                (utc_now(), int(briefing_id)),
            )

    def latest_briefing(self) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM briefings ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return self._briefing_row(row)

    def briefing_for_day(self, day_prefix: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM briefings WHERE scheduled_for LIKE ? ORDER BY id DESC LIMIT 1",
                (day_prefix + "%",),
            ).fetchone()
        return self._briefing_row(row)

    @staticmethod
    def _briefing_row(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
        if row is None:
            return None
        item = dict(row)
        try:
            item["meta"] = json.loads(item.get("meta") or "{}")
        except (ValueError, TypeError):
            item["meta"] = {}
        return item

    # -------------------------------------------------------------- tasks
    def add_study_task(self, title: str, due_date: Optional[str] = None, notes: Optional[str] = None) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO study_tasks(title, due_date, notes, done, created_at) "
                "VALUES(?, ?, ?, 0, ?)",
                (title.strip(), due_date, notes, utc_now()),
            )
            return int(cur.lastrowid)

    def list_study_tasks(self, include_done: bool = False) -> List[Dict[str, Any]]:
        query = "SELECT * FROM study_tasks"
        params: tuple = ()
        if not include_done:
            query += " WHERE done = 0"
        query += " ORDER BY (due_date IS NULL), due_date ASC, id ASC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]

    def due_study_tasks(self, day_prefix: str, limit: int = 8) -> List[Dict[str, Any]]:
        """Overdue tasks plus anything due today; overdue first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM study_tasks WHERE done=0 AND due_date IS NOT NULL "
                "AND substr(due_date,1,10) <= ? ORDER BY due_date ASC, id ASC LIMIT ?",
                (day_prefix, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def complete_study_task(self, task_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE study_tasks SET done=1, completed_at=? WHERE id=? AND done=0",
                (utc_now(), task_id),
            )
            return cur.rowcount > 0

    def delete_study_task(self, task_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM study_tasks WHERE id=?", (task_id,))
            return cur.rowcount > 0

    # ------------------------------------------------------------- chat log
    def save_message(self, session_id: str, role: str, content: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO chat_messages(session_id, role, content, created_at) "
                "VALUES(?, ?, ?, ?)",
                (session_id, role, content, utc_now()),
            )

    def get_history(self, session_id: str, limit: int = 20) -> List[Dict[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT role, content FROM chat_messages WHERE session_id=? "
                "ORDER BY id DESC LIMIT ?",
                (session_id, max(1, limit)),
            ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]
