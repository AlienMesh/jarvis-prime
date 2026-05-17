"""
Offline test suite for the memory subsystem.

Run from inside the pipelines container:
    docker exec -it -w /app/pipelines pipelines python3 -m jarvis.test_memory

Or from the host once SQLite tooling and the package are reachable:
    cd ~/jarvis-prime/src && python3 -m jarvis.test_memory

The suite uses an in-memory database (path :memory:) and an isolated tmp file
so it never touches the production memory_ledger.db. Every test is independent
and rebuilds its own ledger from scratch.

Why not pytest? Three reasons:
  1. Zero external dependencies — runs anywhere Python runs.
  2. Mirrors the test_heuristics.py style already in this codebase.
  3. The output format is the same: ✓/✗ table, exit code 0 or 1.
"""

from __future__ import annotations

import os
import sys
import tempfile
import traceback
from typing import Callable, List, Tuple

# Allow running as a script from anywhere
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis.memory import MemoryLedger


# --------------------------------------------------------------------------- #
#                            Test infrastructure                              #
# --------------------------------------------------------------------------- #

_PASSED: List[str] = []
_FAILED: List[Tuple[str, str]] = []


def assert_eq(actual, expected, label: str) -> None:
    """Tiny assertion helper. Raises on failure with a helpful message."""
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")


def assert_true(value, label: str) -> None:
    if not value:
        raise AssertionError(f"{label}: expected truthy, got {value!r}")


def run_test(name: str, fn: Callable[[MemoryLedger], None]) -> None:
    """
    Each test gets a fresh ledger backed by a temp file (SQLite needs a file
    for FTS5; ":memory:" doesn't fully support it across connections).
    """
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    try:
        ledger = MemoryLedger(db_path=tmp.name)
        fn(ledger)
        _PASSED.append(name)
        print(f"  ✓ {name}")
    except Exception as e:
        _FAILED.append((name, f"{type(e).__name__}: {e}\n{traceback.format_exc()}"))
        print(f"  ✗ {name}")
    finally:
        try:
            os.unlink(tmp.name)
            # Also clean up WAL/SHM siblings if SQLite created them
            for sfx in ("-wal", "-shm"):
                p = tmp.name + sfx
                if os.path.exists(p):
                    os.unlink(p)
        except OSError:
            pass


# --------------------------------------------------------------------------- #
#                               Scratchpad tests                              #
# --------------------------------------------------------------------------- #

def test_scratchpad_log_and_count(ledger: MemoryLedger) -> None:
    assert_eq(ledger.scratchpad.count(), 0, "initial count")
    rid = ledger.scratchpad.log("s1", "hello", "hi there", "alice")
    assert_true(rid, "got row id")
    assert_eq(ledger.scratchpad.count(), 1, "count after one log")


def test_scratchpad_rejects_empty(ledger: MemoryLedger) -> None:
    assert_eq(ledger.scratchpad.log("s1", "", "response", "alice"), None, "empty prompt")
    assert_eq(ledger.scratchpad.log("s1", "prompt", "", "alice"), None, "empty response")
    assert_eq(ledger.scratchpad.count(), 0, "no rows inserted")


def test_scratchpad_fts_search(ledger: MemoryLedger) -> None:
    ledger.scratchpad.log("s1", "how does the router work", "explanation 1", "alice")
    ledger.scratchpad.log("s1", "tell me about wol", "explanation 2", "alice")
    ledger.scratchpad.log("s1", "compare ollama models", "explanation 3", "alice")
    results = ledger.scratchpad.search("router")
    assert_eq(len(results), 1, "router search hit count")
    assert_true("router" in results[0].user_prompt, "router result content")


def test_scratchpad_fts_user_filter(ledger: MemoryLedger) -> None:
    ledger.scratchpad.log("s1", "alices router question", "answer", "alice")
    ledger.scratchpad.log("s2", "bobs router question", "answer", "bob")
    alice_results = ledger.scratchpad.search("router", user_id="alice")
    bob_results = ledger.scratchpad.search("router", user_id="bob")
    assert_eq(len(alice_results), 1, "alice results")
    assert_eq(len(bob_results), 1, "bob results")
    assert_eq(alice_results[0].user_id, "alice", "alice user_id filter")


def test_scratchpad_mark_processed(ledger: MemoryLedger) -> None:
    rid1 = ledger.scratchpad.log("s1", "p1", "r1", "alice")
    rid2 = ledger.scratchpad.log("s1", "p2", "r2", "alice")
    assert_eq(ledger.scratchpad.count(processed=False), 2, "unprocessed count")
    n = ledger.scratchpad.mark_processed([rid1])
    assert_eq(n, 1, "rows updated")
    assert_eq(ledger.scratchpad.count(processed=True), 1, "processed count")
    assert_eq(ledger.scratchpad.count(processed=False), 1, "remaining unprocessed")


def test_scratchpad_prune_ceiling(ledger: MemoryLedger) -> None:
    for i in range(15):
        ledger.scratchpad.log("s1", f"prompt {i}", f"response {i}", "alice")
    result = ledger.scratchpad.prune(retention_days=7, max_rows=10)
    assert_eq(result["ceiling_trimmed"], 5, "trimmed 5 over ceiling")
    assert_eq(ledger.scratchpad.count(), 10, "now at ceiling")


# --------------------------------------------------------------------------- #
#                              Inventory tests                                #
# --------------------------------------------------------------------------- #

def test_inventory_set_and_get(ledger: MemoryLedger) -> None:
    ok = ledger.inventory.set("eggs", quantity=12, location="fridge", unit="item")
    assert_true(ok, "set returned True")
    item = ledger.inventory.get("eggs", location="fridge")
    assert_true(item, "got item back")
    assert_eq(item.quantity, 12.0, "quantity")
    assert_eq(item.unit, "item", "unit")


def test_inventory_upsert_replaces_quantity(ledger: MemoryLedger) -> None:
    ledger.inventory.set("milk", quantity=2, location="fridge", unit="L")
    ledger.inventory.set("milk", quantity=5, location="fridge", unit="L")
    item = ledger.inventory.get("milk", location="fridge")
    assert_eq(item.quantity, 5.0, "upsert replaced quantity")


def test_inventory_adjust(ledger: MemoryLedger) -> None:
    ledger.inventory.set("eggs", quantity=12, location="fridge")
    new_qty = ledger.inventory.adjust("eggs", -3, location="fridge")
    assert_eq(new_qty, 9.0, "decrement")
    new_qty = ledger.inventory.adjust("eggs", -100, location="fridge")
    assert_eq(new_qty, 0.0, "clamps to zero, not negative")


def test_inventory_normalises_case(ledger: MemoryLedger) -> None:
    ledger.inventory.set("Eggs", quantity=12, location="fridge")
    item = ledger.inventory.get("EGGS", location="fridge")
    assert_true(item, "case-insensitive lookup")
    assert_eq(item.quantity, 12.0, "found same row")


def test_inventory_low_stock(ledger: MemoryLedger) -> None:
    ledger.inventory.set("eggs", quantity=12)
    ledger.inventory.set("milk", quantity=0)
    ledger.inventory.set("bread", quantity=1)
    low = ledger.inventory.low_stock(threshold=1.0)
    assert_eq(len(low), 2, "two items at or below threshold")
    names = [i.item for i in low]
    assert_true("milk" in names, "milk listed")
    assert_true("bread" in names, "bread listed")


# --------------------------------------------------------------------------- #
#                            Shopping list tests                              #
# --------------------------------------------------------------------------- #

def test_shopping_add_and_active(ledger: MemoryLedger) -> None:
    rid = ledger.shopping.add("eggs", quantity=12, urgent=True)
    assert_true(rid, "got row id")
    active = ledger.shopping.active()
    assert_eq(len(active), 1, "one active item")
    assert_eq(active[0].item, "eggs", "item name")
    assert_eq(active[0].urgent, True, "urgent flag")


def test_shopping_complete(ledger: MemoryLedger) -> None:
    ledger.shopping.add("eggs")
    ledger.shopping.add("milk")
    ledger.shopping.complete("eggs")
    active = ledger.shopping.active()
    assert_eq(len(active), 1, "one active after complete")
    assert_eq(active[0].item, "milk", "milk still active")
    history = ledger.shopping.history()
    assert_eq(len(history), 1, "one in history")


def test_shopping_complete_oldest_only(ledger: MemoryLedger) -> None:
    ledger.shopping.add("eggs")
    ledger.shopping.add("eggs")
    ledger.shopping.complete("eggs")
    active = ledger.shopping.active()
    assert_eq(len(active), 1, "one eggs row still active")


def test_shopping_bulk_add(ledger: MemoryLedger) -> None:
    n = ledger.shopping.bulk_add(["eggs", "milk", "bread", "", "  "])
    assert_eq(n, 3, "three valid items inserted, two empties skipped")
    assert_eq(len(ledger.shopping.active()), 3, "three active")


# --------------------------------------------------------------------------- #
#                            Performance log tests                            #
# --------------------------------------------------------------------------- #

def test_performance_log(ledger: MemoryLedger) -> None:
    ok = ledger.performance.log("router", latency_ms=42.5, intent="coding")
    assert_true(ok, "log succeeded")
    recent = ledger.performance.recent("router")
    assert_eq(len(recent), 1, "one entry")
    assert_eq(recent[0].latency_ms, 42.5, "latency stored")
    assert_eq(recent[0].intent, "coding", "intent stored")


def test_performance_summary(ledger: MemoryLedger) -> None:
    for ms in [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]:
        ledger.performance.log("router", latency_ms=ms)
    summary = ledger.performance.summary("router")
    assert_eq(summary["count"], 10, "count")
    assert_eq(summary["max_ms"], 100.0, "max")
    assert_true(summary["avg_ms"] > 0, "avg computed")


def test_performance_metadata_roundtrip(ledger: MemoryLedger) -> None:
    ledger.performance.log("router", latency_ms=5, metadata={"score": 9, "rules": ["x"]})
    recent = ledger.performance.recent("router", limit=1)
    assert_eq(recent[0].metadata, {"score": 9, "rules": ["x"]}, "metadata roundtrips")


# --------------------------------------------------------------------------- #
#                            Backcompat shim tests                            #
# --------------------------------------------------------------------------- #

def test_backcompat_log_interaction(ledger: MemoryLedger) -> None:
    rid = ledger.log_interaction("s1", "hi", "hello", "alice")
    assert_true(rid, "old-style log_interaction still works")
    assert_eq(ledger.scratchpad.count(), 1, "row landed in scratchpad")


def test_backcompat_add_to_shopping_list(ledger: MemoryLedger) -> None:
    ok = ledger.add_to_shopping_list("eggs", quantity=12)
    assert_true(ok, "old shim returned True")
    assert_eq(len(ledger.shopping.active()), 1, "row landed via shim")


# --------------------------------------------------------------------------- #
#                                  Runner                                     #
# --------------------------------------------------------------------------- #

TESTS = [
    # Scratchpad
    ("scratchpad: log + count", test_scratchpad_log_and_count),
    ("scratchpad: rejects empty", test_scratchpad_rejects_empty),
    ("scratchpad: FTS search", test_scratchpad_fts_search),
    ("scratchpad: FTS user filter", test_scratchpad_fts_user_filter),
    ("scratchpad: mark_processed", test_scratchpad_mark_processed),
    ("scratchpad: prune ceiling", test_scratchpad_prune_ceiling),
    # Inventory
    ("inventory: set + get", test_inventory_set_and_get),
    ("inventory: upsert replaces", test_inventory_upsert_replaces_quantity),
    ("inventory: adjust + clamps", test_inventory_adjust),
    ("inventory: case-insensitive", test_inventory_normalises_case),
    ("inventory: low_stock", test_inventory_low_stock),
    # Shopping list
    ("shopping: add + active", test_shopping_add_and_active),
    ("shopping: complete", test_shopping_complete),
    ("shopping: complete oldest only", test_shopping_complete_oldest_only),
    ("shopping: bulk_add", test_shopping_bulk_add),
    # Performance log
    ("performance: log", test_performance_log),
    ("performance: summary", test_performance_summary),
    ("performance: metadata roundtrip", test_performance_metadata_roundtrip),
    # Back-compat
    ("backcompat: log_interaction", test_backcompat_log_interaction),
    ("backcompat: add_to_shopping_list", test_backcompat_add_to_shopping_list),
]


def main() -> int:
    print(f"Running {len(TESTS)} tests against jarvis.memory ...\n")
    for name, fn in TESTS:
        run_test(name, fn)
    total = len(TESTS)
    passed = len(_PASSED)
    failed = len(_FAILED)
    print(f"\n{passed}/{total} passed.")
    if failed:
        print(f"\nFailures:")
        for name, err in _FAILED:
            print(f"\n  ✗ {name}\n{err}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
