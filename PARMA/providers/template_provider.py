"""Template for writing a custom PARMA AI provider adapter (<100 lines).

Copy this file into ~/.parma/providers/my_provider.py, change `id` and `name`,
and implement `send_turn` using only Python's standard library (urllib.request).
Files in ~/.parma/providers/ are never overwritten when you update PARMA.
"""

from __future__ import annotations

import urllib.request
from typing import Any, Dict, List, Optional

from PARMA.core.plan_schema import extract_plan_from_response
from PARMA.providers.base import BaseProvider, build_user_agent, http_json_request


class CustomTemplateProvider(BaseProvider):
    """Example adapter stub for any custom or self-hosted REST AI API."""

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
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Send one prompt turn to your custom REST endpoint and parse the JSON plan."""
        endpoint = str(config.get("endpoint_url", "")).strip()
        api_key = str(config.get("api_key", "")).strip()
        model = str(config.get("model", "")).strip()
        if not endpoint:
            raise ValueError("Set 'endpoint_url' in PARMA Settings for this custom provider.")

        # Adapt the payload and auth headers to match your target REST API.
        user_prompt = messages[-1]["content"] if messages else ""
        payload = {
            "model": model,
            "system": system_prompt,
            "context": context,
            "prompt": user_prompt,
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": build_user_agent(),
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        data, status_code = http_json_request(
            urllib.request.urlopen,
            endpoint,
            headers=headers,
            method="POST",
            body=payload,
            timeout=60,
            provider_label=self.name,
        )

        # Extract the text field returned by your API and parse the PARMA JSON plan.
        raw_text = str(data.get("text") or data.get("reply") or "")
        reply, plan = extract_plan_from_response(raw_text)
        return {"reply": reply, "plan": plan, "raw_meta": {"model": model, "status": status_code}}
