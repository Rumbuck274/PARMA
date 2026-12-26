"""Pure-stdlib Google Gemini REST API adapter for PARMA.

Calls Google's Generative Language API (:generateContent) using the
x-goog-api-key header (so keys are never placed in URLs) and supports opt-in
viewport screenshots via inline_data PNG parts.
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
            "default": "https://generativelanguage.googleapis.com/v1beta",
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

        base_url = str(config.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").strip().rstrip("/")
        models_url = f"{base_url}/models?pageSize=100"
        headers = {
            "Accept": "application/json",
            "x-goog-api-key": api_key,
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
                "message": f"Could not fetch Google Gemini models: {exc}",
            }

        raw_models = []
        for item in parsed.get("models") or []:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            mid = str(item["name"]).removeprefix("models/")
            label = str(item.get("displayName") or mid)
            raw_models.append({"id": mid, "label": f"{label} ({mid})" if label != mid else mid, "metadata": item})

        return filter_cad_models(raw_models, preferred_default="gemini-2.5-pro")

    def send_turn(
        self,
        messages: List[Dict[str, str]],
        context: Dict[str, Any],
        system_prompt: str,
        config: Dict[str, Any],
        image_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        base_url = str(config.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").strip().rstrip("/")
        api_key = str(config.get("api_key") or "").strip()
        if not api_key:
            raise ValueError("A Google Gemini API key is required in PARMA Settings.")

        model = str(config.get("model") or "gemini-2.5-pro").strip()
        timeout = max(5, int(config.get("timeout_seconds") or 60))

        endpoint = f"{base_url}/models/{model}:generateContent"

        full_system = system_prompt
        if context:
            full_system += "\n\nCurrent Fusion context (JSON):\n" + json.dumps(context, ensure_ascii=False)

        contents: List[Dict[str, Any]] = []
        for idx, msg in enumerate(messages):
            role = "model" if msg.get("role") == "assistant" else "user"
            text = str(msg.get("content", ""))
            parts: List[Dict[str, Any]] = [{"text": text}]

            is_last_user = idx == len(messages) - 1 and role == "user"
            if is_last_user and image_path:
                img_file = Path(image_path)
                if img_file.exists() and img_file.is_file():
                    encoded = base64.b64encode(img_file.read_bytes()).decode("ascii")
                    parts.append({"inline_data": {"mime_type": "image/png", "data": encoded}})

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
            raise RuntimeError(f"Google Gemini returned HTTP {exc.code}: {err_body or exc.reason}") from None
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Could not reach Google Gemini endpoint: {exc.reason}") from None
        except TimeoutError:
            raise RuntimeError(f"Google Gemini request timed out after {timeout} seconds.") from None

        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Google Gemini returned invalid JSON: {exc}") from None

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
