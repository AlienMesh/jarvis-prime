from typing import List, Optional

from pydantic import BaseModel, Field
from enum import Enum


class IntentSource(str, Enum):
    """Classification category of a user prompt, used by the Router."""
    GENERAL = "general"
    AUTOMATION = "automation"
    CODING = "coding"
    LIST_OP = "list_op"
    DRAFT_PROPOSAL = "draft_proposal"
    VISION_OP = "vision_op"

class Valves(BaseModel):
    # ---- Node Alpha (Orchestrator / Butler — Laptop CPU) ----
    CPU_MODEL: str = Field(
        default="qwen2.5:1.5b",
        description="Model used for fast intent routing and general chat.",
    )
    CPU_OLLAMA_URL: str = Field(
        default="http://ollama:11434",
        description="URL for Node Alpha via internal Docker network.",
    )

    # ---- Node Gamma (Specialist — Gaming PC GPU) ----
    GPU_MODEL: str = Field(
        default="qwen2.5-coder:32b",
        description="Heavy model used for coding and complex reasoning.",
    )
    GPU_OLLAMA_URL: str = Field(
        default="http://${GAMMA_TAILSCALE_IP}:11434",
        description="URL for Node Gamma via Tailscale.",
    )

    # ---- Wake-on-LAN ----
    # WoL is dispatched through a host-side helper at /run/jarvis-wol.sock
    # because Docker bridge networks drop UDP broadcasts. See wol.py.
    WOL_ENABLED: bool = Field(default=True)
    GAMMA_MAC: str = Field(default="${GAMMA_MAC}")
    # Subnet broadcast first (most reliable), global broadcast as fallback.
    # Do NOT add unicast addresses here — magic packets only work via
    # broadcast when the target NIC is asleep.
    WOL_BROADCASTS: List[str] = Field(default=["255.255.255.255"])
    WOL_MAX_WAIT_S: int = Field(default=120)
    WOL_POLL_INTERVAL_S: float = Field(default=2.0)

    # ---- Routing tunables ----
    CLASSIFIER_TIMEOUT_S: float = Field(default=4.0)
    GAMMA_PING_TIMEOUT_S: float = Field(default=1.0)

    # ---- Heuristic thresholds ----
    HEURISTIC_FAST_PATH_MIN: int = Field(
        default=9,
        description="Score >= this skips the LLM classifier entirely.",
    )
    HEURISTIC_CONFIRM_MIN: int = Field(
        default=7,
        description="Score in [confirm_min, fast_path_min) asks user to confirm.",
    )

    # ---- Memory & Living State ----
    MEMORY_ENABLED: bool = Field(default=True)
    MEMORY_LEDGER_PATH: str = Field(default="/app/pipelines/data/memory_ledger.db")
    MEMORY_CONSOLIDATION_INTERVAL_S: int = Field(default=21600)
    MEMORY_IDLE_THRESHOLD_S: int = Field(default=900)
    MEMORY_DYNAMIC_COMPRESSION: bool = Field(default=True)


class Decision(BaseModel):
    """Routing decision handed from the Router to the Executor."""
    source: IntentSource
    model: str
    ollama_url: str
    is_gpu: bool
    method: str
    confidence: float = 1.0
    short_circuit_message: Optional[str] = None
    requires_wake: bool = False
    fallback_model: Optional[str] = None
    fallback_url: Optional[str] = None
