import sys
import os
import json
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo


sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from jarvis.memory import MemoryLedger
from pydantic import BaseModel, Field


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("JarvisPrime")


class DummyValves(BaseModel):
    STATUS: str = Field(default="CRITICAL ERROR: Backend missing")


try:
    from jarvis.orchestrator import _Router
    from jarvis.executor import _Executor
    from jarvis.jarvis_config import Valves, Decision, IntentSource
    from jarvis.wol import wake_and_wait_stream
    logger.info("Jarvis logic modules imported successfully.")
    IMPORT_SUCCESS = True
except Exception as e:
    logger.error(f"Import Error: {e}")
    Valves = DummyValves
    _Router = _Executor = wake_and_wait_stream = None
    IMPORT_SUCCESS = False
    ERROR_MSG = str(e)


WOL_TELEMETRY_LOG = "/app/pipelines/data/intent_training.jsonl"


def _log_wol_outcome(decision, wake_result):
    """Append a wol_event row alongside the normal telemetry."""
    try:
        os.makedirs(os.path.dirname(WOL_TELEMETRY_LOG), exist_ok=True)
        with open(WOL_TELEMETRY_LOG, "a") as f:
            f.write(json.dumps({
                "timestamp": datetime.now(ZoneInfo("Europe/London")).isoformat(),
                "event": "wol_attempt",
                "routing_decision": decision.method,
                "wol_sent": wake_result.sent,
                "wol_succeeded": wake_result.awoke,
                "wol_elapsed_s": round(wake_result.elapsed_seconds, 2),
                "wol_packets_sent": wake_result.packets_sent,
                "wol_error": wake_result.error,
            }) + "\n")
    except Exception as e:
        logger.error(f"WoL telemetry logging failed: {e}")


class Pipeline:
    def __init__(self):
        self.name = "Jarvis Prime" if IMPORT_SUCCESS else "Jarvis (OFFLINE - ERROR)"
        self.valves = Valves()

        if IMPORT_SUCCESS:
            self.router = _Router(self.valves)
            self.executor = _Executor(self.valves)
        else:
            self.router = None
            self.executor = None
        self.memory = MemoryLedger()

    async def outlet(self, body: dict, user: dict) -> dict:
        """Fires after the LLM has completely finished generating its response."""
        try:
            messages = body.get("messages", [])
            if len(messages) >= 2:
                user_prompt = messages[-2].get("content", "")
                jarvis_response = messages[-1].get("content", "")
                session_id = body.get("chat_id", "unknown_session")

                # Extract user ID, fallback to 'default' if missing
                user_id = user.get("id", "default") if user else "default"

                self.memory.log_interaction(
                    session_id=session_id,
                    user_prompt=user_prompt,
                    jarvis_response=jarvis_response,
                    user_id=user_id
                )
        except Exception as e:
            print(f"⚠ Jarvis Memory Outlet Error: {e}")

        return body
    # Pure synchronous generator — required by Open WebUI's Starlette streaming.
    def pipe(self, user_message: str, model_id: str, messages: list, body: dict, **kwargs):
        if not IMPORT_SUCCESS:
            yield f"System Offline. The backend failed to load: {ERROR_MSG}"
            return

        full_messages = body.get("messages", messages)
        if not full_messages:
            yield "No messages found."
            return

        try:
            # 1. Routing Decision (Timed)
            t0 = time.time()
            decision, confidence = self.router.dynamic_route(full_messages)
            route_latency = (time.time() - t0) * 1000
            
            # Record how fast the router "thought"
            self.memory.log_performance("router", route_latency, decision.source)

            # 1b. Short-circuit: confirm/clarify round-trip
            if decision.short_circuit_message:
                yield decision.short_circuit_message
                return

            # 1c. Short-circuit: Direct SQL Operations
            # 1c. Direct SQL Operations: Shopping List
            if decision.source == IntentSource.LIST_OP:
                # For now, we take the whole message as the 'item'
                # We will add a proper parser in the next "Monster" iteration
                success = self.memory.add_to_shopping_list(item=user_message)
                if success:
                    yield f"✅ Added '{user_message}' to your shopping list."
                else:
                    yield "❌ I tried to add that to the list, but the database barked at me."
                return

            # 1d. WoL: stream wake status, then continue or fall back
            if decision.requires_wake:
                wake_result = None
                for status_str, result in wake_and_wait_stream(
                    mac=self.valves.GAMMA_MAC,
                    target_url=self.valves.GPU_OLLAMA_URL,
                    broadcasts=self.valves.WOL_BROADCASTS,
                    max_wait_s=self.valves.WOL_MAX_WAIT_S,
                    poll_interval_s=self.valves.WOL_POLL_INTERVAL_S,
                ):
                    yield status_str
                    if result is not None:
                        wake_result = result

                if wake_result is not None:
                    _log_wol_outcome(decision, wake_result)
                    if not wake_result.awoke and decision.fallback_model and decision.fallback_url:
                        decision.model = decision.fallback_model
                        decision.ollama_url = decision.fallback_url
                        decision.is_gpu = False
                        decision.method = decision.method + "_failed"

            # 2. Execution (Timed)
            t1 = time.time()
            result = self.executor.run_ollama(decision, full_messages)
            exec_latency = (time.time() - t1) * 1000
            
            # Record how fast the model "acted"
            self.memory.log_performance("executor", exec_latency, decision.source, f"model:{decision.model}")

            # 3. Streaming yield
            if isinstance(result, str):
                yield result
            else:
                for chunk in result:
                    if isinstance(chunk, bytes):
                        yield chunk.decode('utf-8')
                    else:
                        yield str(chunk)

        except Exception as e:
            logger.error(f"Pipeline Execution Error: {e}")
            yield f"\n\n[System Error: {str(e)}]"
