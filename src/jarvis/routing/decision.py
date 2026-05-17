from typing import Optional
from ..jarvis_config import Decision, IntentSource, Valves
from ..heuristics import HeuristicResult

def build_decision(valves: Valves, intent: IntentSource, gamma_status: bool, method: str, confidence: float, heuristic: Optional[HeuristicResult]) -> Decision:
    target_model = valves.CPU_MODEL
    target_url = valves.CPU_OLLAMA_URL
    is_gpu = False
    requires_wake = False
    final_method = method
    fallback_model = None
    fallback_url = None

    if intent == IntentSource.CODING:
        if gamma_status:
            target_model = valves.GPU_MODEL
            target_url = valves.GPU_OLLAMA_URL
            is_gpu = True
        elif valves.WOL_ENABLED:
            target_model = valves.GPU_MODEL
            target_url = valves.GPU_OLLAMA_URL
            is_gpu = True
            requires_wake = True
            fallback_model = valves.CPU_MODEL
            fallback_url = valves.CPU_OLLAMA_URL
            final_method = method.replace("fastpath_coding", "fastpath_coding_wake") if "fastpath_coding" in method else f"{method}_wake"
        else:
            final_method = method.replace("fastpath", "fastpath_cpu_fallback") if "fastpath" in method else f"{method}_cpu_fallback"

    return Decision(
        source=intent,
        model=target_model,
        ollama_url=target_url,
        is_gpu=is_gpu,
        method=final_method,
        confidence=confidence,
        requires_wake=requires_wake,
        fallback_model=fallback_model,
        fallback_url=fallback_url,
    )
