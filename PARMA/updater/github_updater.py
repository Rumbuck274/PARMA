"""Safe, manual GitHub Releases updater with SHA-256 verification and staged install.

Triggered strictly on user demand via 'Check for Updates' (never polled on a timer).
Caches release checks for 24 hours in ~/.parma/update_cache.json, respects GitHub
rate-limit headers, refuses mutable branch URLs, verifies asset SHA-256 digests,
and stages extraction in a temp directory without ever touching ~/.parma/.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import urlparse

from ..core.config_store import ConfigStore
from ..core.version import REPO_SLUG, VERSION

# Minimum interval (24 hours) between automatic GitHub API checks unless forced.
CACHE_TTL_SECONDS = 24 * 60 * 60
GITHUB_API_BASE = "https://api.github.com"
ALLOWED_RELEASE_HOSTS = frozenset({"github.com", "www.github.com"})

# URL fragments that point to mutable branch archives instead of immutable tagged releases.
MUTABLE_BRANCH_PATTERNS = (
    "/archive/refs/heads/",
    "/zipball/",
    "/tarball/",
    "/raw/",
    "raw.githubusercontent.com",
)


def parse_semver(version_str: str) -> Tuple[int, int, int]:
    """Parse a semantic version like 'v0.2.1' or '0.2.1' into a 3-int tuple."""
    cleaned = str(version_str or "").strip().lstrip("vV")
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)", cleaned)
    if not match:
        return (0, 0, 0)
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def is_newer_version(latest: str, current: str = VERSION) -> bool:
    """Return True if latest semver is strictly greater than current."""
    return parse_semver(latest) > parse_semver(current)


def validate_release_asset_url(url: str) -> None:
    """Refuse non-HTTPS URLs, non-GitHub hosts, or mutable branch downloads (e.g. main.zip)."""
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise ValueError(f"Refused insecure update URL (must use https): {url}")
    hostname = (parsed.hostname or "").lower()
    if hostname not in ALLOWED_RELEASE_HOSTS:
        raise ValueError(
            f"Refused untrusted update host '{hostname}'. "
            "PARMA only downloads verified releases from github.com."
        )
    lowered = url.lower()
    for forbidden in MUTABLE_BRANCH_PATTERNS:
        if forbidden in lowered:
            raise ValueError(
                f"Refused mutable branch download URL '{url}'. "
                "PARMA only installs verified tagged GitHub Release zip assets."
            )
    if "/releases/download/" not in lowered:
        raise ValueError(
            f"Refused URL '{url}': expected a tagged GitHub Release asset under /releases/download/."
        )


def normalise_sha256_digest(digest: str) -> str:
    """Strip any 'sha256:' prefix and validate a 64-char hex SHA-256 digest."""
    cleaned = str(digest or "").strip()
    if cleaned.lower().startswith("sha256:"):
        cleaned = cleaned[7:].strip()
    if not re.fullmatch(r"[0-9a-fA-F]{64}", cleaned):
        raise ValueError(f"Invalid or missing SHA-256 digest: '{digest}'.")
    return cleaned.lower()


def compute_file_sha256(file_path: Path) -> str:
    """Compute lowercase SHA-256 hex digest of a file on disk using streaming reads."""
    hasher = hashlib.sha256()
    with Path(file_path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def verify_sha256(file_path: Path, expected_digest: str) -> str:
    """Verify file SHA-256 against expected digest, raising ValueError on mismatch."""
    expected = normalise_sha256_digest(expected_digest)
    actual = compute_file_sha256(file_path)
    if actual != expected:
        raise ValueError(
            f"SHA-256 digest mismatch for '{file_path.name}': expected {expected}, got {actual}."
        )
    return actual


def _is_within_directory(base_dir: Path, candidate: Path) -> bool:
    """Return True only if candidate resolves inside base_dir (prevents Zip-Slip traversal)."""
    base_resolved = base_dir.resolve()
    cand_resolved = candidate.resolve()
    if hasattr(cand_resolved, "is_relative_to"):
        # Python 3.9+ safe path-component containment check.
        return cand_resolved.is_relative_to(base_resolved)
    # Fallback for older Python runtimes using os.path.commonpath.
    try:
        return os.path.commonpath([str(base_resolved), str(cand_resolved)]) == str(base_resolved)
    except ValueError:
        return False


class GitHubUpdater:
    """Manual GitHub Releases checker and staged installer."""

    def __init__(
        self,
        config_store: Optional[ConfigStore] = None,
        current_version: str = VERSION,
        urlopen_fn: Optional[Callable[..., Any]] = None,
        now_fn: Optional[Callable[[], float]] = None,
    ) -> None:
        self.config_store = config_store or ConfigStore()
        self.current_version = current_version
        self._urlopen = urlopen_fn or urllib.request.urlopen
        self._now = now_fn or time.time

    def _select_addin_asset(self, assets: list) -> Optional[Dict[str, Any]]:
        """Pick the standard PARMA-vX.Y.Z.zip asset (excluding the ApplicationPlugins Bundle zip)."""
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name", ""))
            if name.startswith("PARMA-v") and name.endswith(".zip") and "Bundle" not in name:
                return asset
        return None

    def check_for_updates(
        self,
        repo_slug: Optional[str] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        """Check GitHub Releases for a newer tagged version, honouring 24h cache and rate limits."""
        cfg = self.config_store.load_config()
        slug = (repo_slug or cfg.get("repo_slug") or REPO_SLUG).strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", slug):
            return {"ok": False, "message": f"Invalid GitHub repository slug: '{slug}'."}

        now = float(self._now())
        cache = self.config_store.load_update_cache()

        # Respect any active GitHub API rate-limit backoff window before hitting the network.
        retry_until = float(cache.get("retry_after_until", 0) or 0)
        if retry_until > now:
            wait_mins = max(1, int((retry_until - now + 59) // 60))
            return {
                "ok": False,
                "rate_limited": True,
                "cached": True,
                "current_version": self.current_version,
                "message": f"GitHub API rate limit active. Try again in about {wait_mins} minute(s).",
            }

        # Serve the 24-hour cached result if the repo slug matches and cache is fresh.
        checked_at = float(cache.get("checked_at", 0) or 0)
        if (
            not force
            and cache.get("repo_slug") == slug
            and (now - checked_at) < CACHE_TTL_SECONDS
            and cache.get("release_info")
        ):
            info = dict(cache["release_info"])
            info["cached"] = True
            return info

        url = f"{GITHUB_API_BASE}/repos/{slug}/releases/latest"
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"PARMA-Fusion-AddIn/{self.current_version}",
            },
            method="GET",
        )

        try:
            with self._urlopen(req, timeout=20) as resp:
                headers = {k.lower(): v for k, v in getattr(resp, "headers", {}).items()}
                raw_data = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
            retry_after = self._compute_backoff(headers, now)
            if retry_after > now:
                cache["retry_after_until"] = retry_after
                self.config_store.save_update_cache(cache)
            if exc.code == 404:
                return {
                    "ok": True,
                    "update_available": False,
                    "current_version": self.current_version,
                    "message": f"No published GitHub Releases were found yet for {slug}.",
                }
            return {
                "ok": False,
                "rate_limited": exc.code in (403, 429),
                "current_version": self.current_version,
                "message": f"GitHub Releases check failed with HTTP {exc.code}.",
            }
        except urllib.error.URLError as exc:
            return {
                "ok": False,
                "current_version": self.current_version,
                "message": f"Could not connect to GitHub Releases: {exc.reason}",
            }
        except (TimeoutError, socket.timeout):
            return {
                "ok": False,
                "current_version": self.current_version,
                "message": "GitHub Releases check timed out.",
            }

        try:
            release = json.loads(raw_data)
        except json.JSONDecodeError as exc:
            return {
                "ok": False,
                "current_version": self.current_version,
                "message": f"GitHub Releases returned invalid JSON: {exc}",
            }

        tag_name = str(release.get("tag_name", "")).strip()
        latest_version = tag_name.lstrip("vV")
        asset = self._select_addin_asset(release.get("assets", []))

        asset_info = None
        if asset is not None:
            asset_info = {
                "name": asset.get("name", ""),
                "download_url": asset.get("browser_download_url", ""),
                "digest": asset.get("digest", ""),
                "size": asset.get("size", 0),
            }

        update_available = is_newer_version(latest_version, self.current_version)
        result = {
            "ok": True,
            "cached": False,
            "repo_slug": slug,
            "current_version": self.current_version,
            "latest_version": latest_version,
            "tag_name": tag_name,
            "html_url": release.get("html_url", ""),
            "update_available": update_available,
            "asset": asset_info,
            "message": (
                f"Update available: v{latest_version} (installed: v{self.current_version})."
                if update_available
                else f"PARMA v{self.current_version} is up to date."
            ),
        }

        backoff_until = self._compute_backoff(headers, now)
        self.config_store.save_update_cache(
            {
                "repo_slug": slug,
                "checked_at": now,
                "rate_limit_remaining": headers.get("x-ratelimit-remaining", ""),
                "retry_after_until": backoff_until,
                "release_info": result,
            }
        )
        return result

    def _compute_backoff(self, headers: Dict[str, str], now: float) -> float:
        """Compute Unix timestamp until which GitHub API calls should back off."""
        retry_after = headers.get("retry-after")
        if retry_after and str(retry_after).isdigit():
            return now + int(retry_after)
        remaining = headers.get("x-ratelimit-remaining")
        if remaining is not None and str(remaining).strip() == "0":
            reset = headers.get("x-ratelimit-reset")
            if reset and str(reset).isdigit():
                return max(now + 60, float(int(reset)))
            return now + 3600
        return 0.0

    def download_and_install_release(
        self,
        download_url: str,
        expected_digest: str,
        install_dir: Path,
        confirmed: bool = False,
    ) -> Dict[str, Any]:
        """Download a tagged release zip, verify SHA-256, stage, backup, and swap.

        Requires confirmed=True and NEVER touches ~/.parma/. If copying the
        staged files fails after moving the old folder aside, automatically
        restores the backup so Fusion is never left with a missing add-in.
        """
        if not confirmed:
            return {
                "ok": False,
                "requires_confirmation": True,
                "message": "Explicit user confirmation is required before overwriting PARMA add-in files.",
            }

        validate_release_asset_url(download_url)
        normalise_sha256_digest(expected_digest)

        target_dir = Path(install_dir).resolve()
        if target_dir.name == ".parma" or ".parma" in target_dir.parts:
            raise ValueError("Updater will never modify ~/.parma/.")

        with tempfile.TemporaryDirectory(prefix="parma_update_") as tmp_str:
            tmp_root = Path(tmp_str)
            zip_path = tmp_root / "release.zip"

            req = urllib.request.Request(
                download_url,
                headers={"User-Agent": f"PARMA-Fusion-AddIn/{self.current_version}"},
                method="GET",
            )
            with self._urlopen(req, timeout=60) as resp:
                zip_path.write_bytes(resp.read())

            # Verify cryptographic integrity before extracting any archive bytes.
            verified_hash = verify_sha256(zip_path, expected_digest)

            stage_dir = tmp_root / "staged"
            stage_dir.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zip_path, "r") as zf:
                for member in zf.infolist():
                    member_path = stage_dir / member.filename
                    if not _is_within_directory(stage_dir, member_path):
                        raise ValueError(f"Unsafe zip path traversal detected: {member.filename}")
                zf.extractall(stage_dir)

            staged_parma = stage_dir / "PARMA"
            if not (staged_parma / "PARMA.py").is_file() or not (staged_parma / "PARMA.manifest").is_file():
                raise ValueError(
                    "Release archive is missing required PARMA/PARMA.py or PARMA/PARMA.manifest files."
                )

            backup_path: Optional[Path] = None
            if target_dir.exists():
                stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
                backup_path = target_dir.parent / f"{target_dir.name}.backup_{stamp}"
                shutil.move(str(target_dir), str(backup_path))

            try:
                shutil.copytree(staged_parma, target_dir)
            except Exception:
                # Roll back the backup if installation failed partway through.
                if target_dir.exists():
                    shutil.rmtree(target_dir, ignore_errors=True)
                if backup_path is not None and backup_path.exists():
                    shutil.move(str(backup_path), str(target_dir))
                raise

        return {
            "ok": True,
            "installed_path": str(target_dir),
            "backup_path": str(backup_path) if backup_path else "",
            "sha256": verified_hash,
            "message": (
                "PARMA update installed cleanly. Your local ~/.parma/ settings were untouched. "
                "Please stop and restart PARMA in Fusion's Scripts and Add-Ins dialog (Shift+S), "
                "or restart Fusion to load the new version."
            ),
        }
