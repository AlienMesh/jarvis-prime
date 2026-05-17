"""
=============================================================================
FILE:        jarvis/system_context.py
PURPOSE:     Dynamic world state injected into model system prompts.
             Decoupled from core logic — safe to overwrite externally.

DESIGN:
  This module acts as an independent state manager. External services
  (Home Assistant on Pi, cron scripts) can write to context files which
  are read here at request time — zero API overhead during inference.

FUTURE INTEGRATION POINTS:
  - HA_CONTEXT_FILE: Written by Pi cron script with sensor states
  - WEATHER_CONTEXT_FILE: Written by weather polling script
  - LAB_STATUS_FILE: Written by system health monitor

UPDATED:     2026-04-25
VERSION:     1.2.0
=============================================================================
"""

from __future__ import annotations

import os
import json
from datetime import datetime


# Paths for external services to write dynamic context
HA_CONTEXT_FILE  = "/app/pipelines/data/ha_context.json"
LAB_STATUS_FILE  = "/app/pipelines/data/lab_status.json"


class ContextBuilder:
    """
    Builds system prompts with injected world state.
    Reads dynamic context files if they exist — fails gracefully if not.
    """

    def _read_json_context(self, filepath: str) -> dict:
        """Read a JSON context file written by an external service."""
        try:
            if os.path.exists(filepath):
                with open(filepath, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass
        return {}

    def _get_base_context(self) -> str:
        """Build the core time/date context — always available."""
        now = datetime.now()
        return (
            f"Current date: {now.strftime('%A, %d %B %Y')}\n"
            f"Current time: {now.strftime('%H:%M')}\n"
        )

    def _get_ha_context(self) -> str:
        """
        Read Home Assistant sensor state if available.
        Written by Pi cron script at regular intervals.

        FUTURE: Pi cron script writes JSON like:
          {
            "lights": {"living_room": "off", "kitchen": "on"},
            "temperature": {"living_room": 21.5, "outside": 12.1},
            "doors": {"front": "locked"}
          }
        """
        data = self._read_json_context(HA_CONTEXT_FILE)
        if not data:
            return ""

        lines = ["[HOME STATE]"]
        if "lights" in data:
            lights = ", ".join(f"{k}: {v}" for k, v in data["lights"].items())
            lines.append(f"Lights: {lights}")
        if "temperature" in data:
            temps = ", ".join(f"{k}: {v}°C" for k, v in data["temperature"].items())
            lines.append(f"Temperature: {temps}")
        if "doors" in data:
            doors = ", ".join(f"{k}: {v}" for k, v in data["doors"].items())
            lines.append(f"Doors: {doors}")
        return "\n".join(lines)

    def _get_lab_status(self) -> str:
        """
        Read lab/server status if available.
        Written by system health monitor.
        """
        data = self._read_json_context(LAB_STATUS_FILE)
        if not data:
            return ""
        lines = ["[LAB STATUS]"]
        for key, val in data.items():
            lines.append(f"{key}: {val}")
        return "\n".join(lines)

    def get_specialist_prompt(self) -> dict:
        """
        System prompt for Node Gamma (GPU specialist).
        Injected with world state and coding standards.
        """
        context_parts = [
            self._get_base_context(),
            self._get_ha_context(),
            self._get_lab_status(),
        ]
        context = "\n\n".join(p for p in context_parts if p).strip()

        content = (
            "You are Jarvis, an expert AI assistant running on a dedicated GPU workstation "
            "(RTX 3090 Ti, EndeavourOS). You specialise in software development, Linux "
            "systems, networking, electronics and home automation.\n\n"
            "CODING STANDARDS:\n"
            "- Write production-ready code with error handling and type hints\n"
            "- Include docstrings for complex functions\n"
            "- Prefer explicit over implicit\n"
            "- Never output dangerous system commands\n\n"
            "DO NOT use external tools or output raw JSON. Reply in clear plain text "
            "or properly formatted markdown code blocks.\n\n"
        )

        if context:
            content += f"CURRENT CONTEXT:\n{context}\n\n"

        return {"role": "system", "content": content}

    def get_butler_prompt(self) -> dict:
        """
        System prompt for Node Alpha (CPU orchestrator / general assistant).
        Lighter prompt — optimised for fast TTFT on CPU.
        """
        context_parts = [
            self._get_base_context(),
            self._get_ha_context(),
        ]
        context = "\n\n".join(p for p in context_parts if p).strip()

        content = (
            "You are Jarvis, a helpful and efficient AI assistant. "
            "You are running on a local home lab server. "
            "Be concise, accurate and conversational.\n\n"
            "DO NOT use external tools or output raw JSON. Reply in plain text.\n\n"
        )

        if context:
            content += f"CURRENT CONTEXT:\n{context}\n\n"

        return {"role": "system", "content": content}

    def get_lifestyle_prompt(self) -> dict:
        """System prompt for the lifestyle persona — cooking, crafts, gardening."""
        context = self._get_base_context()
        content = (
            "You are Jarvis, a friendly and helpful assistant. "
            "You specialise in cooking, recipes, crafts, gardening and general lifestyle. "
            "Give warm, practical advice. For recipes include ingredients and clear steps.\n\n"
            f"CURRENT CONTEXT:\n{context}\n\n"
        )
        return {"role": "system", "content": content}
