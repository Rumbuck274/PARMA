"""Pure-stdlib OpenAI-compatible REST adapter for cloud and local AI servers.

Works out of the box with OpenAI-compatible /chat/completions endpoints,
including local Ollama, LM Studio, vLLM, llama.cpp, LocalAI, and cloud APIs,
using only Python's standard library urllib.request.
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from PARMA.core.plan_schema import extract_plan_from_response
from PARMA.providers.base import (
    BaseProvider,
    build_user_agent,
    encode_image_base64,
    filter_cad_models,
    format_attachment_context_label,
    http_json_request,
    normalise_attachments,
    safe_int,
)


class OpenAICompatibleProvider(BaseProvider):
    """Reference adapter for OpenAI-compatible chat completion APIs."""

    id = "openai_compatible"
    name = "OpenAI-Compatible / Custom Local (LM Studio, vLLM, llama.cpp)"
    supports_vision = True
    default_endpoint = "http://127.0.0.1:11434/v1/chat/completions"
    models_endpoint = ""
    default_model = "qwen2.5-coder:7b"
    require_api_key = False
    config_schema = [
        {
            "key": "endpoint_url",
            "label": "Endpoint URL",
            "type": "text",
            "secret": False,
            "default": "http://127.0.0.1:11434/v1/chat/completions",
        },
        {
            "key": "api_key",
            "label": "API Key (optional for local servers)",
            "type": "password",
            "secret": True,
            "default": "",
        },
        {
            "key": "model",
            "label": "Model Name",
            "type": "text",
            "secret": False,
            "default": "qwen2.5-coder:7b",
        },
        {
            "key": "timeout_seconds",
            "label": "Request Timeout (seconds)",
            "type": "number",
            "secret": False,
            "default": 60,
        },
    ]

    def __init__(self, urlopen_fn: Optional[Callable[..., Any]] = None) -> None:
        self._urlopen = urlopen_fn or urllib.request.urlopen

    def extra_headers(self, config: Dict[str, Any]) -> Dict[str, str]:
        """Hook for subclasses needing provider-specific HTTP headers (e.g. OpenRouter)."""
        return {}

    def _derive_models_url(self, config: Dict[str, Any]) -> str:
        """Infer the companion GET /models URL from the configured chat completions URL."""
        if self.models_endpoint:
            return self.models_endpoint
        raw_endpoint = config.get("endpoint_url")
        if raw_endpoint is None:
            raw_endpoint = self.default_endpoint
        endpoint = str(raw_endpoint).strip().rstrip("/")
        if not endpoint:
            raise ValueError(f"Endpoint URL is required to fetch models for {self.name}.")
        if endpoint.endswith("/chat/completions"):
            return endpoint[: -len("/chat/completions")] + "/models"
        return endpoint + "/models"

    def list_models(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch available models via GET /models and filter to CAD-suitable LLMs."""
        api_key = str(config.get("api_key") or "").strip()
        if self.require_api_key and not api_key:
            return {
                "ok": False,
                "models": [],
                "total_fetched": 0,
                "filtered_out": 0,
                "message": f"Enter your API key for {self.name} to load available models.",
            }

        try:
            models_url = self._derive_models_url(config)
        except ValueError as exc:
            return {
                "ok": False,
                "models": [],
                "total_fetched": 0,
                "filtered_out": 0,
                "message": str(exc),
            }

        timeout = safe_int(config.get("timeout_seconds"), default=20, min_value=5, max_value=20)
        headers = {
            "Accept": "application/json",
            "User-Agent": build_user_agent(),
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        headers.update(self.extra_headers(config))

        try:
            parsed, _ = http_json_request(
                self._urlopen,
                models_url,
                headers=headers,
                method="GET",
                timeout=timeout,
                provider_label=self.name,
            )
        except RuntimeError as exc:
            return {
                "ok": False,
                "models": [],
                "total_fetched": 0,
                "filtered_out": 0,
                "message": f"Could not fetch models from {self.name}: {exc}",
            }

        items = parsed.get("data") if isinstance(parsed, dict) else parsed
        if not isinstance(items, list):
            items = []

        raw_models = []
        for item in items:
            if isinstance(item, str):
                raw_models.append({"id": item, "label": item, "metadata": {}})
            elif isinstance(item, dict) and item.get("id"):
                mid = str(item["id"])
                label = str(item.get("name") or mid)
                raw_models.append({"id": mid, "label": label, "metadata": item})

        return filter_cad_models(
            raw_models,
            preferred_default=self.default_model,
            provider_id=self.id,
            provider_supports_vision=bool(self.supports_vision),
        )

    def send_turn(
        self,
        messages: List[Dict[str, str]],
        context: Dict[str, Any],
        system_prompt: str,
        config: Dict[str, Any],
        image_path: Optional[str] = None,
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Send one chat completion turn and extract a plain-English reply + optional JSON plan."""
        raw_endpoint = config.get("endpoint_url")
        if raw_endpoint is None:
            raw_endpoint = self.default_endpoint
        endpoint = str(raw_endpoint).strip()
        if not endpoint:
            raise ValueError(f"Endpoint URL is required in PARMA Settings for {self.name}.")
        # Convenience: allow users to enter a base '.../v1' URL without '/chat/completions'.
        if endpoint.endswith("/v1"):
            endpoint = endpoint + "/chat/completions"

        model = str(config.get("model") or self.default_model).strip()
        api_key = str(config.get("api_key") or "").strip()
        if self.require_api_key and not api_key:
            raise ValueError(f"An API key is required in PARMA Settings for {self.name}.")

        timeout = safe_int(config.get("timeout_seconds"), default=60, min_value=5)

        api_messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        if context:
            context_text = "Current Fusion context (JSON):\n" + json.dumps(context, ensure_ascii=False)
            api_messages.append({"role": "system", "content": context_text})

        media_items = (
            normalise_attachments(attachments=attachments, image_path=image_path)
            if self.supports_vision
            else []
        )
        has_user_attachments = bool(attachments)
        for idx, msg in enumerate(messages):
            role = msg.get("role", "user")
            content = str(msg.get("content", ""))
            is_last_user = idx == len(messages) - 1 and role == "user"

            # Attach opt-in viewport screenshot and reference images/videos to the latest user message.
            if is_last_user and media_items:
                blocks: List[Dict[str, Any]] = [{"type": "text", "text": content}]
                for media_idx, item in enumerate(media_items, start=1):
                    if has_user_attachments or not item.get("is_viewport_screenshot"):
                        blocks.append({"type": "text", "text": format_attachment_context_label(item, media_idx)})
                    data_uri = f"data:{item['mime_type']};base64,{item['data_base64']}"
                    if item.get("kind") == "video":
                        blocks.append({"type": "video_url", "video_url": {"url": data_uri}})
                    else:
                        blocks.append({"type": "image_url", "image_url": {"url": data_uri}})
                api_messages.append({"role": "user", "content": blocks})
                continue

            api_messages.append({"role": role, "content": content})

        body = {
            "model": model,
            "messages": api_messages,
            "temperature": 0.2,
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": build_user_agent(),
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        headers.update(self.extra_headers(config))

        parsed, status_code = http_json_request(
            self._urlopen,
            endpoint,
            headers=headers,
            method="POST",
            body=body,
            timeout=timeout,
            provider_label=self.name,
        )

        choices = parsed.get("choices") or []
        if not choices:
            raise RuntimeError(f"{self.name} response did not contain any choices.")

        raw_content = choices[0].get("message", {}).get("content", "")
        if isinstance(raw_content, list):
            # Some OpenAI-compatible gateways return structured content blocks instead of a plain string.
            raw_content = "\n".join(
                str(part.get("text", "")) for part in raw_content if isinstance(part, dict)
            )

        reply, plan = extract_plan_from_response(str(raw_content or ""))
        return {
            "reply": reply,
            "plan": plan,
            "raw_meta": {
                "provider": self.id,
                "status": status_code,
                "model": parsed.get("model", model),
                "usage": parsed.get("usage", {}),
            },
        }
