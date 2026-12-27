"""SQLite persistence for treadmill sessions."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    duration_s REAL NOT NULL,
    distance_m REAL NOT NULL,
    steps INTEGER NOT NULL,
    calories INTEGER NOT NULL,
    max_speed_kmh REAL NOT NULL,
    avg_speed_kmh REAL NOT NULL,
    steps_estimated INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_sessions_started_at ON sessions(started_at);
"""

COLUMNS = (
    "id",
    "started_at",
    "ended_at",
    "duration_s",
    "distance_m",
    "steps",
    "calories",
    "max_speed_kmh",
    "avg_speed_kmh",
    "steps_estimated",
)


class SessionStore:
    """Thread-safe SQLite store for completed sessions."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def add_session(self, session: dict[str, Any]) -> int:
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO sessions (
                    started_at, ended_at, duration_s, distance_m, steps, calories,
                    max_speed_kmh, avg_speed_kmh, steps_estimated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session["started_at"],
                    session["ended_at"],
                    float(session["duration_s"]),
                    float(session["distance_m"]),
                    int(session["steps"]),
                    int(session["calories"]),
                    float(session["max_speed_kmh"]),
                    float(session["avg_speed_kmh"]),
                    1 if session.get("steps_estimated", True) else 0,
                ),
            )
            return int(cursor.lastrowid)

    def list_sessions(self, limit: int | None = None) -> list[dict[str, Any]]:
        query = f"SELECT {', '.join(COLUMNS)} FROM sessions ORDER BY started_at DESC, id DESC"
        params: tuple[Any, ...] = ()
        if limit is not None:
            query += " LIMIT ?"
            params = (int(limit),)
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["steps_estimated"] = bool(item["steps_estimated"])
            result.append(item)
        return result

    def clear(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM sessions")
