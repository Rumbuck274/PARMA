"""Pure-stdlib native Ollama (/api/chat) local server adapter for PARMA.

Talks directly to Ollama's native chat endpoint (no API key required) with
stream=false and native base64 image array support for local vision models
such as llama3.2-vision or qwen2.5vl.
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

DEFAULT_OLLAMA_ENDPOINT = "http://127.0.0.1:11434/api/chat"


class OllamaNativeProvider(BaseProvider):
    """Native local Ollama adapter (http://127.0.0.1:11434/api/chat)."""

    id = "ollama_native"
    name = "Ollama Local (Native /api/chat)"
    supports_vision = True
    config_schema = [
        {
            "key": "endpoint_url",
            "label": "Ollama Chat Endpoint URL",
            "type": "text",
            "secret": False,
            "default": DEFAULT_OLLAMA_ENDPOINT,
        },
        {
            "key": "model",
            "label": "Local Model Name",
            "type": "text",
            "secret": False,
            "default": "qwen2.5-coder:7b",
        },
        {
            "key": "timeout_seconds",
            "label": "Request Timeout (seconds)",
            "type": "number",
            "secret": False,
            "default": 120,
        },
    ]

    def __init__(self, urlopen_fn: Optional[Callable[..., Any]] = None) -> None:
        self._urlopen = urlopen_fn or urllib.request.urlopen

    def list_models(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch locally pulled Ollama models from /api/tags and filter out embeddings."""
        endpoint = str(config.get("endpoint_url") or DEFAULT_OLLAMA_ENDPOINT).strip().rstrip("/")
        tags_url = (
            endpoint[: -len("/api/chat")] + "/api/tags"
            if endpoint.endswith("/api/chat")
            else "http://127.0.0.1:11434/api/tags"
        )
        headers = {"Accept": "application/json", "User-Agent": build_user_agent()}
        try:
            parsed, _ = http_json_request(
                self._urlopen,
                tags_url,
                headers=headers,
                method="GET",
                timeout=10,
                provider_label="Ollama",
            )
        except RuntimeError as exc:
            return {
                "ok": False,
                "models": [],
                "total_fetched": 0,
                "filtered_out": 0,
                "message": f"Could not reach local Ollama at '{tags_url}': {exc}",
            }

        raw_models = [
            {"id": str(item.get("name", "")), "label": str(item.get("name", "")), "metadata": item}
            for item in (parsed.get("models") or [])
            if isinstance(item, dict) and item.get("name")
        ]
        return filter_cad_models(
            raw_models,
            preferred_default="qwen2.5-coder:7b",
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
        """Send one non-streaming turn to local Ollama /api/chat."""
        endpoint = str(config.get("endpoint_url") or DEFAULT_OLLAMA_ENDPOINT).strip()
        model = str(config.get("model") or "qwen2.5-coder:7b").strip()
        timeout = safe_int(config.get("timeout_seconds"), default=120, min_value=5)

        api_messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        if context:
            api_messages.append(
                {
                    "role": "system",
                    "content": "Current Fusion context (JSON):\n" + json.dumps(context, ensure_ascii=False),
                }
            )

        media_items = [
            item
            for item in normalise_attachments(attachments=attachments, image_path=image_path)
            if item.get("kind") == "image"
        ]
        has_user_attachments = bool(attachments)
        for idx, msg in enumerate(messages):
            role = "assistant" if msg.get("role") == "assistant" else "user"
            content_text = str(msg.get("content", ""))
            entry: Dict[str, Any] = {"role": role, "content": content_text}
            is_last_user = idx == len(messages) - 1 and role == "user"
            # Ollama native vision accepts raw base64 strings in a per-message 'images' array.
            if is_last_user and media_items:
                entry["images"] = [item["data_base64"] for item in media_items]
                if has_user_attachments:
                    notes = [
                        format_attachment_context_label(item, media_idx)
                        for media_idx, item in enumerate(media_items, start=1)
                    ]
                    entry["content"] = content_text + "\n\nAttached reference media:\n" + "\n".join(notes)
            api_messages.append(entry)

        body = {
            "model": model,
            "messages": api_messages,
            "stream": False,
            "options": {"temperature": 0.2},
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": build_user_agent(),
        }

        parsed, status_code = http_json_request(
            self._urlopen,
            endpoint,
            headers=headers,
            method="POST",
            body=body,
            timeout=timeout,
            provider_label="Ollama",
        )

        raw_text = str(parsed.get("message", {}).get("content", ""))
        reply, plan = extract_plan_from_response(raw_text)
        return {
            "reply": reply,
            "plan": plan,
            "raw_meta": {
                "provider": self.id,
                "status": status_code,
                "model": parsed.get("model", model),
                "usage": {
                    "prompt_eval_count": parsed.get("prompt_eval_count"),
                    "eval_count": parsed.get("eval_count"),
                },
            },
        }
