"""
jarvis.memory — composite memory subsystem.

Public surface:
    from jarvis.memory import MemoryLedger
    ledger = MemoryLedger()
    ledger.scratchpad.log(...)
    ledger.shopping.add(...)
    ledger.inventory.set(...)
    ledger.performance.log(...)

Subsystem dataclasses (ScratchpadEntry, InventoryItem, etc.) are also exported
for type-hinting in client code.
"""

from __future__ import annotations

import logging
from typing import Optional

from ._base import DatabaseManager
from .scratchpad import Scratchpad, ScratchpadEntry
from .living_state import Inventory, InventoryItem, ShoppingList, ShoppingItem
from .performance import PerformanceLog, PerformanceEntry

logger = logging.getLogger(__name__)


class MemoryLedger:
    """
    Composite memory facade. Holds one DatabaseManager and the subsystems
    that share it.

    All subsystems write to the same SQLite file but live in their own tables.
    Each subsystem's __init__ runs idempotent CREATE TABLE IF NOT EXISTS, so
    initialisation order doesn't matter.

    Subsystems available today:
      .scratchpad   — verbatim short-term memory + FTS5
      .inventory    — what's in the household
      .shopping     — items to buy
      .performance  — component latency telemetry

    Coming later:
      .code_artifacts (Phase 5b — ChromaDB)
      .preferences    (Phase 5d — strength-tracked semantic memory)
      .episodic       (Phase 5e — compressed long-term chats)
      .projects       (Phase 6c — garden / lab / family logs)
    """

    def __init__(self, db_path: str = "/app/pipelines/data/memory_ledger.db"):
        self.db = DatabaseManager(db_path=db_path)
        self.scratchpad = Scratchpad(self.db)
        self.inventory = Inventory(self.db)
        self.shopping = ShoppingList(self.db)
        self.performance = PerformanceLog(self.db)
        logger.info("Memory Ledger initialised (scratchpad, inventory, shopping, performance).")

    # ----------------------------------------------------------------------- #
    #          Backwards-compatibility shims (deprecate after one release)    #
    # ----------------------------------------------------------------------- #

    def log_interaction(
        self,
        session_id: str,
        user_prompt: str,
        jarvis_response: str,
        user_id: str = "default",
    ) -> Optional[int]:
        """DEPRECATED: use ledger.scratchpad.log() instead."""
        return self.scratchpad.log(
            session_id=session_id,
            user_prompt=user_prompt,
            jarvis_response=jarvis_response,
            user_id=user_id,
        )

    def log_performance(
        self,
        component: str,
        latency_ms: float,
        intent: Optional[str] = None,
        metadata: Optional[str] = None,
    ) -> bool:
        """DEPRECATED: use ledger.performance.log() instead."""
        meta_dict = None
        if metadata:
            try:
                import json as _json
                meta_dict = _json.loads(metadata)
            except Exception:
                meta_dict = {"legacy_metadata": metadata}
        return self.performance.log(
            component=component,
            latency_ms=latency_ms,
            intent=intent,
            metadata=meta_dict,
        )

    def add_to_shopping_list(
        self,
        item: str,
        quantity: float = 1.0,
        unit: Optional[str] = None,
        user_id: str = "default",
    ) -> bool:
        """DEPRECATED: use ledger.shopping.add() instead."""
        return self.shopping.add(
            item=item, quantity=quantity, unit=unit, user_id=user_id
        ) is not None


__all__ = [
    "MemoryLedger",
    "Scratchpad",
    "ScratchpadEntry",
    "Inventory",
    "InventoryItem",
    "ShoppingList",
    "ShoppingItem",
    "PerformanceLog",
    "PerformanceEntry",
]
