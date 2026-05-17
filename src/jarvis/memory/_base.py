"""
Memory subsystem base — shared database connection helper.

All memory subsystems (scratchpad, living_state, performance, future code_artifacts,
preferences, episodic) use the same SQLite database file but live in their own tables.
This module owns the database lifecycle: connection management, WAL mode setup,
and a context manager for transaction safety.

Why one DB file rather than several:
- A single database means one backup target, one corruption surface, one
  filesystem path to manage. With WAL mode enabled, concurrent reads and writes
  across the subsystems are safe without locking.
- ChromaDB (vector store) lives separately — that's a different storage paradigm
  for fundamentally different data shapes.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Iterator
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

# All timestamps are written in ISO-8601 with the Europe/London timezone offset.
# Stored as TEXT so SQLite can compare them lexicographically. Keep this consistent
# across all subsystems — mixing tz-aware and naive timestamps causes silent bugs.
_TZ = ZoneInfo("Europe/London")


def now_iso() -> str:
    """Return the current time in ISO-8601 format with Europe/London offset."""
    return datetime.now(_TZ).isoformat()


class DatabaseManager:
    """
    Thin wrapper around the SQLite database file used by all memory subsystems.

    Responsibilities:
      - Ensure the parent directory exists
      - Enable WAL mode once at startup (not per-connection — that's wasteful)
      - Provide a context-managed connection with automatic commit/rollback
      - Centralise error logging so callers don't need to repeat try/except

    Each subsystem accepts a DatabaseManager instance and uses it via `with db.connect()`.
    Subsystems must NOT open their own raw sqlite3 connections — go through this class
    so we have one place to enforce policy (timeouts, isolation level, pragmas).
    """

    def __init__(self, db_path: str = "/app/pipelines/data/memory_ledger.db"):
        self.db_path = db_path
        self._ensure_parent_dir()
        self._enable_wal_once()

    def _ensure_parent_dir(self) -> None:
        """Create the directory the DB file lives in, if it doesn't already exist."""
        parent = os.path.dirname(self.db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)

    def _enable_wal_once(self) -> None:
        """
        Enable WAL mode. This is a per-database setting, not per-connection,
        so calling it once at startup is enough — it persists in the DB file.
        Re-applying is cheap, so this is safe to call on every program start.
        """
        try:
            with sqlite3.connect(self.db_path, timeout=10.0) as conn:
                mode = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
                if mode.lower() != "wal":
                    logger.warning(
                        f"Expected WAL mode but got {mode!r}. "
                        "Concurrent writes may be slower than expected."
                    )
                # Enforce foreign keys — off by default in SQLite for legacy reasons,
                # but we want them on for our project_log_entries → projects relation.
                conn.execute("PRAGMA foreign_keys=ON")
        except sqlite3.Error as e:
            logger.error(f"Failed to enable WAL mode on {self.db_path}: {e}")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """
        Context-managed database connection. Commits on clean exit, rolls back on
        exception. Foreign keys are re-enabled per-connection because PRAGMAs that
        affect a single connection's behaviour don't persist in the DB file.

        Usage:
            with db.connect() as conn:
                conn.execute("INSERT ...", params)
        """
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn
            conn.commit()
        except sqlite3.Error:
            conn.rollback()
            raise
        finally:
            conn.close()
