"""Pre-configured adapters for all common public OpenAI-compatible AI/LLM APIs.

Each class inherits the pure-stdlib OpenAICompatibleProvider engine with its
official public endpoint URL, sensible default model, vision capability flag,
and any provider-specific HTTP headers so users can select a provider from
PARMA's dropdown and paste only their local API key.
"""

from __future__ import annotations

from typing import Any, Dict, List

from PARMA.providers.openai_compatible import OpenAICompatibleProvider


def _schema(endpoint: str, model: str, key_label: str = "API Key") -> List[Dict[str, Any]]:
    """Build the standard 4-field Settings UI schema shared by cloud OpenAI-compatible APIs."""
    return [
        {"key": "endpoint_url", "label": "Endpoint URL", "type": "text", "secret": False, "default": endpoint},
        {"key": "api_key", "label": key_label, "type": "password", "secret": True, "default": ""},
        {"key": "model", "label": "Model Name", "type": "text", "secret": False, "default": model},
        {"key": "timeout_seconds", "label": "Request Timeout (seconds)", "type": "number", "secret": False, "default": 60},
    ]


class OpenAIProvider(OpenAICompatibleProvider):
    """Official OpenAI API (GPT-4.1 / GPT-4o / o-series)."""

    id = "openai"
    name = "OpenAI (GPT-4.1 / GPT-4o)"
    supports_vision = True
    require_api_key = True
    default_endpoint = "https://api.openai.com/v1/chat/completions"
    default_model = "gpt-4.1"
    config_schema = _schema(default_endpoint, default_model, "OpenAI API Key")


class XAIProvider(OpenAICompatibleProvider):
    """xAI Grok API."""

    id = "xai"
    name = "xAI (Grok)"
    supports_vision = True
    require_api_key = True
    default_endpoint = "https://api.x.ai/v1/chat/completions"
    default_model = "grok-3"
    config_schema = _schema(default_endpoint, default_model, "xAI API Key")


class MistralProvider(OpenAICompatibleProvider):
    """Mistral AI La Plateforme API."""

    id = "mistral"
    name = "Mistral AI (Mistral Large / Codestral)"
    supports_vision = True
    require_api_key = True
    default_endpoint = "https://api.mistral.ai/v1/chat/completions"
    default_model = "mistral-large-latest"
    config_schema = _schema(default_endpoint, default_model, "Mistral API Key")


class DeepSeekProvider(OpenAICompatibleProvider):
    """DeepSeek API (DeepSeek-V3 / DeepSeek-R1)."""

    id = "deepseek"
    name = "DeepSeek (V3 / R1)"
    supports_vision = False
    require_api_key = True
    default_endpoint = "https://api.deepseek.com/chat/completions"
    default_model = "deepseek-chat"
    config_schema = _schema(default_endpoint, default_model, "DeepSeek API Key")


class GroqProvider(OpenAICompatibleProvider):
    """Groq Cloud ultra-fast inference API."""

    id = "groq"
    name = "Groq Cloud"
    supports_vision = True
    require_api_key = True
    default_endpoint = "https://api.groq.com/openai/v1/chat/completions"
    default_model = "llama-3.3-70b-versatile"
    config_schema = _schema(default_endpoint, default_model, "Groq API Key")


class OpenRouterProvider(OpenAICompatibleProvider):
    """OpenRouter unified gateway (access 200+ public models with one key)."""

    id = "openrouter"
    name = "OpenRouter (Multi-Model Gateway)"
    supports_vision = True
    require_api_key = True
    default_endpoint = "https://openrouter.ai/api/v1/chat/completions"
    default_model = "anthropic/claude-sonnet-4"
    config_schema = _schema(default_endpoint, default_model, "OpenRouter API Key")

    def extra_headers(self, config: Dict[str, Any]) -> Dict[str, str]:
        """Include OpenRouter's recommended app-attribution headers."""
        return {
            "HTTP-Referer": "https://github.com/Rumbuck274/PARMA",
            "X-Title": "PARMA Fusion Add-In",
        }


class PerplexityProvider(OpenAICompatibleProvider):
    """Perplexity Sonar API."""

    id = "perplexity"
    name = "Perplexity (Sonar)"
    supports_vision = False
    require_api_key = True
    default_endpoint = "https://api.perplexity.ai/chat/completions"
    default_model = "sonar-pro"
    config_schema = _schema(default_endpoint, default_model, "Perplexity API Key")

    def list_models(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """Perplexity does not expose a public GET /models endpoint; return known Sonar chat models."""
        api_key = str(config.get("api_key") or "").strip()
        if not api_key:
            return {
                "ok": False,
                "models": [],
                "total_fetched": 0,
                "filtered_out": 0,
                "message": "Enter your Perplexity API key to use Sonar models.",
            }
        known = [
            {"id": "sonar-pro", "label": "sonar-pro"},
            {"id": "sonar", "label": "sonar"},
            {"id": "sonar-reasoning-pro", "label": "sonar-reasoning-pro"},
            {"id": "sonar-reasoning", "label": "sonar-reasoning"},
        ]
        from PARMA.providers.base import filter_cad_models

        res = filter_cad_models(
            known,
            preferred_default="sonar-pro",
            provider_id=self.id,
            provider_supports_vision=bool(self.supports_vision),
        )
        res["message"] = "Loaded 4 Perplexity Sonar chat models (Perplexity does not expose a /models list API)."
        return res


class TogetherAIProvider(OpenAICompatibleProvider):
    """Together AI open-weights inference API."""

    id = "together"
    name = "Together AI"
    supports_vision = True
    require_api_key = True
    default_endpoint = "https://api.together.xyz/v1/chat/completions"
    default_model = "meta-llama/Llama-3.3-70B-Instruct-Turbo"
    config_schema = _schema(default_endpoint, default_model, "Together AI API Key")


class FireworksAIProvider(OpenAICompatibleProvider):
    """Fireworks AI fast serverless inference API."""

    id = "fireworks"
    name = "Fireworks AI"
    supports_vision = True
    require_api_key = True
    default_endpoint = "https://api.fireworks.ai/inference/v1/chat/completions"
    default_model = "accounts/fireworks/models/llama-v3p3-70b-instruct"
    config_schema = _schema(default_endpoint, default_model, "Fireworks AI API Key")


class CerebrasProvider(OpenAICompatibleProvider):
    """Cerebras Inference API."""

    id = "cerebras"
    name = "Cerebras Inference"
    supports_vision = False
    require_api_key = True
    default_endpoint = "https://api.cerebras.ai/v1/chat/completions"
    default_model = "llama-3.3-70b"
    config_schema = _schema(default_endpoint, default_model, "Cerebras API Key")


class SambaNovaProvider(OpenAICompatibleProvider):
    """SambaNova Cloud API."""

    id = "sambanova"
    name = "SambaNova Cloud"
    supports_vision = False
    require_api_key = True
    default_endpoint = "https://api.sambanova.ai/v1/chat/completions"
    default_model = "Meta-Llama-3.3-70B-Instruct"
    config_schema = _schema(default_endpoint, default_model, "SambaNova API Key")


class QwenDashScopeProvider(OpenAICompatibleProvider):
    """Alibaba Cloud Qwen (DashScope International OpenAI-compatible mode)."""

    id = "qwen_dashscope"
    name = "Alibaba Qwen (DashScope)"
    supports_vision = True
    require_api_key = True
    default_endpoint = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions"
    default_model = "qwen-max"
    config_schema = _schema(default_endpoint, default_model, "DashScope API Key")


class NvidiaNIMProvider(OpenAICompatibleProvider):
    """NVIDIA NIM Build API."""

    id = "nvidia_nim"
    name = "NVIDIA NIM"
    supports_vision = False
    require_api_key = True
    default_endpoint = "https://integrate.api.nvidia.com/v1/chat/completions"
    default_model = "meta/llama-3.3-70b-instruct"
    config_schema = _schema(default_endpoint, default_model, "NVIDIA NIM API Key")


class HuggingFaceProvider(OpenAICompatibleProvider):
    """Hugging Face Inference Providers Router."""

    id = "huggingface"
    name = "Hugging Face Inference Router"
    supports_vision = False
    require_api_key = True
    default_endpoint = "https://router.huggingface.co/v1/chat/completions"
    default_model = "Qwen/Qwen2.5-Coder-32B-Instruct"
    config_schema = _schema(default_endpoint, default_model, "Hugging Face Token")


class GitHubModelsProvider(OpenAICompatibleProvider):
    """GitHub Models inference API (Azure AI Inference endpoint)."""

    id = "github_models"
    name = "GitHub Models"
    supports_vision = True
    require_api_key = True
    default_endpoint = "https://models.inference.ai.azure.com/chat/completions"
    default_model = "gpt-4o"
    config_schema = _schema(default_endpoint, default_model, "GitHub Personal Access Token")
