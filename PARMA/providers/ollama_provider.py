"""Pure-stdlib native Ollama (/api/chat) local server adapter for PARMA.

Talks directly to Ollama's native chat endpoint (no API key required) with
stream=false and native base64 image array support for local vision models
such as llama3.2-vision or qwen2.5vl.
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
            "default": "http://127.0.0.1:11434/api/chat",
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
        endpoint = str(config.get("endpoint_url") or "http://127.0.0.1:11434/api/chat").strip().rstrip("/")
        tags_url = endpoint[: -len("/api/chat")] + "/api/tags" if endpoint.endswith("/api/chat") else "http://127.0.0.1:11434/api/tags"
        req = urllib.request.Request(tags_url, headers={"Accept": "application/json"}, method="GET")
        try:
            with self._urlopen(req, timeout=10) as resp:
                parsed = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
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
        return filter_cad_models(raw_models, preferred_default="qwen2.5-coder:7b")

    def send_turn(
        self,
        messages: List[Dict[str, str]],
        context: Dict[str, Any],
        system_prompt: str,
        config: Dict[str, Any],
        image_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        endpoint = str(config.get("endpoint_url") or "http://127.0.0.1:11434/api/chat").strip()
        model = str(config.get("model") or "qwen2.5-coder:7b").strip()
        timeout = max(5, int(config.get("timeout_seconds") or 120))

        api_messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        if context:
            api_messages.append(
                {
                    "role": "system",
                    "content": "Current Fusion context (JSON):\n" + json.dumps(context, ensure_ascii=False),
                }
            )

        for idx, msg in enumerate(messages):
            role = "assistant" if msg.get("role") == "assistant" else "user"
            entry: Dict[str, Any] = {"role": role, "content": str(msg.get("content", ""))}
            is_last_user = idx == len(messages) - 1 and role == "user"
            if is_last_user and image_path:
                img_file = Path(image_path)
                if img_file.exists() and img_file.is_file():
                    entry["images"] = [base64.b64encode(img_file.read_bytes()).decode("ascii")]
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
            raise RuntimeError(f"Ollama returned HTTP {exc.code}: {err_body or exc.reason}") from None
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Could not reach local Ollama server at '{endpoint}': {exc.reason}") from None
        except TimeoutError:
            raise RuntimeError(f"Ollama request timed out after {timeout} seconds.") from None

        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Ollama returned invalid JSON: {exc}") from None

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
