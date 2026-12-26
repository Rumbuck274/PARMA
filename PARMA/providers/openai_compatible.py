"""Pure-stdlib OpenAI-compatible REST adapter for cloud and local AI servers.

Works out of the box with OpenAI-compatible /chat/completions endpoints,
including local Ollama (http://127.0.0.1:11434/v1/chat/completions) and
LM Studio (http://127.0.0.1:1234/v1/chat/completions), using only Python's
standard library urllib.request.
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from PARMA.core.plan_schema import extract_plan_from_response
from PARMA.providers.base import BaseProvider


class OpenAICompatibleProvider(BaseProvider):
    """Reference adapter for OpenAI-compatible chat completion APIs."""

    id = "openai_compatible"
    name = "OpenAI-Compatible / Local (Ollama, LM Studio)"
    supports_vision = True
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
            raw_endpoint = "http://127.0.0.1:11434/v1/chat/completions"
        endpoint = str(raw_endpoint).strip()
        if not endpoint:
            raise ValueError("Endpoint URL is required in PARMA Settings.")
        if endpoint.endswith("/v1"):
            endpoint = endpoint + "/chat/completions"

        model = str(config.get("model") or "qwen2.5-coder:7b").strip()
        api_key = str(config.get("api_key") or "").strip()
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

        req = urllib.request.Request(endpoint, data=payload_bytes, headers=headers, method="POST")

        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_bytes = resp.read()
                status_code = getattr(resp, "status", 200)
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")[:400]
            except Exception:
                pass
            raise RuntimeError(f"AI endpoint returned HTTP {exc.code}: {err_body or exc.reason}") from None
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Could not reach AI endpoint '{endpoint}': {exc.reason}") from None
        except TimeoutError:
            raise RuntimeError(f"AI request timed out after {timeout} seconds.") from None

        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"AI endpoint returned invalid JSON: {exc}") from None

        choices = parsed.get("choices") or []
        if not choices:
            raise RuntimeError("AI response did not contain any choices.")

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
                "status": status_code,
                "model": parsed.get("model", model),
                "usage": parsed.get("usage", {}),
            },
        }
