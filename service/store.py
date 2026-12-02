import sqlite3
import threading
from datetime import datetime, timezone

VALID_PRIORITIES = ("low", "medium", "high")


class ValidationError(ValueError):
    pass


class TaskStore:
    def __init__(self, db_path: str):
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._init_schema()

    def _init_schema(self):
        with self._lock:
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    done INTEGER NOT NULL DEFAULT 0,
                    priority TEXT NOT NULL DEFAULT 'medium',
                    created_at TEXT NOT NULL
                )"""
            )
            self._conn.commit()

    @staticmethod
    def _row_to_dict(row) -> dict:
        return {
            "id": row["id"],
            "title": row["title"],
            "done": bool(row["done"]),
            "priority": row["priority"],
            "created_at": row["created_at"],
        }

    def create_task(self, title: str, priority: str = "medium") -> dict:
        title = title.strip()
        if not title or len(title) > 200:
            raise ValidationError("Title must be 1–200 non-whitespace characters.")
        if priority not in VALID_PRIORITIES:
            raise ValidationError(f"Priority must be one of {VALID_PRIORITIES}.")
        created_at = datetime.now(timezone.utc).isoformat()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO tasks (title, done, priority, created_at) VALUES (?, 0, ?, ?)",
                (title, priority, created_at),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        return self._row_to_dict(row)

    def list_tasks(self, done: bool | None = None, priority: str | None = None) -> list[dict]:
        query = "SELECT * FROM tasks WHERE 1=1"
        params: list = []
        if done is not None:
            query += " AND done = ?"
            params.append(int(done))
        if priority is not None:
            query += " AND priority = ?"
            params.append(priority)
        query += " ORDER BY id"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_task(self, task_id: int) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def update_task(self, task_id: int, title=None, done=None, priority=None) -> dict | None:
        sets, params = [], []
        if title is not None:
            title = title.strip()
            if not title or len(title) > 200:
                raise ValidationError("Title must be 1–200 non-whitespace characters.")
            sets.append("title = ?"); params.append(title)
        if done is not None:
            sets.append("done = ?"); params.append(int(done))
        if priority is not None:
            if priority not in VALID_PRIORITIES:
                raise ValidationError(f"Priority must be one of {VALID_PRIORITIES}.")
            sets.append("priority = ?"); params.append(priority)
        if not sets:
            return self.get_task(task_id)
        params.append(task_id)
        with self._lock:
            self._conn.execute(
                f"UPDATE tasks SET {', '.join(sets)} WHERE id = ?", params
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def delete_task(self, task_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM tasks WHERE id = ?", (task_id,)
            )
            self._conn.commit()
        return cur.rowcount > 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()
