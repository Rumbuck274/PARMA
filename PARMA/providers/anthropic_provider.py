"""Pure-stdlib Anthropic Claude Messages API adapter for PARMA.

Calls Anthropic's native /v1/messages endpoint using x-api-key authentication
and supports opt-in viewport screenshots via native base64 image blocks.
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PARMA.core.plan_schema import extract_plan_from_response
from PARMA.providers.base import BaseProvider, filter_cad_models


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
        models_url = endpoint[: -len("/messages")] + "/models" if endpoint.endswith("/messages") else "https://api.anthropic.com/v1/models"
        headers = {
            "Accept": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "User-Agent": "PARMA-Fusion-AddIn/0.1",
        }
        req = urllib.request.Request(models_url, headers=headers, method="GET")
        try:
            with self._urlopen(req, timeout=20) as resp:
                parsed = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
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
        return filter_cad_models(raw_models, preferred_default="claude-sonnet-4-20250514")

    def send_turn(
        self,
        messages: List[Dict[str, str]],
        context: Dict[str, Any],
        system_prompt: str,
        config: Dict[str, Any],
        image_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        endpoint = str(config.get("endpoint_url") or "https://api.anthropic.com/v1/messages").strip()
        api_key = str(config.get("api_key") or "").strip()
        if not api_key:
            raise ValueError("An Anthropic API key is required in PARMA Settings.")

        model = str(config.get("model") or "claude-sonnet-4-20250514").strip()
        max_tokens = max(256, int(config.get("max_tokens") or 4096))
        timeout = max(5, int(config.get("timeout_seconds") or 60))

        full_system = system_prompt
        if context:
            full_system += "\n\nCurrent Fusion context (JSON):\n" + json.dumps(context, ensure_ascii=False)

        api_messages: List[Dict[str, Any]] = []
        for idx, msg in enumerate(messages):
            role = "assistant" if msg.get("role") == "assistant" else "user"
            text = str(msg.get("content", ""))
            is_last_user = idx == len(messages) - 1 and role == "user"

            if is_last_user and image_path:
                img_file = Path(image_path)
                if img_file.exists() and img_file.is_file():
                    encoded = base64.b64encode(img_file.read_bytes()).decode("ascii")
                    api_messages.append(
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "image",
                                    "source": {
                                        "type": "base64",
                                        "media_type": "image/png",
                                        "data": encoded,
                                    },
                                },
                                {"type": "text", "text": text},
                            ],
                        }
                    )
                    continue

            api_messages.append({"role": role, "content": text})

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
            "anthropic-version": "2023-06-01",
            "User-Agent": "PARMA-Fusion-AddIn/0.1",
        }
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )

        try:
            with self._urlopen(req, timeout=timeout) as resp:
                raw_bytes = resp.read()
                status_code = getattr(resp, "status", 200)
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")[:400]
            except Exception:
                pass
            raise RuntimeError(f"Anthropic returned HTTP {exc.code}: {err_body or exc.reason}") from None
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Could not reach Anthropic endpoint: {exc.reason}") from None
        except TimeoutError:
            raise RuntimeError(f"Anthropic request timed out after {timeout} seconds.") from None

        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Anthropic returned invalid JSON: {exc}") from None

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
