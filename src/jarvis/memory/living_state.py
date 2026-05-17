"""
Living state — discrete, mutable, queryable rows.

This is the part of memory that explicitly does NOT belong in a vector store.
"How many eggs do I have?" is a SQL query, not a similarity search. Embedding
"I have 4 eggs" wastes CPU and produces noisy retrieval. Structured rows in
SQLite are the right tool.

Two subsystems live here today:
  - Inventory   — what's in the fridge / cupboard / freezer / wherever
  - ShoppingList — what needs to be bought next time

A future Projects subsystem (garden logs, lab work, family events) will join
them when Phase 6c lands. The same DatabaseManager handles all of them.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import List, Optional

from ._base import DatabaseManager, now_iso

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
#                                Inventory                                    #
# --------------------------------------------------------------------------- #

@dataclass
class InventoryItem:
    """Typed view of an inventory row."""
    id: int
    item: str
    location: Optional[str]
    quantity: float
    unit: Optional[str]
    user_id: str
    updated_at: str


class Inventory:
    """
    Tracks what's currently in the household — fridge, cupboard, freezer, garage.

    Keys are (item, location, user_id) — same item in two locations is two rows.
    "Eggs in fridge" and "eggs in cupboard" are tracked separately because they
    spoil differently and matter differently for shopping decisions.

    Public API:
      - set(item, quantity, location, unit, user_id) → upserts
      - adjust(item, delta, location, user_id) → increment/decrement quantity
      - get(item, location, user_id) → InventoryItem or None
      - list_all(user_id) → list[InventoryItem]
      - low_stock(threshold, user_id) → items with quantity below threshold
      - remove(item, location, user_id) → delete a row outright
    """

    def __init__(self, db: DatabaseManager):
        self.db = db
        self._init_schema()

    def _init_schema(self) -> None:
        with self.db.connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS inventory (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    item        TEXT NOT NULL,
                    location    TEXT,
                    quantity    REAL NOT NULL DEFAULT 1,
                    unit        TEXT,
                    user_id     TEXT NOT NULL DEFAULT 'default',
                    updated_at  TEXT NOT NULL,
                    UNIQUE (item, location, user_id)
                )
            """)
            # Index on item alone for "do we have any X?" queries that don't
            # care about location.
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_inventory_item
                ON inventory (item, user_id)
            """)

    def set(
        self,
        item: str,
        quantity: float,
        location: Optional[str] = None,
        unit: Optional[str] = None,
        user_id: str = "default",
    ) -> bool:
        """
        Upsert an inventory item. If the (item, location, user_id) tuple exists,
        replaces the quantity and updated_at. Otherwise inserts a new row.

        Use this when you have an authoritative quantity ("we have 4 eggs").
        For relative changes, use `adjust()` instead.
        """
        item = self._normalise(item)
        if not item:
            logger.debug("Inventory.set rejected empty item")
            return False
        try:
            with self.db.connect() as conn:
                conn.execute(
                    """
                    INSERT INTO inventory (item, location, quantity, unit, user_id, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(item, location, user_id) DO UPDATE SET
                        quantity = excluded.quantity,
                        unit = excluded.unit,
                        updated_at = excluded.updated_at
                    """,
                    (item, location, quantity, unit, user_id, now_iso()),
                )
            return True
        except Exception as e:
            logger.error(f"Inventory.set failed for {item!r}: {e}")
            return False

    def adjust(
        self,
        item: str,
        delta: float,
        location: Optional[str] = None,
        user_id: str = "default",
    ) -> Optional[float]:
        """
        Add `delta` (can be negative) to the existing quantity.

        Use this for relative changes ("we used 2 eggs"). Creates the row if it
        doesn't exist (starting from delta). Returns the new quantity, or None
        on failure.
        """
        item = self._normalise(item)
        if not item:
            return None
        try:
            with self.db.connect() as conn:
                row = conn.execute(
                    "SELECT quantity FROM inventory WHERE item=? AND location IS ? AND user_id=?",
                    (item, location, user_id),
                ).fetchone()
                if row is None:
                    new_qty = max(0.0, delta)
                    conn.execute(
                        """
                        INSERT INTO inventory (item, location, quantity, user_id, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (item, location, new_qty, user_id, now_iso()),
                    )
                else:
                    new_qty = max(0.0, row["quantity"] + delta)
                    conn.execute(
                        """
                        UPDATE inventory SET quantity=?, updated_at=?
                        WHERE item=? AND location IS ? AND user_id=?
                        """,
                        (new_qty, now_iso(), item, location, user_id),
                    )
                return new_qty
        except Exception as e:
            logger.error(f"Inventory.adjust failed for {item!r}: {e}")
            return None

    def get(
        self,
        item: str,
        location: Optional[str] = None,
        user_id: str = "default",
    ) -> Optional[InventoryItem]:
        """Return an InventoryItem or None if no matching row."""
        item = self._normalise(item)
        if not item:
            return None
        try:
            with self.db.connect() as conn:
                r = conn.execute(
                    "SELECT * FROM inventory WHERE item=? AND location IS ? AND user_id=?",
                    (item, location, user_id),
                ).fetchone()
                return self._row_to_item(r) if r else None
        except Exception as e:
            logger.error(f"Inventory.get failed for {item!r}: {e}")
            return None

    def list_all(self, user_id: str = "default") -> List[InventoryItem]:
        """All inventory items for a user, ordered by item name."""
        try:
            with self.db.connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM inventory WHERE user_id=? ORDER BY item ASC",
                    (user_id,),
                ).fetchall()
                return [self._row_to_item(r) for r in rows]
        except Exception as e:
            logger.error(f"Inventory.list_all failed: {e}")
            return []

    def low_stock(
        self, threshold: float = 1.0, user_id: str = "default"
    ) -> List[InventoryItem]:
        """
        Items with quantity at or below threshold. Default threshold of 1.0
        catches "we're nearly out" and "we're completely out".

        Useful for the Phase 6b auto-restock integration: feed this list to
        `ShoppingList.bulk_add()` on a schedule.
        """
        try:
            with self.db.connect() as conn:
                rows = conn.execute(
                    """
                    SELECT * FROM inventory
                    WHERE user_id=? AND quantity <= ?
                    ORDER BY quantity ASC, item ASC
                    """,
                    (user_id, threshold),
                ).fetchall()
                return [self._row_to_item(r) for r in rows]
        except Exception as e:
            logger.error(f"Inventory.low_stock failed: {e}")
            return []

    def remove(
        self,
        item: str,
        location: Optional[str] = None,
        user_id: str = "default",
    ) -> bool:
        """Delete an inventory row outright. Use when an item is gone for good."""
        item = self._normalise(item)
        if not item:
            return False
        try:
            with self.db.connect() as conn:
                cursor = conn.execute(
                    "DELETE FROM inventory WHERE item=? AND location IS ? AND user_id=?",
                    (item, location, user_id),
                )
                return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"Inventory.remove failed for {item!r}: {e}")
            return False

    @staticmethod
    def _normalise(item: str) -> str:
        """Lowercase + strip. Prevents 'Eggs', 'eggs ', 'EGGS' becoming three rows."""
        return (item or "").strip().lower()

    @staticmethod
    def _row_to_item(r) -> InventoryItem:
        return InventoryItem(
            id=r["id"],
            item=r["item"],
            location=r["location"],
            quantity=r["quantity"],
            unit=r["unit"],
            user_id=r["user_id"],
            updated_at=r["updated_at"],
        )


# --------------------------------------------------------------------------- #
#                              Shopping list                                  #
# --------------------------------------------------------------------------- #

@dataclass
class ShoppingItem:
    """Typed view of a shopping list row."""
    id: int
    item: str
    quantity: float
    unit: Optional[str]
    urgent: bool
    user_id: str
    added_at: str
    completed_at: Optional[str]


class ShoppingList:
    """
    Things to buy. Items can be marked completed when bought (preserved for
    history) or deleted outright (cleared from the list).

    Public API:
      - add(item, quantity, unit, urgent, user_id) → insert
      - bulk_add(items, user_id) → insert many at once
      - complete(item, user_id) → mark as bought
      - active(user_id) → list[ShoppingItem] (not yet bought)
      - history(user_id, limit) → list[ShoppingItem] (recently bought)
      - clear_completed(user_id) → delete completed rows
      - remove(item, user_id) → delete an active row outright
    """

    def __init__(self, db: DatabaseManager):
        self.db = db
        self._init_schema()

    def _init_schema(self) -> None:
        with self.db.connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS shopping_list (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    item          TEXT NOT NULL,
                    quantity      REAL NOT NULL DEFAULT 1,
                    unit          TEXT,
                    urgent        INTEGER NOT NULL DEFAULT 0,
                    user_id       TEXT NOT NULL DEFAULT 'default',
                    added_at      TEXT NOT NULL,
                    completed_at  TEXT
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_shopping_active
                ON shopping_list (user_id, completed_at)
            """)

    def add(
        self,
        item: str,
        quantity: float = 1.0,
        unit: Optional[str] = None,
        urgent: bool = False,
        user_id: str = "default",
    ) -> Optional[int]:
        """
        Add an item. Returns the new row id, or None on failure.

        Note: we deliberately allow duplicate active items — sometimes you want
        eggs from two different shops, or to buy more after already adding once.
        Deduplication is the caller's responsibility if they want it.
        """
        item = self._normalise(item)
        if not item:
            logger.debug("ShoppingList.add rejected empty item")
            return None
        try:
            with self.db.connect() as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO shopping_list
                        (item, quantity, unit, urgent, user_id, added_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (item, quantity, unit, 1 if urgent else 0, user_id, now_iso()),
                )
                return cursor.lastrowid
        except Exception as e:
            logger.error(f"ShoppingList.add failed for {item!r}: {e}")
            return None

    def bulk_add(
        self, items: List[str], user_id: str = "default", urgent: bool = False
    ) -> int:
        """
        Add many items at once. Returns the number actually inserted.
        Empty/whitespace items are skipped silently.
        """
        clean = [self._normalise(i) for i in items]
        clean = [i for i in clean if i]
        if not clean:
            return 0
        try:
            ts = now_iso()
            urgent_int = 1 if urgent else 0
            with self.db.connect() as conn:
                conn.executemany(
                    """
                    INSERT INTO shopping_list
                        (item, quantity, unit, urgent, user_id, added_at)
                    VALUES (?, 1, NULL, ?, ?, ?)
                    """,
                    [(i, urgent_int, user_id, ts) for i in clean],
                )
            return len(clean)
        except Exception as e:
            logger.error(f"ShoppingList.bulk_add failed: {e}")
            return 0

    def complete(self, item: str, user_id: str = "default") -> int:
        """
        Mark the oldest active row matching `item` as completed.
        Returns 1 if a row was updated, 0 if none matched.

        Why "oldest active": if "eggs" is on the list twice, "I bought eggs"
        should clear ONE of them, not both. The user can run it again to clear
        the second.
        """
        item = self._normalise(item)
        if not item:
            return 0
        try:
            with self.db.connect() as conn:
                cursor = conn.execute(
                    """
                    UPDATE shopping_list
                    SET completed_at = ?
                    WHERE id = (
                        SELECT id FROM shopping_list
                        WHERE item=? AND user_id=? AND completed_at IS NULL
                        ORDER BY id ASC LIMIT 1
                    )
                    """,
                    (now_iso(), item, user_id),
                )
                return cursor.rowcount
        except Exception as e:
            logger.error(f"ShoppingList.complete failed for {item!r}: {e}")
            return 0

    def active(self, user_id: str = "default") -> List[ShoppingItem]:
        """
        Items still to be bought, urgent first then oldest first.
        This is what you read out when asked 'what's on my shopping list'.
        """
        try:
            with self.db.connect() as conn:
                rows = conn.execute(
                    """
                    SELECT * FROM shopping_list
                    WHERE user_id=? AND completed_at IS NULL
                    ORDER BY urgent DESC, id ASC
                    """,
                    (user_id,),
                ).fetchall()
                return [self._row_to_item(r) for r in rows]
        except Exception as e:
            logger.error(f"ShoppingList.active failed: {e}")
            return []

    def history(
        self, user_id: str = "default", limit: int = 50
    ) -> List[ShoppingItem]:
        """Recently completed items, most recent first."""
        try:
            with self.db.connect() as conn:
                rows = conn.execute(
                    """
                    SELECT * FROM shopping_list
                    WHERE user_id=? AND completed_at IS NOT NULL
                    ORDER BY completed_at DESC
                    LIMIT ?
                    """,
                    (user_id, limit),
                ).fetchall()
                return [self._row_to_item(r) for r in rows]
        except Exception as e:
            logger.error(f"ShoppingList.history failed: {e}")
            return []

    def clear_completed(self, user_id: str = "default") -> int:
        """Delete completed rows. Returns the number deleted."""
        try:
            with self.db.connect() as conn:
                cursor = conn.execute(
                    "DELETE FROM shopping_list WHERE user_id=? AND completed_at IS NOT NULL",
                    (user_id,),
                )
                return cursor.rowcount
        except Exception as e:
            logger.error(f"ShoppingList.clear_completed failed: {e}")
            return 0

    def remove(self, item: str, user_id: str = "default") -> int:
        """
        Delete the oldest active row matching `item` (without marking complete).
        Use when you change your mind, not when you've actually bought it.
        """
        item = self._normalise(item)
        if not item:
            return 0
        try:
            with self.db.connect() as conn:
                cursor = conn.execute(
                    """
                    DELETE FROM shopping_list WHERE id = (
                        SELECT id FROM shopping_list
                        WHERE item=? AND user_id=? AND completed_at IS NULL
                        ORDER BY id ASC LIMIT 1
                    )
                    """,
                    (item, user_id),
                )
                return cursor.rowcount
        except Exception as e:
            logger.error(f"ShoppingList.remove failed for {item!r}: {e}")
            return 0

    @staticmethod
    def _normalise(item: str) -> str:
        return (item or "").strip().lower()

    @staticmethod
    def _row_to_item(r) -> ShoppingItem:
        return ShoppingItem(
            id=r["id"],
            item=r["item"],
            quantity=r["quantity"],
            unit=r["unit"],
            urgent=bool(r["urgent"]),
            user_id=r["user_id"],
            added_at=r["added_at"],
            completed_at=r["completed_at"],
        )
