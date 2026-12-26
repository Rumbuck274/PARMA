"""Pure-stdlib Cohere v2 Chat API adapter for PARMA."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from PARMA.core.plan_schema import extract_plan_from_response
from PARMA.providers.base import BaseProvider, filter_cad_models


class CohereProvider(BaseProvider):
    """Native Cohere v2 Chat adapter (https://api.cohere.com/v2/chat)."""

    id = "cohere"
    name = "Cohere (Command A / Command R+)"
    supports_vision = False
    config_schema = [
        {
            "key": "endpoint_url",
            "label": "Cohere v2 Chat Endpoint URL",
            "type": "text",
            "secret": False,
            "default": "https://api.cohere.com/v2/chat",
        },
        {
            "key": "api_key",
            "label": "Cohere API Key",
            "type": "password",
            "secret": True,
            "default": "",
        },
        {
            "key": "model",
            "label": "Model Name",
            "type": "text",
            "secret": False,
            "default": "command-a-03-2025",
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
        """Fetch Cohere chat-capable models from /v1/models?endpoint=chat."""
        api_key = str(config.get("api_key") or "").strip()
        if not api_key:
            return {
                "ok": False,
                "models": [],
                "total_fetched": 0,
                "filtered_out": 0,
                "message": "Enter your Cohere API key to load available models.",
            }

        models_url = "https://api.cohere.com/v1/models?endpoint=chat"
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {api_key}",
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
                "message": f"Could not fetch Cohere models: {exc}",
            }

        raw_models = [
            {"id": str(item.get("name", "")), "label": str(item.get("name", "")), "metadata": item}
            for item in (parsed.get("models") or [])
            if isinstance(item, dict) and item.get("name")
        ]
        return filter_cad_models(raw_models, preferred_default="command-a-03-2025")

    def send_turn(
        self,
        messages: List[Dict[str, str]],
        context: Dict[str, Any],
        system_prompt: str,
        config: Dict[str, Any],
        image_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        endpoint = str(config.get("endpoint_url") or "https://api.cohere.com/v2/chat").strip()
        api_key = str(config.get("api_key") or "").strip()
        if not api_key:
            raise ValueError("A Cohere API key is required in PARMA Settings.")

        model = str(config.get("model") or "command-a-03-2025").strip()
        timeout = max(5, int(config.get("timeout_seconds") or 60))

        api_messages: List[Dict[str, str]] = [{"role": "system", "content": system_prompt}]
        if context:
            api_messages.append(
                {
                    "role": "system",
                    "content": "Current Fusion context (JSON):\n" + json.dumps(context, ensure_ascii=False),
                }
            )
        for msg in messages:
            role = "assistant" if msg.get("role") == "assistant" else "user"
            api_messages.append({"role": role, "content": str(msg.get("content", ""))})

        body = {
            "model": model,
            "messages": api_messages,
            "temperature": 0.2,
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {api_key}",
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
            raise RuntimeError(f"Cohere returned HTTP {exc.code}: {err_body or exc.reason}") from None
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Could not reach Cohere endpoint: {exc.reason}") from None
        except TimeoutError:
            raise RuntimeError(f"Cohere request timed out after {timeout} seconds.") from None

        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Cohere returned invalid JSON: {exc}") from None

        content_blocks = parsed.get("message", {}).get("content") or []
        raw_text = "\n".join(
            str(block.get("text", ""))
            for block in content_blocks
            if isinstance(block, dict) and block.get("text")
        )
        reply, plan = extract_plan_from_response(raw_text)
        return {
            "reply": reply,
            "plan": plan,
            "raw_meta": {
                "provider": self.id,
                "status": status_code,
                "model": model,
                "usage": parsed.get("usage", {}),
            },
        }
