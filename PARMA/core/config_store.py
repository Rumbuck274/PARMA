"""Local-only configuration, metric presets, and update cache under ~/.parma/.

All API keys, endpoints, model preferences, editable metric tolerance presets,
and GitHub update cache files live strictly outside the add-in folder and git
repository so updates never overwrite user settings and secrets are never
packaged or committed.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .version import REPO_SLUG

DEFAULT_CONFIG: Dict[str, Any] = {
    "active_provider": "openai_compatible",
    "repo_slug": REPO_SLUG,
    "review_only_default": False,
    "include_summary_default": False,
    "providers": {
        "openai_compatible": {
            "endpoint_url": "http://127.0.0.1:11434/v1/chat/completions",
            "api_key": "",
            "model": "qwen2.5-coder:7b",
            "timeout_seconds": 60,
        }
    },
}

DEFAULT_METRIC_PRESETS: List[Dict[str, Any]] = [
    {
        "name": "slip_fit_clearance",
        "expression": "0.15 mm",
        "unit": "mm",
        "category": "Fits",
        "comment": "Standard machined slip-fit radial clearance (metric).",
    },
    {
        "name": "press_fit_interference",
        "expression": "-0.03 mm",
        "unit": "mm",
        "category": "Fits",
        "comment": "Light press-fit interference allowance for aluminium or steel.",
    },
    {
        "name": "fdm_moving_clearance",
        "expression": "0.30 mm",
        "unit": "mm",
        "category": "3D Printing",
        "comment": "Typical FDM 3D-printed clearance for sliding or rotating parts.",
    },
    {
        "name": "fdm_snug_fit_clearance",
        "expression": "0.15 mm",
        "unit": "mm",
        "category": "3D Printing",
        "comment": "Snug friction-fit clearance for calibrated FDM printers.",
    },
    {
        "name": "m3_clearance_hole",
        "expression": "3.4 mm",
        "unit": "mm",
        "category": "Fasteners",
        "comment": "ISO 273 medium clearance hole for an M3 metric bolt.",
    },
    {
        "name": "m4_clearance_hole",
        "expression": "4.5 mm",
        "unit": "mm",
        "category": "Fasteners",
        "comment": "ISO 273 medium clearance hole for an M4 metric bolt.",
    },
    {
        "name": "m5_clearance_hole",
        "expression": "5.5 mm",
        "unit": "mm",
        "category": "Fasteners",
        "comment": "ISO 273 medium clearance hole for an M5 metric bolt.",
    },
    {
        "name": "m6_clearance_hole",
        "expression": "6.6 mm",
        "unit": "mm",
        "category": "Fasteners",
        "comment": "ISO 273 medium clearance hole for an M6 metric bolt.",
    },
    {
        "name": "m8_clearance_hole",
        "expression": "9.0 mm",
        "unit": "mm",
        "category": "Fasteners",
        "comment": "ISO 273 medium clearance hole for an M8 metric bolt.",
    },
]

SECRET_FIELD_MARKERS = ("key", "secret", "token", "password", "auth")


def mask_secret(value: Optional[str]) -> str:
    """Return a masked representation of a secret without exposing the full value."""
    if not value:
        return ""
    cleaned = str(value).strip()
    if len(cleaned) <= 4:
        return "****"
    return "****" + cleaned[-4:]


def _is_secret_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in SECRET_FIELD_MARKERS)


class ConfigStore:
    """Manages local PARMA storage under ~/.parma/."""

    def __init__(self, base_dir: Optional[Path] = None) -> None:
        self.base_dir = Path(base_dir) if base_dir is not None else Path.home() / ".parma"
        self.config_path = self.base_dir / "config.json"
        self.presets_path = self.base_dir / "presets.json"
        self.update_cache_path = self.base_dir / "update_cache.json"
        self.providers_dir = self.base_dir / "providers"

    def ensure_dirs(self) -> None:
        """Create ~/.parma and ~/.parma/providers if they do not exist."""
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.providers_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            try:
                os.chmod(self.base_dir, 0o700)
            except OSError:
                pass

    def _atomic_write_json(self, path: Path, data: Any, restrictive: bool = False) -> None:
        self.ensure_dirs()
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".parma_tmp_", suffix=".json")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            if restrictive and os.name == "posix":
                try:
                    os.chmod(tmp_path, 0o600)
                except OSError:
                    pass
            os.replace(tmp_path, path)
            if restrictive and os.name == "posix":
                try:
                    os.chmod(path, 0o600)
                except OSError:
                    pass
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    def load_config(self) -> Dict[str, Any]:
        """Load local configuration, seeding defaults if config.json does not exist."""
        self.ensure_dirs()
        if not self.config_path.exists():
            config = copy.deepcopy(DEFAULT_CONFIG)
            self.save_config(config)
            return config

        try:
            with self.config_path.open("r", encoding="utf-8") as handle:
                loaded = json.load(handle)
        except (OSError, json.JSONDecodeError):
            loaded = {}

        merged = copy.deepcopy(DEFAULT_CONFIG)
        if isinstance(loaded, dict):
            for key, value in loaded.items():
                if key == "providers" and isinstance(value, dict):
                    for pid, pcfg in value.items():
                        if isinstance(pcfg, dict):
                            base_pcfg = merged["providers"].get(pid, {})
                            base_pcfg.update(pcfg)
                            merged["providers"][pid] = base_pcfg
                else:
                    merged[key] = value
        return merged

    def save_config(self, config: Dict[str, Any]) -> None:
        """Persist local configuration with restrictive file permissions."""
        self._atomic_write_json(self.config_path, config, restrictive=True)

    def get_provider_config(self, provider_id: str) -> Dict[str, Any]:
        """Return the raw local configuration dictionary for a specific provider."""
        cfg = self.load_config()
        providers = cfg.get("providers", {})
        return copy.deepcopy(providers.get(provider_id, {}))

    def update_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        """Merge user settings updates while preserving existing masked secrets.

        If a secret field arrives as empty or starts with '****', the stored
        secret is kept unless explicitly cleared via a clear_secrets list.
        """
        cfg = self.load_config()
        clear_secrets = set(updates.get("clear_secrets", []) or [])

        for top_key in ("active_provider", "repo_slug", "review_only_default", "include_summary_default"):
            if top_key in updates:
                cfg[top_key] = updates[top_key]

        provider_updates = updates.get("providers", {})
        if isinstance(provider_updates, dict):
            cfg.setdefault("providers", {})
            for pid, pcfg in provider_updates.items():
                if not isinstance(pcfg, dict):
                    continue
                existing = cfg["providers"].setdefault(pid, {})
                for field_key, field_val in pcfg.items():
                    clear_token = f"{pid}.{field_key}"
                    if _is_secret_key(field_key):
                        if clear_token in clear_secrets:
                            existing[field_key] = ""
                        elif isinstance(field_val, str) and field_val.strip() and not field_val.startswith("****"):
                            existing[field_key] = field_val.strip()
                        # Ignore blank or masked placeholders so saved keys are not wiped accidentally.
                    else:
                        existing[field_key] = field_val

        self.save_config(cfg)
        return cfg

    def get_sanitised_config(self) -> Dict[str, Any]:
        """Return a copy of config with all secret fields masked for safe UI display."""
        cfg = self.load_config()
        sanitised = copy.deepcopy(cfg)
        providers = sanitised.get("providers", {})
        for pid, pcfg in providers.items():
            if not isinstance(pcfg, dict):
                continue
            for key, value in list(pcfg.items()):
                if _is_secret_key(key):
                    pcfg[key] = mask_secret(str(value or ""))
        return sanitised

    def load_presets(self) -> List[Dict[str, Any]]:
        """Load editable metric clearance presets, seeding defaults on first run."""
        self.ensure_dirs()
        if not self.presets_path.exists():
            presets = copy.deepcopy(DEFAULT_METRIC_PRESETS)
            self.save_presets(presets)
            return presets
        try:
            with self.presets_path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, list):
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return copy.deepcopy(DEFAULT_METRIC_PRESETS)

    def save_presets(self, presets: List[Dict[str, Any]]) -> None:
        """Save editable metric presets to ~/.parma/presets.json."""
        self._atomic_write_json(self.presets_path, presets, restrictive=False)

    def load_update_cache(self) -> Dict[str, Any]:
        """Load cached GitHub release metadata from ~/.parma/update_cache.json."""
        if not self.update_cache_path.exists():
            return {}
        try:
            with self.update_cache_path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def save_update_cache(self, cache_data: Dict[str, Any]) -> None:
        """Persist GitHub release check cache."""
        self._atomic_write_json(self.update_cache_path, cache_data, restrictive=False)
