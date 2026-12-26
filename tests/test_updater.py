"""Unit tests for PARMA/updater/github_updater.py."""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from PARMA.core.config_store import ConfigStore
from PARMA.updater.github_updater import (
    GitHubUpdater,
    is_newer_version,
    normalise_sha256_digest,
    validate_release_asset_url,
    verify_sha256,
)


class _FakeHTTPResponse:
    def __init__(self, payload: bytes, headers: dict | None = None) -> None:
        self._buf = io.BytesIO(payload)
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestGitHubUpdater(unittest.TestCase):
    def test_version_comparison(self) -> None:
        self.assertTrue(is_newer_version("0.2.0", "0.1.0"))
        self.assertTrue(is_newer_version("v1.0.0", "0.9.9"))
        self.assertFalse(is_newer_version("0.1.0", "0.1.0"))
        self.assertFalse(is_newer_version("0.0.9", "0.1.0"))

    def test_refuses_mutable_branch_urls(self) -> None:
        with self.assertRaises(ValueError):
            validate_release_asset_url("https://github.com/Rumbuck274/PARMA/archive/refs/heads/main.zip")
        with self.assertRaises(ValueError):
            validate_release_asset_url("https://api.github.com/repos/Rumbuck274/PARMA/zipball/main")
        with self.assertRaises(ValueError):
            validate_release_asset_url("http://github.com/Rumbuck274/PARMA/releases/download/v0.2.0/PARMA-v0.2.0.zip")
        with self.assertRaises(ValueError):
            validate_release_asset_url("https://evil.example/Rumbuck274/PARMA/releases/download/v0.2.0/PARMA-v0.2.0.zip")

        # Valid tagged release zip passes.
        validate_release_asset_url("https://github.com/Rumbuck274/PARMA/releases/download/v0.2.0/PARMA-v0.2.0.zip")

    def test_zip_slip_sibling_prefix_is_rejected(self) -> None:
        from PARMA.updater.github_updater import _is_within_directory

        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "staged"
            stage.mkdir()
            sibling = Path(tmp) / "staged_evil" / "pwn.py"
            self.assertFalse(_is_within_directory(stage, sibling))
            self.assertTrue(_is_within_directory(stage, stage / "PARMA" / "PARMA.py"))

    def test_sha256_verification_strips_prefix_and_fails_on_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "test.zip"
            sample.write_bytes(b"parma-release-bytes")
            digest = hashlib.sha256(b"parma-release-bytes").hexdigest()

            self.assertEqual(normalise_sha256_digest(f"sha256:{digest}"), digest)
            self.assertEqual(verify_sha256(sample, f"sha256:{digest}"), digest)

            with self.assertRaises(ValueError):
                verify_sha256(sample, "sha256:" + ("0" * 64))

    def test_rate_limit_caching_and_24h_cache(self) -> None:
        calls = []
        now_time = [1000000.0]

        release_payload = json.dumps(
            {
                "tag_name": "v0.2.0",
                "html_url": "https://github.com/Rumbuck274/PARMA/releases/tag/v0.2.0",
                "assets": [
                    {
                        "name": "PARMA-v0.2.0.zip",
                        "browser_download_url": "https://github.com/Rumbuck274/PARMA/releases/download/v0.2.0/PARMA-v0.2.0.zip",
                        "digest": "sha256:" + ("a" * 64),
                        "size": 1234,
                    }
                ],
            }
        ).encode("utf-8")

        def fake_urlopen(req, timeout=20):
            calls.append(req.full_url)
            self.assertIn("User-agent", {k.capitalize(): v for k, v in req.headers.items()})
            return _FakeHTTPResponse(release_payload, headers={"X-RateLimit-Remaining": "59"})

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(base_dir=Path(tmp) / ".parma")
            updater = GitHubUpdater(
                config_store=store,
                current_version="0.1.0",
                urlopen_fn=fake_urlopen,
                now_fn=lambda: now_time[0],
            )

            first = updater.check_for_updates(repo_slug="Rumbuck274/PARMA")
            self.assertTrue(first["ok"])
            self.assertTrue(first["update_available"])
            self.assertFalse(first["cached"])
            self.assertEqual(len(calls), 1)

            # Second call within 24 hours serves from cache with zero network calls.
            now_time[0] += 3600.0
            second = updater.check_for_updates(repo_slug="Rumbuck274/PARMA")
            self.assertTrue(second["cached"])
            self.assertEqual(len(calls), 1)

    def test_staged_install_verifies_digest_and_preserves_dot_parma(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parma_cfg_dir = root / ".parma"
            store = ConfigStore(base_dir=parma_cfg_dir)
            store.save_config({"active_provider": "openai_compatible", "providers": {"openai_compatible": {"api_key": "keep-me"}}})

            # Create an existing installed add-in folder.
            install_dir = root / "AddIns" / "PARMA"
            install_dir.mkdir(parents=True)
            (install_dir / "PARMA.py").write_text("# old version\n", encoding="utf-8")

            # Build a fake tagged release zip in memory.
            zip_buf = io.BytesIO()
            with zipfile.ZipFile(zip_buf, "w") as zf:
                zf.writestr("PARMA/PARMA.py", "# new v0.2.0\n")
                zf.writestr("PARMA/PARMA.manifest", '{"version": "0.2.0"}\n')
            zip_bytes = zip_buf.getvalue()
            digest = hashlib.sha256(zip_bytes).hexdigest()

            updater = GitHubUpdater(
                config_store=store,
                current_version="0.1.0",
                urlopen_fn=lambda req, timeout=60: _FakeHTTPResponse(zip_bytes),
            )

            # Unconfirmed call must not overwrite.
            unconfirmed = updater.download_and_install_release(
                download_url="https://github.com/Rumbuck274/PARMA/releases/download/v0.2.0/PARMA-v0.2.0.zip",
                expected_digest=f"sha256:{digest}",
                install_dir=install_dir,
                confirmed=False,
            )
            self.assertFalse(unconfirmed["ok"])
            self.assertTrue(unconfirmed["requires_confirmation"])

            # Confirmed install swaps cleanly and leaves ~/.parma untouched.
            installed = updater.download_and_install_release(
                download_url="https://github.com/Rumbuck274/PARMA/releases/download/v0.2.0/PARMA-v0.2.0.zip",
                expected_digest=f"sha256:{digest}",
                install_dir=install_dir,
                confirmed=True,
            )
            self.assertTrue(installed["ok"])
            self.assertIn("new v0.2.0", (install_dir / "PARMA.py").read_text(encoding="utf-8"))
            self.assertTrue(Path(installed["backup_path"]).exists())
            self.assertEqual(store.get_provider_config("openai_compatible")["api_key"], "keep-me")


if __name__ == "__main__":
    unittest.main()
