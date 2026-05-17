"""
Scratchpad — short-term verbatim memory.

Every (user_prompt, assistant_response) pair from the pipeline lands here on the
fast path: synchronously, with no embedding, no LLM call, no network I/O.
Latency budget: <50ms typical. The outlet hook in jarvis_prime.py expects this.

Retention is enforced by `prune()`, called every Nth log to amortise cost.
We do NOT use a background thread for this — calling it from log() is cheaper
and avoids any concurrency concern between the consolidator (Phase 5b+) and the
pruner running on overlapping rows.

FTS5 index is kept in sync via SQLite triggers, transparent to the application
code. To search: `scratchpad.search("router debug")`. Returns list of dicts.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import List, Optional
from zoneinfo import ZoneInfo

from ._base import DatabaseManager, now_iso

logger = logging.getLogger(__name__)

# How often `log()` triggers a prune. 50 means: every 50th interaction, we delete
# rows older than retention_days and trim down to max_rows. Tunable, but 50 is a
# reasonable default — at one chat per minute, that's a prune every ~50 minutes.
_PRUNE_EVERY = 50


@dataclass
class ScratchpadEntry:
    """Typed view of a scratchpad row, returned from queries."""
    id: int
    session_id: str
    user_id: str
    timestamp: str
    user_prompt: str
    jarvis_response: str
    processed: bool


class Scratchpad:
    """
    Short-term verbatim memory ledger.

    Public API:
      - log(session_id, user_prompt, jarvis_response, user_id) → row id
      - search(query, limit) → list[ScratchpadEntry] using FTS5
      - mark_processed(ids) → mark rows as having been consolidated
      - prune(retention_days, max_rows) → enforce retention rules
      - count() → total row count
    """

    def __init__(self, db: DatabaseManager):
        self.db = db
        self._call_count = 0
        self._init_schema()

    def _init_schema(self) -> None:
        """Create the scratchpad table, FTS5 virtual table, and sync triggers."""
        with self.db.connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS scratchpad (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id      TEXT NOT NULL,
                    user_id         TEXT NOT NULL DEFAULT 'default',
                    timestamp       TEXT NOT NULL,
                    user_prompt     TEXT NOT NULL,
                    jarvis_response TEXT NOT NULL,
                    processed       INTEGER NOT NULL DEFAULT 0
                )
            """)
            # FTS5 virtual table for fast verbatim text search.
            # `content='scratchpad'` and `content_rowid='id'` make it an external-content
            # table — no data duplication, the FTS5 index just references the main table.
            conn.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS scratchpad_fts USING fts5(
                    user_prompt,
                    jarvis_response,
                    content='scratchpad',
                    content_rowid='id'
                )
            """)
            # Triggers keep the FTS5 index in sync with the main table automatically.
            # Without these, search would return stale or missing results after writes.
            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS scratchpad_ai
                AFTER INSERT ON scratchpad BEGIN
                    INSERT INTO scratchpad_fts(rowid, user_prompt, jarvis_response)
                    VALUES (new.id, new.user_prompt, new.jarvis_response);
                END
            """)
            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS scratchpad_ad
                AFTER DELETE ON scratchpad BEGIN
                    INSERT INTO scratchpad_fts(scratchpad_fts, rowid, user_prompt, jarvis_response)
                    VALUES ('delete', old.id, old.user_prompt, old.jarvis_response);
                END
            """)
            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS scratchpad_au
                AFTER UPDATE ON scratchpad BEGIN
                    INSERT INTO scratchpad_fts(scratchpad_fts, rowid, user_prompt, jarvis_response)
                    VALUES ('delete', old.id, old.user_prompt, old.jarvis_response);
                    INSERT INTO scratchpad_fts(rowid, user_prompt, jarvis_response)
                    VALUES (new.id, new.user_prompt, new.jarvis_response);
                END
            """)

    def log(
        self,
        session_id: str,
        user_prompt: str,
        jarvis_response: str,
        user_id: str = "default",
        retention_days: int = 7,
        max_rows: int = 1000,
    ) -> Optional[int]:
        """
        Log a verbatim interaction. Returns the new row id, or None on failure.

        Validation: rejects empty prompts/responses to prevent storing the noise
        from the occasional Open WebUI bookkeeping ping that has no real content.

        Side effect: every _PRUNE_EVERY calls, runs `prune()` to enforce retention.
        This amortises pruning cost so we don't need a background thread.
        """
        if not user_prompt or not user_prompt.strip():
            logger.debug("Skipping scratchpad log — empty user_prompt")
            return None
        if not jarvis_response or not jarvis_response.strip():
            logger.debug("Skipping scratchpad log — empty jarvis_response")
            return None

        try:
            with self.db.connect() as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO scratchpad
                        (session_id, user_id, timestamp, user_prompt, jarvis_response)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (session_id, user_id, now_iso(), user_prompt, jarvis_response),
                )
                new_id = cursor.lastrowid
        except Exception as e:
            logger.error(f"Scratchpad log failed: {e}")
            return None

        # Amortised retention enforcement
        self._call_count += 1
        if self._call_count % _PRUNE_EVERY == 0:
            self.prune(retention_days=retention_days, max_rows=max_rows)

        return new_id

    def search(
        self,
        query: str,
        limit: int = 5,
        user_id: Optional[str] = None,
    ) -> List[ScratchpadEntry]:
        """
        FTS5 full-text search across stored prompts and responses.

        Use for "what did we discuss about X" recall before consolidation runs.
        Returns ranked results (most relevant first).

        Optional user_id filter for multi-user installations — pass to scope the
        search to a single user's history.
        """
        if not query or not query.strip():
            return []
        try:
            with self.db.connect() as conn:
                if user_id:
                    rows = conn.execute(
                        """
                        SELECT s.id, s.session_id, s.user_id, s.timestamp,
                               s.user_prompt, s.jarvis_response, s.processed
                        FROM scratchpad s
                        JOIN scratchpad_fts fts ON s.id = fts.rowid
                        WHERE scratchpad_fts MATCH ? AND s.user_id = ?
                        ORDER BY rank
                        LIMIT ?
                        """,
                        (query, user_id, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT s.id, s.session_id, s.user_id, s.timestamp,
                               s.user_prompt, s.jarvis_response, s.processed
                        FROM scratchpad s
                        JOIN scratchpad_fts fts ON s.id = fts.rowid
                        WHERE scratchpad_fts MATCH ?
                        ORDER BY rank
                        LIMIT ?
                        """,
                        (query, limit),
                    ).fetchall()
                return [
                    ScratchpadEntry(
                        id=r["id"],
                        session_id=r["session_id"],
                        user_id=r["user_id"],
                        timestamp=r["timestamp"],
                        user_prompt=r["user_prompt"],
                        jarvis_response=r["jarvis_response"],
                        processed=bool(r["processed"]),
                    )
                    for r in rows
                ]
        except Exception as e:
            logger.error(f"Scratchpad FTS search failed for query {query!r}: {e}")
            return []

    def mark_processed(self, row_ids: List[int]) -> int:
        """
        Mark rows as processed (i.e. consolidated to long-term storage).

        Called by the consolidator (Phase 5b+) after successfully promoting a row
        to ChromaDB. Returns the number of rows updated.
        """
        if not row_ids:
            return 0
        try:
            with self.db.connect() as conn:
                placeholders = ",".join("?" for _ in row_ids)
                cursor = conn.execute(
                    f"UPDATE scratchpad SET processed = 1 WHERE id IN ({placeholders})",
                    row_ids,
                )
                return cursor.rowcount
        except Exception as e:
            logger.error(f"mark_processed failed: {e}")
            return 0

    def prune(self, retention_days: int = 7, max_rows: int = 1000) -> dict:
        """
        Enforce retention. Two rules, applied in order:

          1. Delete `processed` rows older than `retention_days`. Unprocessed rows
             are protected from age-based deletion — we don't lose memories the
             consolidator hasn't seen yet.
          2. If row count still exceeds `max_rows`, delete the OLDEST rows
             regardless of processed state. This is a safety ceiling against
             runaway growth (e.g. consolidator stopped working). We trade
             losing the oldest unprocessed memory for protecting disk and
             retrieval quality.

        Returns a dict with counts: {"aged_out": N, "ceiling_trimmed": M, "remaining": K}
        """
        try:
            with self.db.connect() as conn:
                cutoff = (
                    datetime.now(ZoneInfo("Europe/London"))
                    - timedelta(days=retention_days)
                ).isoformat()

                # 1. Age-based cleanup of processed rows
                aged_result = conn.execute(
                    "DELETE FROM scratchpad WHERE processed = 1 AND timestamp < ?",
                    (cutoff,),
                )
                aged_out = aged_result.rowcount

                # 2. Hard ceiling
                count = conn.execute("SELECT COUNT(*) FROM scratchpad").fetchone()[0]
                ceiling_trimmed = 0
                if count > max_rows:
                    excess = count - max_rows
                    conn.execute(
                        """
                        DELETE FROM scratchpad
                        WHERE id IN (
                            SELECT id FROM scratchpad ORDER BY id ASC LIMIT ?
                        )
                        """,
                        (excess,),
                    )
                    ceiling_trimmed = excess

                remaining = count - ceiling_trimmed
                if aged_out or ceiling_trimmed:
                    logger.info(
                        f"Scratchpad pruned: aged_out={aged_out}, "
                        f"ceiling_trimmed={ceiling_trimmed}, remaining={remaining}"
                    )
                return {
                    "aged_out": aged_out,
                    "ceiling_trimmed": ceiling_trimmed,
                    "remaining": remaining,
                }
        except Exception as e:
            logger.error(f"Scratchpad prune failed: {e}")
            return {"aged_out": 0, "ceiling_trimmed": 0, "remaining": -1}

    def count(self, processed: Optional[bool] = None) -> int:
        """
        Return total row count, optionally filtered by processed state.

        Useful for the consolidator: `scratchpad.count(processed=False)` tells it
        how many rows are awaiting consolidation.
        """
        try:
            with self.db.connect() as conn:
                if processed is None:
                    return conn.execute("SELECT COUNT(*) FROM scratchpad").fetchone()[0]
                return conn.execute(
                    "SELECT COUNT(*) FROM scratchpad WHERE processed = ?",
                    (1 if processed else 0,),
                ).fetchone()[0]
        except Exception as e:
            logger.error(f"Scratchpad count failed: {e}")
            return 0

    def get_unprocessed(self, limit: int = 100) -> List[ScratchpadEntry]:
        """
        Return up to `limit` unprocessed rows, oldest first. This is the
        consolidator's main read path: pull a batch, process them, mark
        processed in bulk.
        """
        try:
            with self.db.connect() as conn:
                rows = conn.execute(
                    """
                    SELECT id, session_id, user_id, timestamp,
                           user_prompt, jarvis_response, processed
                    FROM scratchpad
                    WHERE processed = 0
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
                return [
                    ScratchpadEntry(
                        id=r["id"],
                        session_id=r["session_id"],
                        user_id=r["user_id"],
                        timestamp=r["timestamp"],
                        user_prompt=r["user_prompt"],
                        jarvis_response=r["jarvis_response"],
                        processed=bool(r["processed"]),
                    )
                    for r in rows
                ]
        except Exception as e:
            logger.error(f"get_unprocessed failed: {e}")
            return []
