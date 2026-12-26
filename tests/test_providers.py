"""Unit tests for provider discovery, local-only key isolation, and error handling."""

from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path

from PARMA.core.config_store import ConfigStore, mask_secret
from PARMA.providers.base import discover_providers
from PARMA.providers.openai_compatible import OpenAICompatibleProvider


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

            # Raw config keeps the real key locally.
            raw = store.get_provider_config("openai_compatible")
            self.assertEqual(raw["api_key"], "sk-local-secret-9876")

            # Sanitised config never exposes the full key.
            sanitised = store.get_sanitised_config()
            self.assertEqual(sanitised["providers"]["openai_compatible"]["api_key"], "****9876")
            self.assertNotIn("sk-local-secret", str(sanitised))

            # Updating with masked placeholder preserves existing stored key.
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

    def test_discover_builtin_and_user_providers_with_error_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            user_dir = Path(tmp) / "providers"
            user_dir.mkdir(parents=True, exist_ok=True)

            # Valid custom user provider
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

            # Broken user provider should produce a warning without crashing discovery
            (user_dir / "broken_adapter.py").write_text("this is invalid python syntax !!!", encoding="utf-8")

            providers, warnings = discover_providers(user_providers_dir=user_dir)
            self.assertIn("openai_compatible", providers)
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

    def test_mask_secret_helper(self) -> None:
        self.assertEqual(mask_secret(""), "")
        self.assertEqual(mask_secret("abc"), "****")
        self.assertEqual(mask_secret("sk-abcdef1234"), "****1234")


if __name__ == "__main__":
    unittest.main()
