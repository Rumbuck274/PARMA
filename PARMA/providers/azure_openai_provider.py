"""Pure-stdlib Azure OpenAI Service REST adapter for PARMA.

Builds the Azure deployment URL format and authenticates via the native
'api-key' header rather than 'Authorization: Bearer'.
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

DEFAULT_AZURE_API_VERSION = "2024-10-21"


class AzureOpenAIProvider(BaseProvider):
    """Native Azure OpenAI Service deployment adapter."""

    id = "azure_openai"
    name = "Azure OpenAI Service"
    supports_vision = True
    config_schema = [
        {
            "key": "resource_endpoint",
            "label": "Azure Resource Endpoint (e.g. https://my-resource.openai.azure.com)",
            "type": "text",
            "secret": False,
            "default": "",
        },
        {
            "key": "deployment",
            "label": "Deployment Name",
            "type": "text",
            "secret": False,
            "default": "gpt-4o",
        },
        {
            "key": "api_version",
            "label": "API Version",
            "type": "text",
            "secret": False,
            "default": DEFAULT_AZURE_API_VERSION,
        },
        {
            "key": "api_key",
            "label": "Azure OpenAI API Key",
            "type": "password",
            "secret": True,
            "default": "",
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
        """Fetch CAD-suitable models from an Azure OpenAI resource."""
        resource = str(config.get("resource_endpoint") or "").strip().rstrip("/")
        api_version = str(config.get("api_version") or DEFAULT_AZURE_API_VERSION).strip()
        api_key = str(config.get("api_key") or "").strip()
        if not resource or not api_key:
            return {
                "ok": False,
                "models": [],
                "total_fetched": 0,
                "filtered_out": 0,
                "message": "Enter your Azure Resource Endpoint and API key to list models.",
            }

        models_url = f"{resource}/openai/models?api-version={api_version}"
        headers = {
            "Accept": "application/json",
            "api-key": api_key,
            "User-Agent": build_user_agent(),
        }
        try:
            parsed, _ = http_json_request(
                self._urlopen,
                models_url,
                headers=headers,
                method="GET",
                timeout=20,
                provider_label="Azure OpenAI",
            )
        except RuntimeError as exc:
            return {
                "ok": False,
                "models": [],
                "total_fetched": 0,
                "filtered_out": 0,
                "message": f"Could not list Azure OpenAI models ({exc}). Enter your Azure Deployment Name directly.",
            }

        raw_models = [
            {"id": str(item.get("id", "")), "label": str(item.get("id", "")), "metadata": item}
            for item in (parsed.get("data") or [])
            if isinstance(item, dict) and item.get("id")
        ]
        return filter_cad_models(
            raw_models,
            preferred_default=str(config.get("deployment") or "gpt-4o"),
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
        """Send one chat completion turn to an Azure OpenAI deployment."""
        resource = str(config.get("resource_endpoint") or "").strip().rstrip("/")
        deployment = str(config.get("deployment") or "").strip()
        api_version = str(config.get("api_version") or DEFAULT_AZURE_API_VERSION).strip()
        api_key = str(config.get("api_key") or "").strip()
        timeout = safe_int(config.get("timeout_seconds"), default=60, min_value=5)

        if not resource or not deployment:
            raise ValueError("Azure OpenAI requires both 'resource_endpoint' and 'deployment' in PARMA Settings.")
        if not api_key:
            raise ValueError("An Azure OpenAI API key is required in PARMA Settings.")

        endpoint = f"{resource}/openai/deployments/{deployment}/chat/completions?api-version={api_version}"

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
            role = msg.get("role", "user")
            content = str(msg.get("content", ""))
            is_last_user = idx == len(messages) - 1 and role == "user"
            if is_last_user and media_items:
                blocks: List[Dict[str, Any]] = [{"type": "text", "text": content}]
                for media_idx, item in enumerate(media_items, start=1):
                    if has_user_attachments or not item.get("is_viewport_screenshot"):
                        blocks.append({"type": "text", "text": format_attachment_context_label(item, media_idx)})
                    blocks.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{item['mime_type']};base64,{item['data_base64']}"},
                        }
                    )
                api_messages.append({"role": "user", "content": blocks})
                continue
            api_messages.append({"role": role, "content": content})

        body = {"messages": api_messages, "temperature": 0.2}
        # Azure OpenAI authenticates using the 'api-key' header rather than Bearer auth.
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "api-key": api_key,
            "User-Agent": build_user_agent(),
        }

        parsed, status_code = http_json_request(
            self._urlopen,
            endpoint,
            headers=headers,
            method="POST",
            body=body,
            timeout=timeout,
            provider_label="Azure OpenAI",
        )

        choices = parsed.get("choices") or []
        if not choices:
            raise RuntimeError("Azure OpenAI response did not contain any choices.")

        raw_content = choices[0].get("message", {}).get("content", "")
        if isinstance(raw_content, list):
            # Support structured content arrays if returned by newer Azure deployments.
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
                "model": parsed.get("model", deployment),
                "usage": parsed.get("usage", {}),
            },
        }
