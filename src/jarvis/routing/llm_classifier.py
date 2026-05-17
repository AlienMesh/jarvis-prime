import requests
import logging
from ..jarvis_config import IntentSource, Valves

logger = logging.getLogger("JarvisLLMClassifier")

def llm_classify(last_message: str, valves: Valves) -> IntentSource:
    prompt = f"You are a routing engine. Classify the user input into exactly one category: AUTOMATION, CODING, or GENERAL. Reply with ONLY the word.\n\nUser Input: '{last_message}'\nCategory:"
    intent_detected = "GENERAL"
    try:
        res = requests.post(
            f"{valves.CPU_OLLAMA_URL}/api/generate",
            json={"model": valves.CPU_MODEL, "prompt": prompt, "stream": False, "options": {"temperature": 0.0, "num_predict": 3, "stop": ["\n", " "]}},
            timeout=valves.CLASSIFIER_TIMEOUT_S,
        )
        if res.status_code == 200:
            raw = res.json().get("response", "").strip().upper()
            if "CODING" in raw: intent_detected = "CODING"
            elif "AUTOMATION" in raw: intent_detected = "AUTOMATION"
    except Exception as e:
        logger.warning(f"Classification failed: {e}")
    return IntentSource(intent_detected.lower())
