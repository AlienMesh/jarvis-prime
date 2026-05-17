from ..jarvis_config import IntentSource
from ..heuristics import HeuristicResult

def build_confirmation_message(h: HeuristicResult) -> str:
    intent_label = {
        IntentSource.CODING: "**coding** task -> Node Gamma (RTX 3090 Ti)",
        IntentSource.AUTOMATION: "**automation** request -> Node Alpha + Home Assistant",
        IntentSource.GENERAL: "**general** chat -> Node Alpha",
    }[h.intent]
    rules_str = ", ".join(h.matched_rules[:4]) if h.matched_rules else "weak signal"
    return (
        f"This looks like a {intent_label} (confidence {h.score}/10, signals: {rules_str}).\n\n"
        f"Reply **yes** to proceed, or rephrase if I read it wrong.\n\n"
        f"<!--JARVIS_ROUTE:confirm:{h.intent.value}-->"
    )

def build_clarification_message(h: HeuristicResult) -> str:
    return (
        f"I picked up mixed signals (confidence {h.score}/10). Which fits best?\n\n"
        f"- **(a)** coding / scripting\n"
        f"- **(b)** home automation\n"
        f"- **(c)** general chat\n\n"
        f"Reply with a letter or the word.\n\n"
        f"<!--JARVIS_ROUTE:clarify:{h.intent.value}-->"
    )
