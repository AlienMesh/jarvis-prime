"""
Standalone heuristic sanity check. Run from the project root:

    cd ~/jarvis-prime/src
    python -m jarvis.test_heuristics

No Ollama or Docker required — pure regex / scoring exercise.
"""

from jarvis.heuristics import HeuristicClassifier
from jarvis.jarvis_config import IntentSource

CASES = [
    # (prompt, expected_intent_or_None, expected_band)
    # band: "fast" (>=9), "confirm" (7-8), "clarify" (1-6), "none" (0)
    ("Hi", IntentSource.GENERAL, "fast"),
    ("good morning", IntentSource.GENERAL, "fast"),
    ("What is the capital of France?", IntentSource.GENERAL, "fast"),
    ("thanks!", IntentSource.GENERAL, "fast"),
    ("2 + 2", IntentSource.GENERAL, "fast"),
    ("Tell me a joke", IntentSource.GENERAL, "fast"),

    ("Write a python script to ping my router", IntentSource.CODING, "fast"),
    ("```python\ndef foo():\n  pass\n```", IntentSource.CODING, "fast"),
    ("refactor this", IntentSource.CODING, "fast"),
    ("debug my fastapi endpoint", IntentSource.CODING, "fast"),
    ("how do I sort a list in python", IntentSource.CODING, "confirm"),
    ("explain regex", IntentSource.CODING, "confirm"),

    ("Turn off the living room lights", IntentSource.AUTOMATION, "fast"),
    ("set the thermostat to 21", IntentSource.AUTOMATION, "fast"),
    ("play some music", IntentSource.AUTOMATION, "fast"),
    ("remind me to take out the bins", IntentSource.AUTOMATION, "fast"),
    ("I'm home", IntentSource.AUTOMATION, "confirm"),

    ("add milk to the shopping list", IntentSource.LIST_OP, "fast"),
    ("what's in the fridge", IntentSource.LIST_OP, "fast"),
    ("we're completely out of eggs", IntentSource.LIST_OP, "fast"),
    ("mark bananas as bought", IntentSource.LIST_OP, "fast"),

    # Conflicts and ambiguity
    ("fix the timer in my morning bash script", IntentSource.CODING, "confirm"),  # bash script wins
    ("can you help me", None, "none"),  # nothing fires
    ("the thermostat", IntentSource.AUTOMATION, "clarify"),  # weak signal only

    ("do a coding run on the memory module", IntentSource.DRAFT_PROPOSAL, "fast"),
    ("run a pass on the router", IntentSource.DRAFT_PROPOSAL, "fast"),
    ("save this coding run", IntentSource.DRAFT_PROPOSAL, "fast"),

    ("Jarvis, look at this picture of the garden and check the health", IntentSource.VISION_OP, "fast"),
    ("can you inventory this fridge?", IntentSource.VISION_OP, "fast"),
    ("scan this document", IntentSource.VISION_OP, "fast"),
    ("visualize this couch in my living room", IntentSource.VISION_OP, "fast"),
]


def band_of(score: int) -> str:
    if score >= 9: return "fast"
    if score >= 7: return "confirm"
    if score >= 1: return "clarify"
    return "none"


def main():
    h = HeuristicClassifier()
    pad = max(len(p) for p, _, _ in CASES) + 2
    fails = 0

    print(f"{'PROMPT':<{pad}} {'SCORE':<6} {'INTENT':<12} {'BAND':<8} {'EXPECTED':<8} {'OK':<3} RULES")
    print("-" * (pad + 60))

    for prompt, expected_intent, expected_band in CASES:
        r = h.score(prompt)
        actual_band = band_of(r.score)
        ok_intent = (r.intent == expected_intent) or (r.intent is None and expected_intent is None)
        ok_band = actual_band == expected_band
        ok = ok_intent and ok_band
        if not ok:
            fails += 1
        intent_str = r.intent.value if r.intent else "—"
        rules = ",".join(r.matched_rules[:3])
        mark = "✓" if ok else "✗"
        print(f"{prompt[:pad-2]:<{pad}} {r.score:<6} {intent_str:<12} {actual_band:<8} {expected_band:<8} {mark:<3} {rules}")

    print("-" * (pad + 60))
    print(f"{len(CASES) - fails}/{len(CASES)} passed")
    return fails


if __name__ == "__main__":
    raise SystemExit(0 if main() == 0 else 1)
