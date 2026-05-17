import os, logging
from typing import Tuple
from .jarvis_config import Decision, IntentSource, Valves
from .heuristics import HeuristicClassifier
from .routing.worker_health import is_gamma_online
from .routing.telemetry import log_telemetry
from .routing.messages import build_confirmation_message, build_clarification_message
from .routing.continuation import detect_pending_route, parse_clarify_choice, evaluate_reply
from .routing.decision import build_decision
from .routing.llm_classifier import llm_classify
from .routing.handlers.list_op import handle_list_op

logger = logging.getLogger("JarvisOrchestrator")

class MockCategory:
    def active(self): return []
    def list_all(self, location=None): return []
    def set(self, item, val): pass
    def add(self, item, quantity=None, urgent=False): pass
    def complete(self, item): pass
    def get(self, item): return 0

class MockLedger:
    shopping = MockCategory()
    inventory = MockCategory()

class _Router:
    def __init__(self, valves: Valves):
        self.valves = valves
        self.heuristics = HeuristicClassifier()
        self.ledger = MockLedger()
        self.log_path = "/app/pipelines/data"
        self.training_log = os.path.join(self.log_path, "intent_training.jsonl")
        os.makedirs(self.log_path, exist_ok=True)

    def dynamic_route(self, messages: list) -> Tuple[Decision, float]:
        last_msg = str(messages[-1].get("content", "")) if messages else ""
        gamma_status = is_gamma_online(self.valves.GPU_OLLAMA_URL, self.valves.GAMMA_PING_TIMEOUT_S)
        pending = detect_pending_route(messages)
        
        if pending is not None:
            if pending["state"] == "confirm":
                reply = evaluate_reply(last_msg)
                if reply == "affirmative": return self._finalize(pending["intent"], gamma_status, "heuristic_confirmed", 1.0, last_msg, None)
                if reply == "negative": return self._do_llm_fallback(last_msg, gamma_status)
            elif pending["state"] == "clarify":
                chosen = parse_clarify_choice(last_msg)
                if chosen: return self._finalize(chosen, gamma_status, "heuristic_clarified", 1.0, last_msg, None)

        h = self.heuristics.score(last_msg)

        if h.intent == IntentSource.LIST_OP:
            reply = handle_list_op(last_msg, self.ledger)
            if reply:
                decision = Decision(source=h.intent, model=self.valves.CPU_MODEL, ollama_url=self.valves.CPU_OLLAMA_URL, is_gpu=False, method="heuristic_list_op", confidence=h.score/10, short_circuit_message=reply)
                return decision, h.score/10

        if h.is_fast_path: return self._finalize(h.intent, gamma_status, f"heuristic_fastpath_{h.intent.value}", h.score/10, last_msg, h)
        if h.needs_confirm:
            msg = build_confirmation_message(h)
            return Decision(source=h.intent, model=self.valves.CPU_MODEL, ollama_url=self.valves.CPU_OLLAMA_URL, is_gpu=False, method="heuristic_confirm_pending", confidence=h.score/10, short_circuit_message=msg), h.score/10
        if h.needs_clarification:
            msg = build_clarification_message(h)
            return Decision(source=h.intent, model=self.valves.CPU_MODEL, ollama_url=self.valves.CPU_OLLAMA_URL, is_gpu=False, method="heuristic_clarify_pending", confidence=h.score/10, short_circuit_message=msg), h.score/10

        return self._do_llm_fallback(last_msg, gamma_status)

    def _do_llm_fallback(self, msg: str, gamma: bool) -> Tuple[Decision, float]:
        intent = llm_classify(msg, self.valves)
        meth = "dynamic_gpu_coding" if intent == IntentSource.CODING else "dynamic_automation" if intent == IntentSource.AUTOMATION else "dynamic_general"
        return self._finalize(intent, gamma, meth, 1.0, msg, None)

    def _finalize(self, intent, gamma, method, conf, msg, h) -> Tuple[Decision, float]:
        dec = build_decision(self.valves, intent, gamma, method, conf, h)
        log_telemetry(self.training_log, msg, intent.value, gamma, dec.method, h, dec)
        return dec, conf
