"""SQLite cache for transcripts, generated results and video metadata."""
import json
import sqlite3
import threading
import time
from typing import Any

from .config import DB_PATH

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None


def _db() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        _conn.execute(
            "CREATE TABLE IF NOT EXISTS kv ("
            " bucket TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,"
            " created REAL NOT NULL, PRIMARY KEY (bucket, key))"
        )
        _conn.commit()
    return _conn


def get(bucket: str, key: str, max_age: float | None = None) -> Any | None:
    with _lock:
        row = _db().execute(
            "SELECT value, created FROM kv WHERE bucket=? AND key=?", (bucket, key)
        ).fetchone()
    if not row:
        return None
    if max_age is not None and time.time() - row[1] > max_age:
        return None
    return json.loads(row[0])


def put(bucket: str, key: str, value: Any) -> None:
    data = json.dumps(value, ensure_ascii=False)
    with _lock:
        db = _db()
        db.execute(
            "INSERT OR REPLACE INTO kv (bucket, key, value, created) VALUES (?, ?, ?, ?)",
            (bucket, key, data, time.time()),
        )
        db.commit()
