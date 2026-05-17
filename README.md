# Jarvis Prime

A self-hosted AI orchestrator that distributes inference across three heterogeneous Linux nodes. The system implements intent-based request routing, on-demand hardware activation via Wake-on-LAN, persistent memory with full-text retrieval, and CPU fallback when the GPU node is unavailable. It operates entirely on local hardware with no external service dependencies.

---

## Overview

Jarvis Prime is a household AI assistant intended to handle routine domestic tasks alongside more demanding work: shopping list and inventory tracking, plant identification and care, document storage and recall, calendar reminders, home automation control, and coding assistance. It is designed for a small family deployment and runs entirely on local hardware.

Its architectural distinctive is heterogeneous compute routing across three purpose-fit nodes. An always-on laptop (Node Alpha) handles lightweight requests directly and serves as the orchestrator. An always-on Raspberry Pi (Node Beta) runs Home Assistant OS and operates a live sensor and actuator network for environmental and lighting automations. A GPU workstation (Node Gamma) is suspended when idle and woken on demand via Wake-on-LAN for heavier requests such as image-based plant identification or large-context code analysis. Power-aware scheduling — deferring non-urgent work to off-peak hours, solar-generation windows, or otherwise-idle periods — is on the roadmap.

Currently implemented: intent-based routing with three-stage classification, persistent multi-tier memory with full-text retrieval, household-member namespacing, Wake-on-LAN bridge between the orchestrator container and the host network, 51 unit tests across the routing and memory subsystems, and a standalone Home Assistant deployment on Beta running production automations. The most-exercised domain for the orchestrator itself is coding assistance, which doubles as the development and test loop for the routing logic. Handlers for the household domains — Home Assistant control, list operations, vision-based identification, document recall — are scoped and being implemented in subsequent releases.

The system is at version 1.4.0-dev.

---

## System architecture

```
   ┌──────────────────────────┐                ┌──────────────────────────┐
   │  Node Alpha (always-on)  │                │  Node Gamma (on-demand)  │
   │  Debian 12, CPU only     │                │  EndeavourOS, RTX 3090Ti │
   │                          │                │                          │
   │  • Open WebUI            │  Tailscale     │  • Ollama (32B coder)    │
   │  • Pipelines orchestrator│ ◄────────────► │  • S3 sleep when idle    │
   │  • qwen2.5:1.5b (router) │  mesh VPN      │  • Wakes on demand       │
   │  • SQLite memory ledger  │                │                          │
   │  • WoL helper (host)     │                │                          │
   └─────────────┬────────────┘                └──────────────────────────┘
                 │  Tailscale
                 ▼
   ┌──────────────────────────┐
   │  Node Beta (always-on)   │
   │  Raspberry Pi 5, HAOS    │
   │                          │
   │  • Home Assistant        │
   │  • Sensor + actuator net │
   │  • Live in production    │
   └──────────────────────────┘
```

Node Alpha is the orchestrator. It runs Open WebUI, an Open WebUI Pipelines container with the routing logic, a small CPU-bound model for general queries, and the memory subsystem.

Node Beta is the home-automation node, a Raspberry Pi 5 (8 GB) running Home Assistant OS (HAOS). It is always-on because smart-home requests cannot tolerate the wake-up latency that Gamma requires, and the Pi's low idle-power draw makes always-on practical. Beta currently runs as a live standalone Home Assistant instance: temperature, humidity, and motion sensors drive rule-based actions, including motion-triggered lighting and humidity-triggered bathroom-fan control. The sensor network is being rolled out to the whole-home lighting integration, with heating control and power-monitoring telemetry to follow once installer work completes. What is not yet live is the integration with the orchestrator: the Open WebUI function bridging Alpha's `AUTOMATION` intent to Beta's running Home Assistant service API is the next major milestone. The routing path on Alpha is already in place.

Node Gamma is the heavy-compute specialist. It runs a 32B coder model on the GPU and is suspended (S3 sleep) when idle. The orchestrator wakes it on demand via Wake-on-LAN when a `CODING`, `DRAFT_PROPOSAL`, or (in upcoming releases) `VISION_OP` routing decision selects it.

The three nodes communicate over a Tailscale mesh VPN. Direct LAN routes are used when available; the VPN provides fallback connectivity.

---

## Implementation

### Wake-on-LAN bridge

The Pipelines orchestrator runs in a Docker container and needs to send Wake-on-LAN magic packets, which are UDP broadcasts. Several constraints complicate this. Docker bridge networks drop UDP broadcasts; host network mode resolves that but breaks the container's DNS resolution and exposes every port the container opens. The target hardware is also consumer-grade and did not expose Wake-on-LAN to the kernel reliably without driver-level adjustment on the GPU node.

The implemented solution is a systemd-socket-activated Wake-on-LAN helper running on the host. The container communicates with the helper via a Unix domain socket bind-mounted into the container. The helper validates each request's MAC address against an allow-list before sending the magic packet using `SO_BINDTODEVICE`, which binds the packet to the physical interface (without this, Tailscale's virtual interface captures the route).

The helper runs with `NoNewPrivileges=true`, `ProtectSystem=strict`, and a minimal capability bounding set (`CAP_NET_RAW`, `CAP_NET_BROADCAST`). The container runs as a regular UID with access only to the bind-mounted socket.

Diagnosis of the original Wake-on-LAN failure required investigation across six layers: BIOS power configuration, PCI root-port wakeup, consumer-grade network driver behaviour (the GPU node required driver-level adjustment to expose Wake-on-LAN to the kernel), systemd socket activation, Docker network namespace isolation, and Tailscale virtual-interface routing. Tools used included kernel documentation review, `tcpdump` packet capture, and isolated per-layer testing.

### Memory subsystem

A four-table SQLite store (`scratchpad`, `inventory`, `shopping_list`, `performance_logs`) with an FTS5 virtual table for full-text search across captured conversations. Triggers maintain consistency between the FTS index and the scratchpad table.

Design properties:

- Write-ahead logging (WAL) for concurrent reads alongside writes
- Parameterised SQL throughout; no string interpolation, no injection surface
- External-content FTS5 to avoid index duplication of row data
- Retention enforced by amortised pruning; every Nth write triggers a cleanup pass, removing the need for a background thread
- Multi-user namespacing via a `user_id` column for isolated household-member history
- Typed return values via dataclasses (`ScratchpadEntry`, `InventoryItem`, etc.)
- Context-managed connections with automatic commit on success and rollback on exception

### Routing logic

Request classification proceeds in three stages:

1. **Continuation detection.** `<!--JARVIS_ROUTE:...-->` markers from previous turns are parsed first. If the user is responding to a confirm or clarify prompt, the request is routed directly to the resolved intent.
2. **Heuristic scoring.** A regex-based classifier assigns confidence bands. Bands 9–10 are fast-pathed without an LLM call. Bands 7–8 prompt the user to confirm. Bands 1–6 prompt the user to clarify. Band 0 falls through to stage 3.
3. **LLM classifier fallback.** A constrained three-token call to the CPU model returns one of the known intent classes. Temperature is set to zero; output tokens are capped.

Intent classes currently handled: `GENERAL` (in-process on Alpha's CPU model), `AUTOMATION` (routing path established for Home Assistant on Beta; bridge function in flight), and `CODING` (Gamma's GPU model after Wake-on-LAN). Intent classifiers and routing tables also exist for `LIST_OP` (shopping and inventory operations against the local memory store on Alpha), `VISION_OP` (image-based queries such as plant identification or document OCR, planned for Gamma's vision pipeline), and `DRAFT_PROPOSAL` (code drafts on Gamma); the corresponding handlers are scheduled for upcoming releases.

### Security posture

- SSH is bound exclusively to the Tailscale interface; the LAN-side service is not exposed
- Public-key authentication only; password authentication is disabled
- Tailscale-native SSH is retained as a redundant access path
- All systemd units are sandboxed with capability bounding sets and read-only system protection
- Wake-on-LAN MAC allow-listing is enforced in the host helper

---

## Technology stack

| Layer | Components |
|---|---|
| Operating systems | Debian 12 (Alpha), Home Assistant OS (Beta), EndeavourOS (Gamma) |
| Containers | Docker, Docker Compose |
| Orchestration | Open WebUI Pipelines (Python 3.11) |
| Inference | Ollama, qwen2.5:1.5b (CPU), qwen2.5-coder:32b (GPU) |
| Home automation | Home Assistant OS on Beta; live sensor and actuator network |
| Memory | SQLite (WAL + FTS5), ChromaDB (provisioned) |
| Networking | Tailscale (WireGuard), systemd socket activation, Unix domain sockets |
| Hardening | systemd sandboxing, Linux capability bounding, MAC allow-listing |
| Tooling | Bash, tcpdump, Python 3.11 |

---

## Project status

| | |
|---|---|
| Version | v1.4.0-dev |
| Memory subsystem | Modular, in production |
| Heuristic classifier tests | 31/31 passing |
| Memory subsystem tests | 20/20 passing |
| Time-to-first-token (general queries) | < 3 seconds |
| Documented production incidents | 13 (all resolved) |
| Home Assistant on Beta | Live standalone; orchestrator bridge pending |

The orchestrator refactor and `LIST_OP` handler are currently in progress. The Home Assistant bridge (connecting the `AUTOMATION` intent path on Alpha to Beta's running HA service), ChromaDB consolidator, preference learning, episodic memory, and vision pipeline are scoped and pending.

---

## Testing

Two offline test suites ship with the repository. Neither requires Ollama, Tailscale, or network access. Memory tests run against a temporary SQLite file; classifier tests are pure functions. The only direct dependency is `pydantic`, listed in `requirements.txt`.

```bash
pip install -r requirements.txt
cd src
python3 -m jarvis.test_heuristics
python3 -m jarvis.test_memory
```

Expected result: 31/31 passing for the classifier and 20/20 passing for the memory subsystem.

---

## Roadmap

**In progress (v1.4.x)**

- Orchestrator refactor: split the routing module into intent-specific dispatchers
- `LIST_OP` handler: shopping list and inventory operations exposed to the chat surface

**Near-term (v1.5–v1.6)**

- Home Assistant bridge: Open WebUI function connecting the `AUTOMATION` intent on Alpha to Beta's running Home Assistant service
- ChromaDB consolidator: overnight summarisation of scratchpad entries into semantic memory
- Preference learning: per-user preference signal capture for routing adjustment
- Episodic memory: multi-turn context with explicit "remember this" hooks
- Power-aware scheduling: defer non-urgent work to off-peak, solar-generation, or otherwise-idle periods

**Longer-horizon**

- Vision pipeline: two-tier with `moondream2` on Alpha as a low-cost triage classifier and `qwen3-vl-8b` on Gamma as the high-resolution specialist, supporting plant identification, document image OCR, and other image-input intents
- Document store: full-text and semantic retrieval over user-supplied documents
- Calendar and reminder integration with the memory subsystem
- Local STT/TTS: wake-word interface using Whisper.cpp and Piper
- ESP32 sensor mesh: environmental signals as additional routing inputs

**Explicit non-goals**

- Cloud LLM fallbacks: incompatible with the project's privacy and locality requirements
- Multi-tenant SaaS: the `user_id` column supports household-scale use only
- APScheduler: systemd timers achieve equivalent scheduling with less overhead
- Vector-only memory: SQLite + FTS5 remains the primary recall path for inspectability

---

## Repository layout

```
src/
├── jarvis_prime.py             # Pipeline entry point
└── jarvis/
    ├── jarvis_config.py        # Pydantic Valves, IntentSource enum, Decision dataclass
    ├── orchestrator.py         # Routing coordinator
    ├── heuristics.py           # Regex classifier (31 tests)
    ├── executor.py             # Ollama dispatcher and FileAgent
    ├── wol.py                  # WoL client (Unix socket to host helper)
    ├── system_context.py       # World-state injection
    ├── test_heuristics.py
    ├── test_memory.py
    └── memory/                 # Modular memory package
        ├── __init__.py         # MemoryLedger facade
        ├── _base.py            # DatabaseManager (WAL, FK, context manager)
        ├── scratchpad.py       # Verbatim ledger, FTS5, retention
        ├── living_state.py     # Inventory and ShoppingList
        └── performance.py      # PerformanceLog with summary statistics
```

---

## Development context

This project was developed by a single author using AI-assisted code generation tools (Claude, ChatGPT, Gemini). Architectural design, integration, debugging, and operational decisions were made by the author. Generated code was reviewed before integration and validated through the included test suites (51 cases across two modules).

---

## Licence

MIT. See `LICENSE`.

## Acknowledgements

The project builds on open-source components including Ollama, Tailscale, Open WebUI, Home Assistant, SQLite, ChromaDB, and Docker. Code drafting was assisted by Claude, ChatGPT, and Gemini.
