# Changelog

## v1.4.0-dev (in progress)

### Added
- Modular memory subsystem refactor: `_base.py`, `scratchpad.py`, `living_state.py`, `performance.py`, `__init__.py`
- 20-case offline test suite for memory subsystem (`test_memory.py`)
- FTS5 full-text search across captured conversations
- Multi-user namespacing (user_id columns)
- Retention policies with amortised pruning

### Fixed
- Package vs sibling-module shadowing on `from jarvis.memory import MemoryLedger`
- `executor.py` indentation bug breaking pipeline startup
- `outlet()` made async to comply with current Open WebUI Pipelines contract

## v1.3.0
- Tier 1 memory: persistent verbatim scratchpad
- `outlet()` hook capturing every interaction
- Initial SQLite ledger schema

## v1.2.0
- Heuristic intent classifier (regex + confidence bands)
- Host-side Wake-on-LAN helper architecture
- Confirm/clarify continuation flow
- SSH hardening to Tailscale interface only

## v1.1.0
- Multi-stage routing
- Earlier critical incident resolutions

## v1.0.0
- Single-file monolithic version (since refactored)
