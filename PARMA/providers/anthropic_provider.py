"""Pure-stdlib Anthropic Claude Messages API adapter for PARMA.

Calls Anthropic's native /v1/messages endpoint using x-api-key authentication
and supports opt-in viewport screenshots via native base64 image blocks.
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

# Anthropic API version header required by /v1/messages and /v1/models.
ANTHROPIC_API_VERSION = "2023-06-01"


class AnthropicProvider(BaseProvider):
    """Native Anthropic Claude adapter (/v1/messages)."""

    id = "anthropic"
    name = "Anthropic Claude"
    supports_vision = True
    config_schema = [
        {
            "key": "endpoint_url",
            "label": "Messages Endpoint URL",
            "type": "text",
            "secret": False,
            "default": "https://api.anthropic.com/v1/messages",
        },
        {
            "key": "api_key",
            "label": "Anthropic API Key",
            "type": "password",
            "secret": True,
            "default": "",
        },
        {
            "key": "model",
            "label": "Model Name",
            "type": "text",
            "secret": False,
            "default": "claude-sonnet-4-20250514",
        },
        {
            "key": "max_tokens",
            "label": "Max Output Tokens",
            "type": "number",
            "secret": False,
            "default": 4096,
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

    def list_models(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch available Claude models from /v1/models and filter to CAD-suitable LLMs."""
        api_key = str(config.get("api_key") or "").strip()
        if not api_key:
            return {
                "ok": False,
                "models": [],
                "total_fetched": 0,
                "filtered_out": 0,
                "message": "Enter your Anthropic API key to load available Claude models.",
            }

        endpoint = str(config.get("endpoint_url") or "https://api.anthropic.com/v1/messages").strip().rstrip("/")
        models_url = (
            endpoint[: -len("/messages")] + "/models"
            if endpoint.endswith("/messages")
            else "https://api.anthropic.com/v1/models"
        )
        headers = {
            "Accept": "application/json",
            "x-api-key": api_key,
            "anthropic-version": ANTHROPIC_API_VERSION,
            "User-Agent": build_user_agent(),
        }
        try:
            parsed, _ = http_json_request(
                self._urlopen,
                models_url,
                headers=headers,
                method="GET",
                timeout=20,
                provider_label="Anthropic",
            )
        except RuntimeError as exc:
            return {
                "ok": False,
                "models": [],
                "total_fetched": 0,
                "filtered_out": 0,
                "message": f"Could not fetch Anthropic models: {exc}",
            }

        raw_models = [
            {
                "id": str(item.get("id", "")),
                "label": str(item.get("display_name") or item.get("id", "")),
                "metadata": item,
            }
            for item in (parsed.get("data") or [])
            if isinstance(item, dict) and item.get("id")
        ]
        return filter_cad_models(
            raw_models,
            preferred_default="claude-sonnet-4-20250514",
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
        """Send one turn to Anthropic /v1/messages with optional reference image blocks."""
        endpoint = str(config.get("endpoint_url") or "https://api.anthropic.com/v1/messages").strip()
        api_key = str(config.get("api_key") or "").strip()
        if not api_key:
            raise ValueError("An Anthropic API key is required in PARMA Settings.")

        model = str(config.get("model") or "claude-sonnet-4-20250514").strip()
        max_tokens = safe_int(config.get("max_tokens"), default=4096, min_value=256)
        timeout = safe_int(config.get("timeout_seconds"), default=60, min_value=5)

        full_system = system_prompt
        if context:
            full_system += "\n\nCurrent Fusion context (JSON):\n" + json.dumps(context, ensure_ascii=False)

        media_items = [
            item
            for item in normalise_attachments(attachments=attachments, image_path=image_path)
            if item.get("kind") == "image"
        ]
        has_user_attachments = bool(attachments)
        api_messages: List[Dict[str, Any]] = []
        for idx, msg in enumerate(messages):
            role = "assistant" if msg.get("role") == "assistant" else "user"
            text = str(msg.get("content", ""))
            is_last_user = idx == len(messages) - 1 and role == "user"

            if is_last_user and media_items:
                blocks: List[Dict[str, Any]] = []
                for media_idx, item in enumerate(media_items, start=1):
                    if has_user_attachments or not item.get("is_viewport_screenshot"):
                        blocks.append({"type": "text", "text": format_attachment_context_label(item, media_idx)})
                    blocks.append(
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": item["mime_type"],
                                "data": item["data_base64"],
                            },
                        }
                    )
                blocks.append({"type": "text", "text": text})
                content_val: Any = blocks
            else:
                content_val = text

            # Anthropic requires strictly alternating user/assistant turns; merge consecutive
            # same-role text messages so retries after a failed turn never trigger HTTP 400.
            if api_messages and api_messages[-1]["role"] == role and isinstance(api_messages[-1]["content"], str) and isinstance(content_val, str):
                api_messages[-1]["content"] += "\n\n" + content_val
            else:
                api_messages.append({"role": role, "content": content_val})

        body = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": 0.2,
            "system": full_system,
            "messages": api_messages,
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "x-api-key": api_key,
            "anthropic-version": ANTHROPIC_API_VERSION,
            "User-Agent": build_user_agent(),
        }

        parsed, status_code = http_json_request(
            self._urlopen,
            endpoint,
            headers=headers,
            method="POST",
            body=body,
            timeout=timeout,
            provider_label="Anthropic",
        )

        blocks = parsed.get("content") or []
        text_parts = [
            str(block.get("text", ""))
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        raw_text = "\n".join(part for part in text_parts if part)
        reply, plan = extract_plan_from_response(raw_text)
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
