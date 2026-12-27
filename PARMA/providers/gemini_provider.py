"""Pure-stdlib Google Gemini REST API adapter for PARMA.

Calls Google's Generative Language API (:generateContent) using the
x-goog-api-key header (so keys are never placed in URLs) and supports opt-in
viewport screenshots via inline_data PNG parts.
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

DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"


class GeminiProvider(BaseProvider):
    """Native Google Gemini REST adapter (generativelanguage.googleapis.com)."""

    id = "google_gemini"
    name = "Google Gemini"
    supports_vision = True
    config_schema = [
        {
            "key": "base_url",
            "label": "API Base URL",
            "type": "text",
            "secret": False,
            "default": DEFAULT_GEMINI_BASE_URL,
        },
        {
            "key": "api_key",
            "label": "Gemini API Key",
            "type": "password",
            "secret": True,
            "default": "",
        },
        {
            "key": "model",
            "label": "Model Name",
            "type": "text",
            "secret": False,
            "default": "gemini-2.5-pro",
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
        """Fetch Gemini models via GET /models and filter out image/video/audio/embedding models."""
        api_key = str(config.get("api_key") or "").strip()
        if not api_key:
            return {
                "ok": False,
                "models": [],
                "total_fetched": 0,
                "filtered_out": 0,
                "message": "Enter your Gemini API key to load available CAD-suitable models.",
            }

        base_url = str(config.get("base_url") or DEFAULT_GEMINI_BASE_URL).strip().rstrip("/")
        models_url = f"{base_url}/models?pageSize=100"
        headers = {
            "Accept": "application/json",
            "x-goog-api-key": api_key,
            "User-Agent": build_user_agent(),
        }
        try:
            parsed, _ = http_json_request(
                self._urlopen,
                models_url,
                headers=headers,
                method="GET",
                timeout=20,
                provider_label="Google Gemini",
            )
        except RuntimeError as exc:
            return {
                "ok": False,
                "models": [],
                "total_fetched": 0,
                "filtered_out": 0,
                "message": f"Could not fetch Google Gemini models: {exc}",
            }

        raw_models = []
        for item in parsed.get("models") or []:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            # Gemini returns resource names like "models/gemini-2.5-pro"; strip the prefix.
            mid = str(item["name"]).removeprefix("models/")
            label = str(item.get("displayName") or mid)
            raw_models.append({"id": mid, "label": f"{label} ({mid})" if label != mid else mid, "metadata": item})

        return filter_cad_models(
            raw_models,
            preferred_default="gemini-2.5-pro",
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
        """Send one conversation turn to Gemini :generateContent with optional image/video parts."""
        base_url = str(config.get("base_url") or DEFAULT_GEMINI_BASE_URL).strip().rstrip("/")
        api_key = str(config.get("api_key") or "").strip()
        if not api_key:
            raise ValueError("A Google Gemini API key is required in PARMA Settings.")

        model = str(config.get("model") or "gemini-2.5-pro").strip()
        timeout = safe_int(config.get("timeout_seconds"), default=60, min_value=5)

        # Authenticate via x-goog-api-key header rather than ?key= query string so the
        # secret is never written to proxy logs or error messages.
        endpoint = f"{base_url}/models/{model}:generateContent"

        full_system = system_prompt
        if context:
            full_system += "\n\nCurrent Fusion context (JSON):\n" + json.dumps(context, ensure_ascii=False)

        media_items = normalise_attachments(attachments=attachments, image_path=image_path)
        has_user_attachments = bool(attachments)
        contents: List[Dict[str, Any]] = []
        for idx, msg in enumerate(messages):
            # Gemini uses "model" instead of "assistant" for assistant turns.
            role = "model" if msg.get("role") == "assistant" else "user"
            text = str(msg.get("content", ""))
            parts: List[Dict[str, Any]] = [{"text": text}]

            is_last_user = idx == len(messages) - 1 and role == "user"
            if is_last_user and media_items:
                for media_idx, item in enumerate(media_items, start=1):
                    # Preserve single viewport screenshot layout when no reference attachments exist.
                    if has_user_attachments or not item.get("is_viewport_screenshot"):
                        parts.append({"text": format_attachment_context_label(item, media_idx)})
                    parts.append(
                        {
                            "inline_data": {
                                "mime_type": item["mime_type"],
                                "data": item["data_base64"],
                            }
                        }
                    )

            contents.append({"role": role, "parts": parts})

        body = {
            "system_instruction": {"parts": [{"text": full_system}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.2},
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "x-goog-api-key": api_key,
            "User-Agent": build_user_agent(),
        }

        parsed, status_code = http_json_request(
            self._urlopen,
            endpoint,
            headers=headers,
            method="POST",
            body=body,
            timeout=timeout,
            provider_label="Google Gemini",
        )

        candidates = parsed.get("candidates") or []
        if not candidates:
            raise RuntimeError("Google Gemini response did not contain any candidates.")

        parts_out = candidates[0].get("content", {}).get("parts") or []
        raw_text = "\n".join(str(p.get("text", "")) for p in parts_out if isinstance(p, dict) and p.get("text"))
        reply, plan = extract_plan_from_response(raw_text)
        return {
            "reply": reply,
            "plan": plan,
            "raw_meta": {
                "provider": self.id,
                "status": status_code,
                "model": model,
                "usage": parsed.get("usageMetadata", {}),
            },
        }
