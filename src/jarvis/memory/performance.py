"""
Performance logging — latency telemetry across pipeline components.

Every component that wants to record its latency calls into here. The data is
stored in a flat table because we want to be able to write very fast (this is
on the hot path) and analyse later (offline tooling).

Components currently logging:
  - router: heuristic + LLM classifier total time
  - classifier: just the LLM call portion when it runs
  - wake: WoL request to Gamma-online elapsed
  - inference: time spent waiting for first token from the model

Future components can add their own component name without schema changes.
The metadata column is JSON, so each component owns its own structure.

This module deliberately doesn't touch intent_training.jsonl — that's a
separate, append-only file owned by the orchestrator. PerformanceLog is for
ad-hoc latency questions; the JSONL is for the heuristic-training pipeline.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from ._base import DatabaseManager, now_iso

logger = logging.getLogger(__name__)


@dataclass
class PerformanceEntry:
    """Typed view of a performance_logs row."""
    id: int
    timestamp: str
    component: str
    latency_ms: Optional[float]
    intent: Optional[str]
    metadata: Optional[Dict[str, Any]]


class PerformanceLog:
    """
    Append-only telemetry for component-level latency.

    Public API:
      - log(component, latency_ms, intent, metadata) → write a row
      - recent(component, limit) → list[PerformanceEntry]
      - summary(component, since_iso) → aggregates (count, avg, p50, p95)
    """

    def __init__(self, db: DatabaseManager):
        self.db = db
        self._init_schema()

    def _init_schema(self) -> None:
        with self.db.connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS performance_logs (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp   TEXT NOT NULL,
                    component   TEXT NOT NULL,
                    latency_ms  REAL,
                    intent      TEXT,
                    metadata    TEXT
                )
            """)
            # Index by component for "show me router latency over time" queries.
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_perf_component
                ON performance_logs (component, timestamp)
            """)

    def log(
        self,
        component: str,
        latency_ms: Optional[float] = None,
        intent: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """
        Record a single latency measurement.

        `metadata` is any JSON-serialisable dict. Stored as text so we don't
        force a schema; analysis tools can parse on read.

        Returns True on success, False on failure. Failure is logged but never
        raised — telemetry must not break the user-facing pipeline.
        """
        if not component:
            logger.debug("PerformanceLog.log rejected empty component")
            return False
        try:
            metadata_json = json.dumps(metadata) if metadata else None
            with self.db.connect() as conn:
                conn.execute(
                    """
                    INSERT INTO performance_logs
                        (timestamp, component, latency_ms, intent, metadata)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (now_iso(), component, latency_ms, intent, metadata_json),
                )
            return True
        except Exception as e:
            logger.error(f"PerformanceLog.log failed for {component!r}: {e}")
            return False

    def recent(
        self, component: Optional[str] = None, limit: int = 50
    ) -> List[PerformanceEntry]:
        """
        Most recent entries, optionally filtered by component.
        Returned newest-first.
        """
        try:
            with self.db.connect() as conn:
                if component:
                    rows = conn.execute(
                        """
                        SELECT * FROM performance_logs
                        WHERE component=?
                        ORDER BY id DESC LIMIT ?
                        """,
                        (component, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM performance_logs ORDER BY id DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                return [self._row_to_entry(r) for r in rows]
        except Exception as e:
            logger.error(f"PerformanceLog.recent failed: {e}")
            return []

    def summary(
        self, component: str, since_iso: Optional[str] = None
    ) -> Dict[str, float]:
        """
        Aggregate stats for a component.

        Returns a dict with count, avg_ms, p50_ms, p95_ms, max_ms.
        If since_iso is provided, only considers entries newer than that.
        Empty result returns all zeros (not None), so callers can format
        without conditionals.
        """
        empty = {"count": 0, "avg_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0}
        try:
            with self.db.connect() as conn:
                if since_iso:
                    rows = conn.execute(
                        """
                        SELECT latency_ms FROM performance_logs
                        WHERE component=? AND timestamp >= ? AND latency_ms IS NOT NULL
                        ORDER BY latency_ms ASC
                        """,
                        (component, since_iso),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT latency_ms FROM performance_logs
                        WHERE component=? AND latency_ms IS NOT NULL
                        ORDER BY latency_ms ASC
                        """,
                        (component,),
                    ).fetchall()

                values = [r["latency_ms"] for r in rows]
                count = len(values)
                if count == 0:
                    return empty

                avg_ms = sum(values) / count
                p50_idx = max(0, int(count * 0.50) - 1) if count > 0 else 0
                p95_idx = max(0, int(count * 0.95) - 1) if count > 0 else 0
                return {
                    "count": count,
                    "avg_ms": round(avg_ms, 2),
                    "p50_ms": round(values[p50_idx], 2),
                    "p95_ms": round(values[p95_idx], 2),
                    "max_ms": round(values[-1], 2),
                }
        except Exception as e:
            logger.error(f"PerformanceLog.summary failed for {component!r}: {e}")
            return empty

    @staticmethod
    def _row_to_entry(r) -> PerformanceEntry:
        metadata = None
        if r["metadata"]:
            try:
                metadata = json.loads(r["metadata"])
            except (json.JSONDecodeError, TypeError):
                metadata = None
        return PerformanceEntry(
            id=r["id"],
            timestamp=r["timestamp"],
            component=r["component"],
            latency_ms=r["latency_ms"],
            intent=r["intent"],
            metadata=metadata,
        )
