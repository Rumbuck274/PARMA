"""Unit tests for provider discovery, local-only key isolation, and all built-in adapters."""

from __future__ import annotations

import io
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from PARMA.core.config_store import ConfigStore, mask_secret
from PARMA.providers.anthropic_provider import AnthropicProvider
from PARMA.providers.azure_openai_provider import AzureOpenAIProvider
from PARMA.providers.base import discover_providers
from PARMA.providers.cloud_providers import OpenAIProvider, OpenRouterProvider
from PARMA.providers.cohere_provider import CohereProvider
from PARMA.providers.gemini_provider import GeminiProvider
from PARMA.providers.ollama_provider import OllamaNativeProvider
from PARMA.providers.openai_compatible import OpenAICompatibleProvider

EXPECTED_BUILTIN_IDS = {
    "openai_compatible",
    "openai",
    "anthropic",
    "google_gemini",
    "cohere",
    "azure_openai",
    "ollama_native",
    "xai",
    "mistral",
    "deepseek",
    "groq",
    "openrouter",
    "perplexity",
    "together",
    "fireworks",
    "cerebras",
    "sambanova",
    "qwen_dashscope",
    "nvidia_nim",
    "huggingface",
    "github_models",
}


class _FakeHTTPResp:
    def __init__(self, data: dict, status: int = 200) -> None:
        self._bytes = json.dumps(data).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._bytes

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestProvidersAndConfigIsolation(unittest.TestCase):
    def test_config_store_isolates_keys_and_masks_display(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(base_dir=Path(tmp) / ".parma")
            store.update_settings(
                {
                    "active_provider": "openai_compatible",
                    "providers": {
                        "openai_compatible": {
                            "endpoint_url": "http://127.0.0.1:11434/v1/chat/completions",
                            "api_key": "sk-local-secret-9876",
                            "model": "qwen2.5-coder:7b",
                        }
                    },
                }
            )

            raw = store.get_provider_config("openai_compatible")
            self.assertEqual(raw["api_key"], "sk-local-secret-9876")

            sanitised = store.get_sanitised_config()
            self.assertEqual(sanitised["providers"]["openai_compatible"]["api_key"], "****9876")
            self.assertNotIn("sk-local-secret", str(sanitised))

            store.update_settings(
                {
                    "providers": {
                        "openai_compatible": {
                            "api_key": "****9876",
                            "model": "llama3.1:8b",
                        }
                    }
                }
            )
            after = store.get_provider_config("openai_compatible")
            self.assertEqual(after["api_key"], "sk-local-secret-9876")
            self.assertEqual(after["model"], "llama3.1:8b")

            if os.name == "posix":
                mode = stat.S_IMODE(store.config_path.stat().st_mode)
                self.assertEqual(mode, 0o600)

    def test_discover_all_builtin_and_user_providers_with_error_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            user_dir = Path(tmp) / "providers"
            user_dir.mkdir(parents=True, exist_ok=True)

            (user_dir / "custom_local.py").write_text(
                "from PARMA.providers.base import BaseProvider\n"
                "class CustomLocal(BaseProvider):\n"
                "    id = 'custom_local'\n"
                "    name = 'Custom Local Test'\n"
                "    supports_vision = False\n"
                "    config_schema = []\n"
                "    def send_turn(self, messages, context, system_prompt, config, image_path=None):\n"
                "        return {'reply': 'ok', 'plan': None, 'raw_meta': {}}\n",
                encoding="utf-8",
            )
            (user_dir / "broken_adapter.py").write_text("this is invalid python syntax !!!", encoding="utf-8")

            providers, warnings = discover_providers(user_providers_dir=user_dir)
            for pid in EXPECTED_BUILTIN_IDS:
                self.assertIn(pid, providers, f"Missing built-in provider '{pid}'")
            self.assertIn("custom_local", providers)
            self.assertNotIn("template_example", providers)
            self.assertEqual(len(warnings), 1)
            self.assertIn("broken_adapter.py", warnings[0])

    def test_openai_compatible_missing_endpoint_raises_clean_error(self) -> None:
        provider = OpenAICompatibleProvider()
        with self.assertRaises(ValueError):
            provider.send_turn(
                messages=[{"role": "user", "content": "hello"}],
                context={},
                system_prompt="sys",
                config={"endpoint_url": ""},
            )

    def test_cloud_provider_requires_api_key_and_openrouter_headers(self) -> None:
        openai = OpenAIProvider()
        with self.assertRaises(ValueError):
            openai.send_turn([{"role": "user", "content": "hi"}], {}, "sys", {"api_key": ""})

        captured = {}

        def fake_urlopen(req, timeout=60):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            return _FakeHTTPResp(
                {"choices": [{"message": {"content": '{"reply": "Ready.", "plan": null}'}}]}
            )

        router = OpenRouterProvider(urlopen_fn=fake_urlopen)
        res = router.send_turn([{"role": "user", "content": "hi"}], {}, "sys", {"api_key": "or-test-key"})
        self.assertEqual(res["reply"], "Ready.")
        self.assertEqual(captured["url"], "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(captured["headers"]["x-title"], "PARMA Fusion Add-In")
        self.assertEqual(captured["headers"]["authorization"], "Bearer or-test-key")

    def test_anthropic_native_adapter_headers_and_vision(self) -> None:
        captured = {}

        def fake_urlopen(req, timeout=60):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeHTTPResp(
                {"model": "claude-sonnet-4-20250514", "content": [{"type": "text", "text": '{"reply": "Checked.", "plan": null}'}]}
            )

        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "view.png"
            png.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            provider = AnthropicProvider(urlopen_fn=fake_urlopen)
            res = provider.send_turn(
                [{"role": "user", "content": "Inspect this"}],
                {"review_only": True},
                "system prompt",
                {"api_key": "sk-ant-test"},
                image_path=str(png),
            )
        self.assertEqual(res["reply"], "Checked.")
        self.assertEqual(captured["headers"]["x-api-key"], "sk-ant-test")
        self.assertEqual(captured["headers"]["anthropic-version"], "2023-06-01")
        self.assertEqual(captured["body"]["messages"][0]["content"][0]["type"], "image")

    def test_gemini_native_adapter_headers_and_vision(self) -> None:
        captured = {}

        def fake_urlopen(req, timeout=60):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeHTTPResp(
                {"candidates": [{"content": {"parts": [{"text": '{"reply": "Gemini ok.", "plan": null}'}]}}]}
            )

        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "view.png"
            png.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            provider = GeminiProvider(urlopen_fn=fake_urlopen)
            res = provider.send_turn(
                [{"role": "user", "content": "Review"}],
                {},
                "sys",
                {"api_key": "gem-test-key", "model": "gemini-2.5-pro"},
                image_path=str(png),
            )
        self.assertEqual(res["reply"], "Gemini ok.")
        self.assertIn("/models/gemini-2.5-pro:generateContent", captured["url"])
        self.assertEqual(captured["headers"]["x-goog-api-key"], "gem-test-key")
        self.assertIn("inline_data", captured["body"]["contents"][0]["parts"][1])

    def test_cohere_azure_and_ollama_native_adapters(self) -> None:
        # Cohere
        cohere_req = {}

        def fake_cohere(req, timeout=60):
            cohere_req["url"] = req.full_url
            return _FakeHTTPResp({"message": {"content": [{"type": "text", "text": '{"reply": "Cohere ok.", "plan": null}'}]}})

        res_c = CohereProvider(urlopen_fn=fake_cohere).send_turn(
            [{"role": "user", "content": "hi"}], {}, "sys", {"api_key": "co-key"}
        )
        self.assertEqual(res_c["reply"], "Cohere ok.")
        self.assertEqual(cohere_req["url"], "https://api.cohere.com/v2/chat")

        # Azure OpenAI
        azure_req = {}

        def fake_azure(req, timeout=60):
            azure_req["url"] = req.full_url
            azure_req["headers"] = {k.lower(): v for k, v in req.header_items()}
            return _FakeHTTPResp({"choices": [{"message": {"content": '{"reply": "Azure ok.", "plan": null}'}}]})

        res_a = AzureOpenAIProvider(urlopen_fn=fake_azure).send_turn(
            [{"role": "user", "content": "hi"}],
            {},
            "sys",
            {"resource_endpoint": "https://demo.openai.azure.com", "deployment": "gpt4o", "api_key": "az-key"},
        )
        self.assertEqual(res_a["reply"], "Azure ok.")
        self.assertEqual(azure_req["headers"]["api-key"], "az-key")
        self.assertIn("/openai/deployments/gpt4o/chat/completions?api-version=", azure_req["url"])

        # Ollama Native
        ollama_req = {}

        def fake_ollama(req, timeout=120):
            ollama_req["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeHTTPResp({"model": "qwen2.5-coder:7b", "message": {"content": '{"reply": "Ollama ok.", "plan": null}'}})

        res_o = OllamaNativeProvider(urlopen_fn=fake_ollama).send_turn(
            [{"role": "user", "content": "hi"}], {}, "sys", {}
        )
        self.assertEqual(res_o["reply"], "Ollama ok.")
        self.assertFalse(ollama_req["body"]["stream"])

    def test_cad_model_filter_excludes_nanobanana_image_audio_video_embeddings(self) -> None:
        from PARMA.providers.base import filter_cad_models, is_cad_suitable_model

        unsuitable = [
            "nanobanana",
            "nano-banana-pro",
            "gemini-2.5-flash-image-preview",
            "imagen-3.0-generate-002",
            "veo-2.0-generate-001",
            "lyria-realtime-exp",
            "text-embedding-004",
            "dall-e-3",
            "gpt-image-1",
            "whisper-1",
            "tts-1-hd",
            "omni-moderation-latest",
            "nomic-embed-text:latest",
            "llama-guard-3-8b",
        ]
        for mid in unsuitable:
            self.assertFalse(is_cad_suitable_model(mid), f"Expected '{mid}' to be filtered out")

        suitable = [
            "gemini-2.5-pro",
            "gemini-2.5-flash",
            "claude-sonnet-4-20250514",
            "gpt-4.1",
            "grok-3",
            "deepseek-chat",
            "qwen2.5-coder:7b",
            "mistral-large-latest",
            "command-a-03-2025",
        ]
        for mid in suitable:
            self.assertTrue(is_cad_suitable_model(mid), f"Expected '{mid}' to be kept")

        # OpenRouter modality metadata check
        self.assertFalse(
            is_cad_suitable_model("custom/art-model", {"architecture": {"modality": "text->image"}})
        )
        self.assertTrue(
            is_cad_suitable_model("custom/cad-llm", {"architecture": {"modality": "text+image->text"}})
        )

        # Gemini list_models integration: filters out nanobanana, imagen, embedding, and non-generateContent
        def fake_gemini_models(req, timeout=20):
            return _FakeHTTPResp(
                {
                    "models": [
                        {"name": "models/gemini-2.5-pro", "displayName": "Gemini 2.5 Pro", "supportedGenerationMethods": ["generateContent"]},
                        {"name": "models/gemini-2.5-flash", "displayName": "Gemini 2.5 Flash", "supportedGenerationMethods": ["generateContent"]},
                        {"name": "models/nanobanana-preview", "displayName": "NanoBanana", "supportedGenerationMethods": ["generateContent"]},
                        {"name": "models/gemini-2.5-flash-image-preview", "displayName": "Gemini Image", "supportedGenerationMethods": ["generateContent"]},
                        {"name": "models/imagen-3.0-generate-002", "displayName": "Imagen 3", "supportedGenerationMethods": ["predict"]},
                        {"name": "models/text-embedding-004", "displayName": "Text Embedding", "supportedGenerationMethods": ["embedContent"]},
                    ]
                }
            )

        gem_res = GeminiProvider(urlopen_fn=fake_gemini_models).list_models({"api_key": "gem-key"})
        self.assertTrue(gem_res["ok"])
        gem_ids = [m["id"] for m in gem_res["models"]]
        self.assertEqual(gem_ids, ["gemini-2.5-pro", "gemini-2.5-flash"])
        self.assertEqual(gem_res["filtered_out"], 4)

        # OpenAI-compatible list_models integration
        def fake_openai_models(req, timeout=20):
            return _FakeHTTPResp(
                {
                    "data": [
                        {"id": "gpt-4.1"},
                        {"id": "dall-e-3"},
                        {"id": "whisper-1"},
                        {"id": "text-embedding-3-large"},
                        {"id": "gpt-4o"},
                    ]
                }
            )

        oa_res = OpenAIProvider(urlopen_fn=fake_openai_models).list_models({"api_key": "sk-test"})
        self.assertTrue(oa_res["ok"])
        self.assertEqual([m["id"] for m in oa_res["models"]], ["gpt-4.1", "gpt-4o"])
        self.assertEqual(oa_res["filtered_out"], 3)

        # Ollama native /api/tags list_models integration
        def fake_ollama_tags(req, timeout=10):
            return _FakeHTTPResp(
                {
                    "models": [
                        {"name": "qwen2.5-coder:7b"},
                        {"name": "nomic-embed-text:latest"},
                        {"name": "llama3.2:latest"},
                    ]
                }
            )

        ol_res = OllamaNativeProvider(urlopen_fn=fake_ollama_tags).list_models({})
        self.assertTrue(ol_res["ok"])
        self.assertEqual([m["id"] for m in ol_res["models"]], ["qwen2.5-coder:7b", "llama3.2:latest"])
        self.assertEqual(ol_res["filtered_out"], 1)

        # Filter helper preserves preferred default at index 0
        ordered = filter_cad_models([{"id": "alpha-llm"}, {"id": "preferred-llm"}], preferred_default="preferred-llm")
        self.assertEqual(ordered["models"][0]["id"], "preferred-llm")

    def test_mask_secret_helper(self) -> None:
        self.assertEqual(mask_secret(""), "")
        self.assertEqual(mask_secret("abc"), "****")
        self.assertEqual(mask_secret("sk-abcdef1234"), "****1234")

    def test_model_capability_detection_and_flagging(self) -> None:
        from PARMA.providers.base import detect_model_capabilities, filter_cad_models

        # Gemini 2.5 Pro supports both image and video with inline limits
        gem_caps = detect_model_capabilities("gemini-2.5-pro", provider_id="google_gemini", provider_supports_vision=True)
        self.assertTrue(gem_caps["supports_image"])
        self.assertTrue(gem_caps["supports_video"])
        self.assertEqual(gem_caps["max_images"], 10)
        self.assertEqual(gem_caps["max_videos"], 1)
        self.assertIn("high token usage", gem_caps["video_limit_note"].lower())

        # Anthropic Claude supports up to 20 images (5 MB each), no video
        ant_caps = detect_model_capabilities("claude-sonnet-4-20250514", provider_id="anthropic", provider_supports_vision=True)
        self.assertTrue(ant_caps["supports_image"])
        self.assertFalse(ant_caps["supports_video"])
        self.assertEqual(ant_caps["max_images"], 20)
        self.assertEqual(ant_caps["max_image_mb"], 5.0)

        # OpenAI vision vs text-only models
        oa_vis = detect_model_capabilities("gpt-4.1", provider_id="openai", provider_supports_vision=True)
        oa_txt = detect_model_capabilities("o1-mini", provider_id="openai", provider_supports_vision=True)
        self.assertTrue(oa_vis["supports_image"])
        self.assertFalse(oa_vis["supports_video"])
        self.assertFalse(oa_txt["supports_image"])

        # Groq enforces strict 5 images / 4 MB cap on vision models
        groq_vis = detect_model_capabilities("meta-llama/llama-4-scout-17b-16e-instruct", provider_id="groq", provider_supports_vision=True)
        groq_txt = detect_model_capabilities("llama-3.3-70b-versatile", provider_id="groq", provider_supports_vision=True)
        self.assertTrue(groq_vis["supports_image"])
        self.assertEqual(groq_vis["max_images"], 5)
        self.assertEqual(groq_vis["max_image_mb"], 4.0)
        self.assertFalse(groq_txt["supports_image"])

        # Ollama local vision vs coder models
        ol_vis = detect_model_capabilities("qwen2.5vl:7b", provider_id="ollama_native", provider_supports_vision=True)
        ol_txt = detect_model_capabilities("qwen2.5-coder:7b", provider_id="ollama_native", provider_supports_vision=True)
        self.assertTrue(ol_vis["supports_image"])
        self.assertFalse(ol_txt["supports_image"])

        # OpenRouter metadata drives both image and video flags
        or_res = filter_cad_models(
            [
                {
                    "id": "custom/multimodal-llm",
                    "label": "Custom Multimodal",
                    "metadata": {"architecture": {"input_modalities": ["text", "image", "video"], "modality": "text+image+video->text"}},
                },
                {
                    "id": "custom/text-llm",
                    "label": "Custom Text",
                    "metadata": {"architecture": {"input_modalities": ["text"], "modality": "text->text"}},
                },
            ],
            provider_id="openrouter",
            provider_supports_vision=True,
        )
        by_id = {m["id"]: m for m in or_res["models"]}
        self.assertTrue(by_id["custom/multimodal-llm"]["supports_image"])
        self.assertTrue(by_id["custom/multimodal-llm"]["supports_video"])
        self.assertIn("[Image, Video]", by_id["custom/multimodal-llm"]["label"])
        self.assertFalse(by_id["custom/text-llm"]["supports_image"])
        self.assertEqual(or_res["image_capable_count"], 1)
        self.assertEqual(or_res["video_capable_count"], 1)

    def test_multimodal_attachments_with_context_across_providers(self) -> None:
        import base64

        img_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nfakeimg").decode("ascii")
        vid_b64 = base64.b64encode(b"\x00\x00\x00\x18ftypmp42fakevid").decode("ascii")
        attachments = [
            {
                "kind": "image",
                "filename": "bracket_sketch.png",
                "mime_type": "image/png",
                "data_base64": img_b64,
                "context": "Hand-drawn side profile showing 60 mm hole spacing.",
            },
            {
                "kind": "video",
                "filename": "hinge_motion.mp4",
                "mime_type": "video/mp4",
                "data_base64": vid_b64,
                "context": "Shows lid pivot clearance against the back wall.",
            },
        ]

        # 1. Gemini receives both image & video inline_data with per-item context labels
        gem_captured = {}

        def fake_gem(req, timeout=60):
            gem_captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeHTTPResp(
                {"candidates": [{"content": {"parts": [{"text": '{"reply": "Analysed media.", "plan": null}'}]}}]}
            )

        res_g = GeminiProvider(urlopen_fn=fake_gem).send_turn(
            [{"role": "user", "content": "Model this bracket"}],
            {},
            "sys",
            {"api_key": "gem-key", "model": "gemini-2.5-pro"},
            attachments=attachments,
        )
        self.assertEqual(res_g["reply"], "Analysed media.")
        gem_parts = gem_captured["body"]["contents"][0]["parts"]
        # user text + (context + inline_data) * 2 = 5 parts
        self.assertEqual(len(gem_parts), 5)
        self.assertIn("bracket_sketch.png", gem_parts[1]["text"])
        self.assertIn("60 mm hole spacing", gem_parts[1]["text"])
        self.assertEqual(gem_parts[2]["inline_data"]["mime_type"], "image/png")
        self.assertIn("hinge_motion.mp4", gem_parts[3]["text"])
        self.assertIn("lid pivot clearance", gem_parts[3]["text"])
        self.assertEqual(gem_parts[4]["inline_data"]["mime_type"], "video/mp4")

        # 2. Anthropic receives image + context text block (and skips video)
        ant_captured = {}

        def fake_ant(req, timeout=60):
            ant_captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeHTTPResp(
                {"model": "claude-sonnet-4-20250514", "content": [{"type": "text", "text": '{"reply": "Claude ok.", "plan": null}'}]}
            )

        AnthropicProvider(urlopen_fn=fake_ant).send_turn(
            [{"role": "user", "content": "Model this"}],
            {},
            "sys",
            {"api_key": "ant-key"},
            attachments=attachments,
        )
        ant_blocks = ant_captured["body"]["messages"][0]["content"]
        self.assertEqual(ant_blocks[0]["type"], "text")
        self.assertIn("bracket_sketch.png", ant_blocks[0]["text"])
        self.assertEqual(ant_blocks[1]["type"], "image")
        self.assertEqual(ant_blocks[2]["type"], "text")

        # 3. OpenRouter (OpenAI-compatible) sends both image_url and video_url with context
        or_captured = {}

        def fake_or(req, timeout=60):
            or_captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeHTTPResp(
                {"choices": [{"message": {"content": '{"reply": "Router ok.", "plan": null}'}}]}
            )

        OpenRouterProvider(urlopen_fn=fake_or).send_turn(
            [{"role": "user", "content": "Model this"}],
            {},
            "sys",
            {"api_key": "or-key", "model": "google/gemini-2.5-pro"},
            attachments=attachments,
        )
        or_blocks = or_captured["body"]["messages"][-1]["content"]
        types = [b["type"] for b in or_blocks]
        self.assertIn("image_url", types)
        self.assertIn("video_url", types)

        # 4. Ollama appends context notes to content and attaches base64 images
        ol_captured = {}

        def fake_ol(req, timeout=120):
            ol_captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeHTTPResp(
                {"model": "qwen2.5vl:7b", "message": {"content": '{"reply": "Ollama vision ok.", "plan": null}'}}
            )

        OllamaNativeProvider(urlopen_fn=fake_ol).send_turn(
            [{"role": "user", "content": "Model this"}],
            {},
            "sys",
            {"model": "qwen2.5vl:7b"},
            attachments=[attachments[0]],
        )
        ol_user_msg = ol_captured["body"]["messages"][-1]
        self.assertEqual(ol_user_msg["images"], [img_b64])
        self.assertIn("60 mm hole spacing", ol_user_msg["content"])

    def test_palette_attachment_validation_and_capabilities(self) -> None:
        import base64
        from PARMA.ui.palette import ParmaPaletteController

        small_img = base64.b64encode(b"\x89PNG\r\n\x1a\n1234").decode("ascii")
        small_vid = base64.b64encode(b"\x00\x00\x00\x18ftypmp42").decode("ascii")

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(base_dir=Path(tmp) / ".parma")
            addin_dir = Path(__file__).resolve().parent.parent / "PARMA"
            ctrl = ParmaPaletteController(app=None, addin_dir=addin_dir, config_store=store)

            # Query Gemini capabilities
            gem_caps = ctrl.handle_incoming_action(
                "get_model_capabilities", {"provider_id": "google_gemini", "model": "gemini-2.5-pro"}
            )
            self.assertTrue(gem_caps["ok"])
            self.assertTrue(gem_caps["capabilities"]["supports_image"])
            self.assertTrue(gem_caps["capabilities"]["supports_video"])

            # Reject images on text-only DeepSeek
            ds_caps = ctrl._resolve_active_model_capabilities("deepseek", "deepseek-chat")
            _, err_img = ctrl._validate_attachments(
                [{"kind": "image", "filename": "a.png", "mime_type": "image/png", "data_base64": small_img, "context": "ref"}],
                caps=ds_caps,
                provider_id="deepseek",
            )
            self.assertIsNotNone(err_img)
            self.assertIn("does not support image analysis", err_img)

            # Reject video on image-only Claude
            cl_caps = ctrl._resolve_active_model_capabilities("anthropic", "claude-sonnet-4-20250514")
            _, err_vid = ctrl._validate_attachments(
                [{"kind": "video", "filename": "clip.mp4", "mime_type": "video/mp4", "data_base64": small_vid, "context": "motion"}],
                caps=cl_caps,
                provider_id="anthropic",
            )
            self.assertIsNotNone(err_vid)
            self.assertIn("does not support video analysis", err_vid)

            # Reject >5 images on Groq vision model
            groq_caps = ctrl._resolve_active_model_capabilities("groq", "meta-llama/llama-4-scout-17b-16e-instruct")
            six_imgs = [
                {"kind": "image", "filename": f"img_{i}.png", "mime_type": "image/png", "data_base64": small_img, "context": f"view {i}"}
                for i in range(6)
            ]
            _, err_cap = ctrl._validate_attachments(six_imgs, caps=groq_caps, provider_id="groq")
            self.assertIsNotNone(err_cap)
            self.assertIn("Too many reference images", err_cap)

            # Accept valid image + video with context on Gemini
            valid, err_ok = ctrl._validate_attachments(
                [
                    {"kind": "image", "filename": "a.png", "mime_type": "image/png", "data_base64": small_img, "context": "Top view"},
                    {"kind": "video", "filename": "b.mp4", "mime_type": "video/mp4", "data_base64": small_vid, "context": "Hinge test"},
                ],
                caps=gem_caps["capabilities"],
                provider_id="google_gemini",
            )
            self.assertIsNone(err_ok)
            self.assertEqual(len(valid), 2)
            self.assertEqual(valid[0]["context"], "Top view")
            self.assertEqual(valid[1]["context"], "Hinge test")


if __name__ == "__main__":
    unittest.main()
