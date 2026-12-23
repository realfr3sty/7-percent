"""Thread-safe SQLite connection manager with WAL mode and integrity checks."""

from __future__ import annotations

import logging
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

logger = logging.getLogger("sevenpercent.database")


class DatabaseManager:
    """Manages a local SQLite database file with thread-local safety."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self._is_memory = str(db_path) == ":memory:"
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        if not self._is_memory:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = self._open_connection()

    def _open_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            ":memory:" if self._is_memory else str(self.db_path),
            timeout=15.0,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        if not self._is_memory:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA busy_timeout = 15000;")
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Provide an atomic, thread-safe transaction context."""
        with self._lock:
            assert self._conn is not None, "Database connection is closed"
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        """Provide a thread-safe read handle."""
        with self._lock:
            assert self._conn is not None, "Database connection is closed"
            yield self._conn

    def check_integrity(self) -> tuple[bool, str]:
        """Run SQLite PRAGMA integrity_check."""
        with self._lock:
            assert self._conn is not None, "Database connection is closed"
            row = self._conn.execute("PRAGMA integrity_check;").fetchone()
            msg = str(row[0]) if row else "unknown"
            return (msg.lower() == "ok"), msg

    def backup_to(self, target_path: Path | str) -> Path:
        """Create a consistent online backup of the database using SQLite backup API."""
        dest = Path(target_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            assert self._conn is not None, "Database connection is closed"
            dest_conn = sqlite3.connect(str(dest))
            try:
                self._conn.backup(dest_conn)
            finally:
                dest_conn.close()
        logger.info("Database backup written to %s", dest)
        return dest

    def restore_from(self, source_path: Path | str) -> None:
        """Validate and restore database contents from a SQLite backup file."""
        src = Path(source_path)
        if not src.is_file():
            raise FileNotFoundError(f"Backup file not found: {src}")

        # Verify source database integrity before touching live data.
        src_conn = sqlite3.connect(str(src))
        try:
            row = src_conn.execute("PRAGMA integrity_check;").fetchone()
            if not row or str(row[0]).lower() != "ok":
                raise ValueError("Selected backup file failed SQLite integrity verification.")
            tables = {
                r[0]
                for r in src_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table';"
                ).fetchall()
            }
            if "battery_readings" not in tables:
                raise ValueError("Selected backup file is not a valid 7 percent database.")

            with self._lock:
                assert self._conn is not None, "Database connection is closed"
                src_conn.backup(self._conn)
        finally:
            src_conn.close()
        logger.info("Database restored from %s", src)

    def get_file_size_bytes(self) -> int:
        if self._is_memory or not self.db_path.is_file():
            return 0
        return self.db_path.stat().st_size

    def vacuum(self) -> None:
        with self._lock:
            assert self._conn is not None, "Database connection is closed"
            self._conn.execute("VACUUM;")

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None
