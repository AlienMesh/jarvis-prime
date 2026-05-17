"""
heuristics.py — Zero-latency intent classifier (Phase 4 prototype).

Sits in front of the LLM-based classifier in orchestrator.py. Returns a
confidence score 0-10 along with the candidate intent. The orchestrator
decides what to do with each band:

    score >= 9  -> fast-path, skip LLM entirely
    score 7-8   -> confirm with user before routing
    score 1-6   -> ask user to clarify between top candidates
    score == 0  -> fall through to LLM classifier (no signal at all)

Rule weights are intentionally conservative. Tune from intent_training.jsonl
once the corpus is large enough.
"""

import re
from dataclasses import dataclass, field
from typing import List, Optional

from .jarvis_config import IntentSource


@dataclass
class Rule:
    intent: IntentSource
    pattern: re.Pattern
    weight: int      # 1-10
    label: str       # for telemetry / debugging


@dataclass
class HeuristicResult:
    intent: Optional[IntentSource]
    score: int                       # 0-10
    matched_rules: List[str] = field(default_factory=list)
    runner_up_intent: Optional[IntentSource] = None
    runner_up_score: int = 0

    @property
    def is_fast_path(self) -> bool:
        return self.score >= 9 and self.intent is not None

    @property
    def needs_confirm(self) -> bool:
        return 7 <= self.score < 9 and self.intent is not None

    @property
    def needs_clarification(self) -> bool:
        return 0 < self.score < 7 and self.intent is not None

    @property
    def has_no_signal(self) -> bool:
        return self.score == 0


# ----------------------------------------------------------------------
# Rule set
# ----------------------------------------------------------------------
def _build_rules() -> List[Rule]:
    C = IntentSource.CODING
    A = IntentSource.AUTOMATION
    G = IntentSource.GENERAL
    L = IntentSource.LIST_OP
    D = IntentSource.DRAFT_PROPOSAL
    V = IntentSource.VISION_OP

    return [
        # ---- LIST_OP: strong (9-10) ----
        Rule(L, re.compile(r"\b(add|put|stick)\s+(.*?)\s+(on|to)\s+(the\s+)?(shopping\s+list|list|groceries)\b"), 10, "add_to_list"),
        Rule(L, re.compile(r"\b(we\s+are|we'?re|i'?m)\s+(completely\s+)?out\s+of\b"), 10, "out_of_stock"),
        Rule(L, re.compile(r"\b(what'?s\s+(on|in)\s+(my\s+|the\s+)?(shopping\s+list|fridge|cupboards?|pantry)|do\s+we\s+have\s+any)\b"), 10, "inventory_query"),
        Rule(L, re.compile(r"\b(i\s+bought|we\s+got|mark)\s+(.*?)\s+(as\s+bought|from\s+the\s+list)\b"), 9, "update_inventory"),

        # ---- LIST_OP: medium (7-8) ----
        Rule(L, re.compile(r"\b(shopping\s+list|groceries|fridge inventory)\b"), 8, "list_keyword"),

        # ---- CODING: strong (9-10) ----
        Rule(C, re.compile(r"```"), 10, "code_fence"),
        Rule(C, re.compile(
            r"\b(write|create|generate|build|make)\s+(a\s+|me\s+a\s+|an\s+)?"
            r"(python|javascript|js|typescript|ts|rust|go(lang)?|bash|shell|"
            r"sql|html|css|c\+\+|c#|java|ruby)\s+"
            r"(script|function|program|class|module|app|api|service)\b"
        ), 10, "verb_lang_artifact"),
        Rule(C, re.compile(r"\b(def|function|class|import|from)\s+\w+"), 10, "code_construct"),
        Rule(C, re.compile(r"\.(py|js|ts|rs|go|sh|sql|tsx|jsx|html|css|cpp|c|java|rb|yml|yaml|toml)\b"), 9, "file_ext"),
        Rule(C, re.compile(r"\b(refactor|debug|deploy|compile|unit ?test|lint|stack ?trace)\b"), 10, "code_verb"),

        # ---- CODING: medium (7-8) ----
        Rule(C, re.compile(
            r"\b(in|using)\s+(python|javascript|typescript|rust|go|bash|shell|sql)\b"
        ), 8, "in_lang"),
        Rule(C, re.compile(
            r"\b(python|bash|shell|sql)\s+(script|function|code|snippet|one[- ]liner)\b"
        ), 8, "lang_artifact"),
        Rule(C, re.compile(r"\b(regex|api endpoint|http request|docker(file|-compose)?|kubernetes|kubectl|systemd|cron(tab)?|nginx)\b"), 8, "tech_term"),
        Rule(C, re.compile(r"\b(react|django|flask|fastapi|express|next\.?js|vue|angular|svelte|tailwind|pytorch|tensorflow)\b"), 7, "framework"),
        Rule(C, re.compile(r"\b(exception|null pointer|segfault|stack overflow|memory leak|race condition)\b"), 8, "error_term"),

        # ---- DRAFT_PROPOSAL: strong (9-10) ----
        # ---- DRAFT_PROPOSAL: strong (9-10) ----
        # ---- CODING RUN: strong (9-10) ----
        Rule(D, re.compile(r"(?i)\b(coding run|do a run|run a pass)\b"), 10, "run_verb"),
        Rule(D, re.compile(r"(?i)\b(save this run|output run)\b"), 10, "save_run"),

        # ---- AUTOMATION: strong (9-10) ----
        Rule(A, re.compile(
            r"\bturn\s+(on|off|up|down)\s+(the\s+)?"
            r"(light|lights|lamp|lamps|fan|tv|heater|heating|ac|aircon|thermostat)\b"
        ), 10, "device_control"),
        Rule(A, re.compile(
            r"\bset\s+(the\s+)?(thermostat|temperature|alarm|timer|brightness|volume)\s+(to|for|at)\b"
        ), 10, "set_device"),
        Rule(A, re.compile(
            r"\b(living room|bedroom|kitchen|bathroom|office|hallway|garage)\s+"
            r"(light|lights|fan|tv|temperature|heating|ac)\b"
        ), 9, "room_device"),
        Rule(A, re.compile(r"\b(remind me to|set a reminder|schedule (a |an )?(meeting|reminder|alarm))\b"), 9, "reminder"),
        Rule(A, re.compile(r"\b(play|pause|skip|stop|resume)\s+(\w+\s+){0,2}(music|song|playlist|spotify|track)\b"), 9, "media"),
        Rule(A, re.compile(r"\b(i'?m\s+(home|leaving|going to bed|heading out)|good\s?night|wake me up)\b"), 8, "scene"),

        # ---- AUTOMATION: medium (5-6) ----
        Rule(A, re.compile(r"\b(thermostat|smart plug|smart bulb|home ?assistant|zigbee|z-?wave)\b"), 6, "device_noun"),

        # ---- GENERAL: strong (9-10) ----
        Rule(G, re.compile(r"^(hi|hello|hey|hiya|sup|yo|good\s+(morning|afternoon|evening|night))\b"), 10, "greeting"),
        Rule(G, re.compile(r"^how\s+(are\s+you|'?s\s+it\s+going|is\s+it\s+going)\b"), 10, "casual_check"),
        Rule(G, re.compile(r"^what\s+(is|are|was|were)\s+the\s+(capital|population|definition|meaning|history)\s+of\b"), 10, "factoid"),
        Rule(G, re.compile(r"^\s*\d+(\.\d+)?\s*[\+\-\*/x×]\s*\d+(\.\d+)?\s*\??\s*$"), 10, "math"),
        Rule(G, re.compile(r"\b(thanks|thank you|cheers|appreciate it|nice one)\b\s*[!\.]?$"), 9, "thanks"),
        Rule(G, re.compile(r"\btell me a\s+(joke|story|fact|riddle)\b"), 9, "casual_request"),

        # ---- GENERAL: medium (5-7) ----
        Rule(G, re.compile(r"^who\s+(is|was|were|are)\s+\w+"), 7, "who_question"),
        Rule(G, re.compile(r"^(why|when|where)\s+(is|was|did|do|does)\b"), 6, "wh_question"),

        # ---- VISION_OP: strong (9-10) ----
        Rule(V, re.compile(r"(?i)\b(look at|analyze|scan|what('s| is) in this( picture)?|check (the )?health)\b"), 10, "vision_verb"),
        Rule(V, re.compile(r"(?i)\b(inventory this( fridge)?|read (this )?(label|document)|visualize)\b"), 10, "vision_task"),

    ]

# ----------------------------------------------------------------------
# Classifier
# ----------------------------------------------------------------------
class HeuristicClassifier:
    def __init__(self):
        self.rules = _build_rules()

    def score(self, prompt: str) -> HeuristicResult:
        if not prompt or not prompt.strip():
            return HeuristicResult(intent=None, score=0)

        p = prompt.lower().strip()

        per_intent: dict = {i: [] for i in IntentSource}
        for rule in self.rules:
            if rule.pattern.search(p):
                per_intent[rule.intent].append((rule.weight, rule.label))

        intent_scores = {}
        intent_labels = {}
        for intent, hits in per_intent.items():
            if not hits:
                intent_scores[intent] = 0
                intent_labels[intent] = []
                continue
            weights_sorted = sorted([w for w, _ in hits], reverse=True)
            base = weights_sorted[0]
            bonus = min(2, len(weights_sorted) - 1)
            intent_scores[intent] = min(10, base + bonus)
            intent_labels[intent] = [label for _, label in hits]

        winner = max(intent_scores, key=intent_scores.get)
        best = intent_scores[winner]

        if best == 0:
            return HeuristicResult(intent=None, score=0)

        # Identify runner-up for conflict handling and clarification UX
        ranked = sorted(intent_scores.items(), key=lambda kv: kv[1], reverse=True)
        runner_up_intent = ranked[1][0] if len(ranked) > 1 and ranked[1][1] > 0 else None
        runner_up_score = ranked[1][1] if len(ranked) > 1 else 0

        # Conflict penalty: if top two are within 2, knock confidence down
        gap = best - runner_up_score
        if runner_up_score > 0 and gap <= 2:
            adjusted = max(1, best - 3)
            return HeuristicResult(
                intent=winner,
                score=adjusted,
                matched_rules=intent_labels[winner],
                runner_up_intent=runner_up_intent,
                runner_up_score=runner_up_score,
            )

        return HeuristicResult(
            intent=winner,
            score=best,
            matched_rules=intent_labels[winner],
            runner_up_intent=runner_up_intent,
            runner_up_score=runner_up_score,
        )
