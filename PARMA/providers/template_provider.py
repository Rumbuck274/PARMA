"""Template for writing a custom PARMA AI provider adapter (<100 lines).

Copy this file into ~/.parma/providers/my_provider.py, change `id` and `name`,
and implement `send_turn` using only Python's standard library (urllib.request).
Files in ~/.parma/providers/ are never overwritten when you update PARMA.
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any, Dict, List, Optional

from PARMA.core.plan_schema import extract_plan_from_response
from PARMA.providers.base import BaseProvider


class CustomTemplateProvider(BaseProvider):
    """Example adapter stub for Gemini, Anthropic, or any custom REST API."""

    # Change `id` to a unique lowercase slug (the loader skips "template_example").
    id = "template_example"
    name = "Custom REST Provider (Template)"
    supports_vision = False
    config_schema = [
        {"key": "endpoint_url", "label": "API Endpoint URL", "type": "text", "secret": False, "default": ""},
        {"key": "api_key", "label": "API Key", "type": "password", "secret": True, "default": ""},
        {"key": "model", "label": "Model ID", "type": "text", "secret": False, "default": "gemini-2.5-pro"},
    ]

    def send_turn(
        self,
        messages: List[Dict[str, str]],
        context: Dict[str, Any],
        system_prompt: str,
        config: Dict[str, Any],
        image_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        endpoint = str(config.get("endpoint_url", "")).strip()
        api_key = str(config.get("api_key", "")).strip()
        model = str(config.get("model", "")).strip()
        if not endpoint:
            raise ValueError("Set 'endpoint_url' in PARMA Settings for this custom provider.")

        # Example: adapt the payload and auth headers to your target REST API.
        # - Anthropic: x-api-key header + anthropic-version header + {"model", "system", "messages"}
        # - Gemini REST: ?key=<api_key> or x-goog-api-key header + {"system_instruction", "contents"}
        user_prompt = messages[-1]["content"] if messages else ""
        payload = {
            "model": model,
            "system": system_prompt,
            "context": context,
            "prompt": user_prompt,
        }
        headers = {"Content-Type": "application/json", "User-Agent": "PARMA-Fusion-AddIn"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        # Extract the text field returned by your API and parse the PARMA JSON plan.
        raw_text = str(data.get("text") or data.get("reply") or "")
        reply, plan = extract_plan_from_response(raw_text)
        return {"reply": reply, "plan": plan, "raw_meta": {"model": model}}
