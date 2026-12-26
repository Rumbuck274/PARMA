"""Pure-stdlib OpenAI-compatible REST adapter for cloud and local AI servers.

Works out of the box with OpenAI-compatible /chat/completions endpoints,
including local Ollama, LM Studio, vLLM, llama.cpp, LocalAI, and cloud APIs,
using only Python's standard library urllib.request.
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
        """Hook for subclasses needing provider-specific HTTP headers."""
        return {}

    def _derive_models_url(self, config: Dict[str, Any]) -> str:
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
        if endpoint.endswith("/v1"):
            return endpoint + "/models"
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

        models_url = self._derive_models_url(config)
        timeout = min(20, max(5, int(config.get("timeout_seconds") or 20)))
        headers = {
            "Accept": "application/json",
            "User-Agent": "PARMA-Fusion-AddIn/0.1",
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        headers.update(self.extra_headers(config))

        req = urllib.request.Request(models_url, headers=headers, method="GET")
        try:
            with self._urlopen(req, timeout=timeout) as resp:
                parsed = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return {
                "ok": False,
                "models": [],
                "total_fetched": 0,
                "filtered_out": 0,
                "message": f"Could not list models from {self.name} (HTTP {exc.code}). You can still enter a model name manually.",
            }
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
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

        return filter_cad_models(raw_models, preferred_default=self.default_model)

    def send_turn(
        self,
        messages: List[Dict[str, str]],
        context: Dict[str, Any],
        system_prompt: str,
        config: Dict[str, Any],
        image_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        raw_endpoint = config.get("endpoint_url")
        if raw_endpoint is None:
            raw_endpoint = self.default_endpoint
        endpoint = str(raw_endpoint).strip()
        if not endpoint:
            raise ValueError(f"Endpoint URL is required in PARMA Settings for {self.name}.")
        if endpoint.endswith("/v1"):
            endpoint = endpoint + "/chat/completions"

        model = str(config.get("model") or self.default_model).strip()
        api_key = str(config.get("api_key") or "").strip()
        if self.require_api_key and not api_key:
            raise ValueError(f"An API key is required in PARMA Settings for {self.name}.")

        timeout = max(5, int(config.get("timeout_seconds") or 60))

        api_messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]

        if context:
            context_text = "Current Fusion context (JSON):\n" + json.dumps(context, ensure_ascii=False)
            api_messages.append({"role": "system", "content": context_text})

        for idx, msg in enumerate(messages):
            role = msg.get("role", "user")
            content = str(msg.get("content", ""))
            is_last_user = idx == len(messages) - 1 and role == "user"

            if is_last_user and image_path and self.supports_vision:
                img_file = Path(image_path)
                if img_file.exists() and img_file.is_file():
                    encoded = base64.b64encode(img_file.read_bytes()).decode("ascii")
                    api_messages.append(
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": content},
                                {
                                    "type": "image_url",
                                    "image_url": {"url": f"data:image/png;base64,{encoded}"},
                                },
                            ],
                        }
                    )
                    continue

            api_messages.append({"role": role, "content": content})

        body = {
            "model": model,
            "messages": api_messages,
            "temperature": 0.2,
        }
        payload_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")

        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "PARMA-Fusion-AddIn/0.1",
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        headers.update(self.extra_headers(config))

        req = urllib.request.Request(endpoint, data=payload_bytes, headers=headers, method="POST")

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
            raise RuntimeError(f"{self.name} returned HTTP {exc.code}: {err_body or exc.reason}") from None
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Could not reach {self.name} endpoint '{endpoint}': {exc.reason}") from None
        except TimeoutError:
            raise RuntimeError(f"{self.name} request timed out after {timeout} seconds.") from None

        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"{self.name} returned invalid JSON: {exc}") from None

        choices = parsed.get("choices") or []
        if not choices:
            raise RuntimeError(f"{self.name} response did not contain any choices.")

        raw_content = choices[0].get("message", {}).get("content", "")
        if isinstance(raw_content, list):
            raw_content = "\n".join(
                str(part.get("text", "")) for part in raw_content if isinstance(part, dict)
            )

        reply, plan = extract_plan_from_response(str(raw_content))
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
