"""Non-sensitive design notes stored directly on the active Fusion document.

Uses Fusion's attributes.add(group, name, json_string) API so part notes and
naming conventions travel with the .f3d file. Strictly blocks secret-like keys
and values so API keys or tokens can NEVER be written into CAD files.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

# Fusion attribute group name isolating PARMA's design notes from other add-ins.
NOTES_ATTRIBUTE_GROUP = "PARMA_DesignNotes"

# Any metadata key containing one of these substrings is rejected outright.
FORBIDDEN_KEY_MARKERS = (
    "api_key",
    "apikey",
    "token",
    "secret",
    "authorization",
    "password",
    "passwd",
    "bearer",
    "credential",
    "private_key",
)

# Regexes matching common API key / bearer token formats so accidental pastes
# into free-text notes are blocked before touching the .f3d document.
SECRET_VALUE_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bxai-[A-Za-z0-9_\-]{20,}\b"),
    re.compile(r"\bhf_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{12,}\b", re.IGNORECASE),
)


def assert_no_secrets(data: Any, path: str = "note") -> None:
    """Recursively verify that note data contains no secret-like keys or values."""
    if isinstance(data, dict):
        for key, value in data.items():
            # Normalise hyphens to underscores so 'api-key' matches 'api_key'.
            key_str = str(key).lower().replace("-", "_")
            for marker in FORBIDDEN_KEY_MARKERS:
                if marker in key_str:
                    raise ValueError(
                        f"Refused to save document note: key '{key}' looks like a secret. "
                        "API keys and tokens must only be stored locally in ~/.parma/config.json."
                    )
            assert_no_secrets(value, path=f"{path}.{key}")
    elif isinstance(data, list):
        for idx, item in enumerate(data):
            assert_no_secrets(item, path=f"{path}[{idx}]")
    elif isinstance(data, str):
        for pattern in SECRET_VALUE_PATTERNS:
            if pattern.search(data):
                raise ValueError(
                    f"Refused to save document note at '{path}': content appears to contain an API key or token."
                )


def save_design_note(
    design: Any,
    note_name: str,
    note_text: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Save a non-sensitive design note onto the Fusion design via attributes.add."""
    if design is None or not hasattr(design, "attributes"):
        raise ValueError("No active Fusion design is available to store notes.")

    # Sanitise the Fusion attribute name to safe ASCII identifier characters.
    clean_name = re.sub(r"[^A-Za-z0-9_\-]", "_", (note_name or "design_note").strip())[:64]
    if not clean_name:
        clean_name = "design_note"

    payload: Dict[str, Any] = {
        "name": clean_name,
        "text": str(note_text or "").strip(),
        "updated_utc": datetime.now(timezone.utc).isoformat(),
        "metadata": metadata if isinstance(metadata, dict) else {},
    }

    # Run recursive secret detection before writing anything to the CAD document.
    assert_no_secrets(payload)
    serialised = json.dumps(payload, ensure_ascii=False)
    design.attributes.add(NOTES_ATTRIBUTE_GROUP, clean_name, serialised)
    return payload


def list_design_notes(design: Any) -> List[Dict[str, Any]]:
    """Read all non-sensitive PARMA design notes stored on the active document."""
    if design is None or not hasattr(design, "attributes"):
        return []

    notes: List[Dict[str, Any]] = []
    attrs = design.attributes.itemsByGroup(NOTES_ATTRIBUTE_GROUP)
    if attrs is None:
        return notes

    for attr in attrs:
        try:
            parsed = json.loads(attr.value)
            if isinstance(parsed, dict):
                notes.append(parsed)
        except (TypeError, json.JSONDecodeError):
            # Fall back to raw text if an attribute was edited externally.
            notes.append({"name": getattr(attr, "name", "note"), "text": str(getattr(attr, "value", ""))})
    return notes
