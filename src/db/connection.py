"""
Database connection pool with WAL mode for concurrent reads.

Replaces the pattern of opening a new sqlite3.connect() on every _cfg() call
with a single shared connection that uses WAL mode and thread-safe locking.
"""
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional


class DatabasePool:
    """
    Thread-safe SQLite connection pool with WAL mode.

    Features:
    - WAL mode for concurrent read access (multiple readers, single writer)
    - Thread-safe via threading.Lock
    - Busy timeout to handle write contention gracefully
    - Context manager for transactions
    - Row factory for dict-like access
    """

    _instance: Optional["DatabasePool"] = None
    _lock = threading.Lock()

    def __init__(self, db_path: Path):
        self._db_path = db_path
        self._conn: Optional[sqlite3.Connection] = None
        self._write_lock = threading.Lock()
        self._connect()

    def _connect(self) -> None:
        """Establish connection with optimal pragmas."""
        self._conn = sqlite3.connect(
            str(self._db_path),
            check_same_thread=False,
            timeout=10.0,
        )
        self._conn.row_factory = sqlite3.Row
        # Enable WAL mode for concurrent reads
        self._conn.execute("PRAGMA journal_mode=WAL")
        # 5 second busy timeout for write contention
        self._conn.execute("PRAGMA busy_timeout=5000")
        # Synchronous NORMAL is safe with WAL and faster than FULL
        self._conn.execute("PRAGMA synchronous=NORMAL")
        # Enable foreign keys
        self._conn.execute("PRAGMA foreign_keys=ON")

    @classmethod
    def get_instance(cls, db_path: Optional[Path] = None) -> "DatabasePool":
        """Get or create the singleton database pool instance."""
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    if db_path is None:
                        db_path = Path(__file__).parent.parent.parent / "sessions.db"
                    cls._instance = cls(db_path)
        return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """Reset singleton (for testing)."""
        with cls._lock:
            if cls._instance is not None:
                cls._instance.close()
                cls._instance = None

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        """Execute a read query (thread-safe)."""
        with self._write_lock:
            return self._conn.execute(sql, params)

    def executemany(self, sql: str, params_list: list[tuple]) -> sqlite3.Cursor:
        """Execute many (thread-safe)."""
        with self._write_lock:
            return self._conn.executemany(sql, params_list)

    def fetchone(self, sql: str, params: tuple = ()) -> Optional[sqlite3.Row]:
        """Execute and fetch one row."""
        with self._write_lock:
            return self._conn.execute(sql, params).fetchone()

    def fetchall(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        """Execute and fetch all rows."""
        with self._write_lock:
            return self._conn.execute(sql, params).fetchall()

    @contextmanager
    def transaction(self):
        """
        Context manager for write transactions.
        Commits on success, rolls back on exception.
        """
        with self._write_lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def commit(self) -> None:
        """Explicit commit (for batch operations)."""
        with self._write_lock:
            self._conn.commit()

    def close(self) -> None:
        """Close the connection."""
        if self._conn:
            self._conn.close()
            self._conn = None

    @property
    def path(self) -> Path:
        return self._db_path


# ── Module-level convenience ──────────────────────────────────────────────────


def get_db(db_path: Optional[Path] = None) -> DatabasePool:
    """Get the global database pool instance."""
    return DatabasePool.get_instance(db_path)