"""Pure-stdlib Azure OpenAI Service REST adapter for PARMA.

Builds the Azure deployment URL format and authenticates via the native
'api-key' header rather than 'Authorization: Bearer'.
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
            "default": "2024-10-21",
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
        api_version = str(config.get("api_version") or "2024-10-21").strip()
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
        headers = {"Accept": "application/json", "api-key": api_key, "User-Agent": "PARMA-Fusion-AddIn/0.1"}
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
                "message": f"Could not list Azure OpenAI models ({exc}). Enter your Azure Deployment Name directly.",
            }

        raw_models = [
            {"id": str(item.get("id", "")), "label": str(item.get("id", "")), "metadata": item}
            for item in (parsed.get("data") or [])
            if isinstance(item, dict) and item.get("id")
        ]
        return filter_cad_models(raw_models, preferred_default=str(config.get("deployment") or "gpt-4o"))

    def send_turn(
        self,
        messages: List[Dict[str, str]],
        context: Dict[str, Any],
        system_prompt: str,
        config: Dict[str, Any],
        image_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        resource = str(config.get("resource_endpoint") or "").strip().rstrip("/")
        deployment = str(config.get("deployment") or "").strip()
        api_version = str(config.get("api_version") or "2024-10-21").strip()
        api_key = str(config.get("api_key") or "").strip()
        timeout = max(5, int(config.get("timeout_seconds") or 60))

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
        for idx, msg in enumerate(messages):
            role = msg.get("role", "user")
            content = str(msg.get("content", ""))
            is_last_user = idx == len(messages) - 1 and role == "user"
            if is_last_user and image_path:
                img_file = Path(image_path)
                if img_file.exists() and img_file.is_file():
                    encoded = base64.b64encode(img_file.read_bytes()).decode("ascii")
                    api_messages.append(
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": content},
                                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encoded}"}},
                            ],
                        }
                    )
                    continue
            api_messages.append({"role": role, "content": content})

        body = {"messages": api_messages, "temperature": 0.2}
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "api-key": api_key,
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
            raise RuntimeError(f"Azure OpenAI returned HTTP {exc.code}: {err_body or exc.reason}") from None
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Could not reach Azure OpenAI endpoint: {exc.reason}") from None
        except TimeoutError:
            raise RuntimeError(f"Azure OpenAI request timed out after {timeout} seconds.") from None

        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Azure OpenAI returned invalid JSON: {exc}") from None

        choices = parsed.get("choices") or []
        if not choices:
            raise RuntimeError("Azure OpenAI response did not contain any choices.")

        raw_content = choices[0].get("message", {}).get("content", "")
        reply, plan = extract_plan_from_response(str(raw_content))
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
