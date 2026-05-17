import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Optional
from ..jarvis_config import Decision
from ..heuristics import HeuristicResult

logger = logging.getLogger("JarvisTelemetry")

def log_telemetry(log_path: str, prompt: str, intent_predicted: str, gamma_online: bool, method: str, heuristic: Optional[HeuristicResult], decision: Optional[Decision] = None) -> None:
    try:
        entry = {
            "timestamp": datetime.now(ZoneInfo("Europe/London")).isoformat(),
            "prompt_preview": prompt[:200],
            "intent_predicted": intent_predicted,
            "gamma_online": gamma_online,
            "routing_decision": method,
            "model_used": decision.model if decision else None,
            "requires_wake": decision.requires_wake if decision else False,
            "heuristic_score": heuristic.score if heuristic else None,
            "heuristic_rules": heuristic.matched_rules if heuristic else None,
            "heuristic_runner_up": heuristic.runner_up_intent.value if (heuristic and heuristic.runner_up_intent) else None,
            "heuristic_runner_up_score": heuristic.runner_up_score if heuristic else None,
        }
        with open(log_path, "a") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception as e:
        logger.error(f"Telemetry logging failed: {e}")
