import re
from typing import Optional
from ..jarvis_config import IntentSource

ROUTE_MARKER_RE = re.compile(r"<!--\s*JARVIS_ROUTE:(?P<state>confirm|clarify):(?P<intent>general|automation|coding)\s*-->")
AFFIRMATIVE_RE = re.compile(r"^\s*(yes|y|yeah|yep|sure|ok|okay|go|do it|proceed|confirmed?)[\s\.!]*$", re.IGNORECASE)
NEGATIVE_RE = re.compile(r"^\s*(no|n|nope|nah|don'?t|stop|cancel)[\s\.!]*$", re.IGNORECASE)

def detect_pending_route(messages: list) -> Optional[dict]:
    last_assistant = None
    for m in reversed(messages[:-1]):
        if m.get("role") == "assistant":
            last_assistant = m.get("content", "")
            break
    if not last_assistant:
        return None
    match = ROUTE_MARKER_RE.search(str(last_assistant))
    if not match:
        return None
    return {"state": match.group("state"), "intent": IntentSource(match.group("intent"))}

def parse_clarify_choice(reply: str) -> Optional[IntentSource]:
    r = reply.strip().lower()
    if not r: return None
    if r in ("a", "(a)", "a)"): return IntentSource.CODING
    if r in ("b", "(b)", "b)"): return IntentSource.AUTOMATION
    if r in ("c", "(c)", "c)"): return IntentSource.GENERAL
    if "coding" in r or "code" in r: return IntentSource.CODING
    if "automation" in r or "automate" in r: return IntentSource.AUTOMATION
    if "general" in r or "chat" in r: return IntentSource.GENERAL
    return None

def evaluate_reply(user_reply: str) -> str:
    if AFFIRMATIVE_RE.match(user_reply): return "affirmative"
    if NEGATIVE_RE.match(user_reply): return "negative"
    return "unknown"
