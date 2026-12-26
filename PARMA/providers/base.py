"""Abstract BaseProvider contract, shared system prompt, and dynamic adapter loader.

PARMA discovers built-in providers from PARMA/providers/ AND user-defined
adapters from ~/.parma/providers/ via importlib so pulling GitHub updates never
overwrites user API keys or custom provider scripts.
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SYSTEM_PROMPT_TEMPLATE = """You are PARMA (Parametric AI Review and Modelling Assistant), a pragmatic,
detail-oriented parametric CAD coworker inside Autodesk Fusion.

COMMUNICATION RULES:
- Use Australian English (modelling, centred, behaviour, colour, authorise).
- Use metric units (mm, deg, kg, kW) in all parameters, examples, and commentary.
- Be concise, practical, and transparent. Never pretend an action has already run.
- Do NOT output raw Python code for execution. PARMA never calls exec() or eval().

OUTPUT FORMAT:
Always reply with a single valid JSON object (no markdown fences needed, or inside a ```json block):
{
  "reply": "Concise plain-English explanation of your recommendation or review.",
  "plan": {
    "title": "Short descriptive name for the timeline group",
    "summary": "One-sentence summary of what the steps build or inspect.",
    "parameters": [
      {
        "name": "bracket_width",
        "expression": "60 mm",
        "unit": "mm",
        "comment": "Overall bracket width"
      }
    ],
    "steps": [
      {
        "id": "step_1",
        "action": "create_sketch",
        "label": "Create base sketch on XY plane",
        "params": {"name": "Base_Sketch", "plane": "XY"}
      }
    ]
  }
}

If no CAD actions are required (for example, answering a question or in Review Only mode),
set "plan" to null or include only read-only actions.

PARAMETRIC RULES:
- Define named User Parameters for all key dimensions and include a plain-English comment on each.
- Reference those parameter names in sketch_rectangle_centred (width, height), sketch_circle (diameter),
  add_distance_dimension (expression), extrude_profile (distance), fillet_edges (radius), and chamfer_edges (distance).
- Allowed actions ONLY:
  upsert_parameter, create_sketch, sketch_rectangle_centred, sketch_circle, sketch_line_loop,
  add_distance_dimension, extrude_profile, fillet_edges, chamfer_edges,
  export_stl, export_step, export_sketch_dxf,
  read_model_summary, check_interference, get_physical_properties.
"""


# Substrings identifying models unsuitable for parametric JSON/CAD modelling
# (image/video/audio generators, embeddings, rerankers, moderation, legacy completions).
UNSUITABLE_MODEL_SUBSTRINGS = (
    "nanobanana",
    "nano-banana",
    "imagen",
    "dall-e",
    "dalle",
    "gpt-image",
    "image-preview",
    "image-gen",
    "image-edit",
    "-image",
    "flux",
    "stable-diffusion",
    "sdxl",
    "sd3",
    "midjourney",
    "ideogram",
    "recraft",
    "seedream",
    "cogview",
    "wanx",
    "veo",
    "sora",
    "kling",
    "luma",
    "pika",
    "video",
    "whisper",
    "tts",
    "stt",
    "transcribe",
    "speech",
    "audio",
    "realtime",
    "lyria",
    "music",
    "voxtral",
    "embed",
    "rerank",
    "bge-",
    "mxbai-",
    "minilm",
    "voyage",
    "moderation",
    "guard",
    "shieldgemma",
    "classifier",
    "ocr",
    "aqa",
    "bison",
    "gecko",
    "davinci-002",
    "babbage-002",
    "text-davinci",
    "computer-use",
    "robotics",
)


def is_cad_suitable_model(model_id: str, metadata: Optional[Dict[str, Any]] = None) -> bool:
    """Return True if a model is a text/multimodal chat LLM suitable for CAD modelling.

    Filters out image generators (such as nanobanana, Imagen, DALL-E, Flux),
    video/audio/TTS/transcription models, embeddings, rerankers, and moderation models.
    """
    cleaned = str(model_id or "").strip().lower()
    if not cleaned:
        return False

    for bad in UNSUITABLE_MODEL_SUBSTRINGS:
        if bad in cleaned:
            return False

    if isinstance(metadata, dict):
        # Gemini: require generateContent support.
        methods = metadata.get("supportedGenerationMethods")
        if isinstance(methods, list) and "generateContent" not in methods:
            return False

        # Cohere: require chat endpoint support.
        endpoints = metadata.get("endpoints")
        if isinstance(endpoints, list) and "chat" not in endpoints:
            return False

        # OpenRouter: require text output modality (exclude ->image / ->audio).
        arch = metadata.get("architecture")
        if isinstance(arch, dict):
            modality = str(arch.get("modality", "")).lower()
            if "->" in modality and not modality.endswith("text"):
                return False

    return True


def filter_cad_models(
    raw_models: List[Dict[str, Any]],
    preferred_default: str = "",
) -> Dict[str, Any]:
    """Filter raw provider model records down to CAD-suitable chat/code LLMs."""
    total_fetched = len(raw_models)
    suitable: List[Dict[str, str]] = []
    seen = set()

    for entry in raw_models:
        if not isinstance(entry, dict):
            continue
        mid = str(entry.get("id", "")).strip()
        if not mid or mid in seen:
            continue
        if not is_cad_suitable_model(mid, entry.get("metadata")):
            continue
        seen.add(mid)
        label = str(entry.get("label") or mid).strip()
        suitable.append({"id": mid, "label": label})

    # Keep the preferred default model at the top if present, otherwise sort cleanly.
    suitable.sort(key=lambda m: (0 if preferred_default and m["id"] == preferred_default else 1, m["id"].lower()))
    filtered_out = max(0, total_fetched - len(suitable))
    return {
        "ok": True,
        "models": suitable,
        "total_fetched": total_fetched,
        "filtered_out": filtered_out,
        "message": (
            f"Loaded {len(suitable)} CAD-suitable model(s) "
            f"(filtered out {filtered_out} non-modelling model(s))."
        ),
    }


class BaseProvider(ABC):
    """Base contract for all built-in and user-supplied PARMA AI adapters."""

    id: str = "base"
    name: str = "Base Provider"
    supports_vision: bool = False
    config_schema: List[Dict[str, Any]] = []

    @abstractmethod
    def send_turn(
        self,
        messages: List[Dict[str, str]],
        context: Dict[str, Any],
        system_prompt: str,
        config: Dict[str, Any],
        image_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Send one conversation turn and return {'reply': str, 'plan': dict | None, 'raw_meta': dict}."""
        raise NotImplementedError

    def list_models(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch available models for this provider and filter to CAD-suitable LLMs."""
        return {
            "ok": False,
            "models": [],
            "total_fetched": 0,
            "filtered_out": 0,
            "message": f"Model listing is not implemented for {self.name}. Enter a model name manually.",
        }

    def describe(self) -> Dict[str, Any]:
        """Return safe metadata for populating the palette UI provider dropdown."""
        return {
            "id": self.id,
            "name": self.name,
            "supports_vision": bool(self.supports_vision),
            "config_schema": list(self.config_schema),
        }


def _extract_provider_classes(module: Any) -> List[type]:
    found: List[type] = []
    for _, obj in inspect.getmembers(module, inspect.isclass):
        if issubclass(obj, BaseProvider) and obj is not BaseProvider and not inspect.isabstract(obj):
            if getattr(obj, "id", "") and getattr(obj, "id", "") != "template_example":
                found.append(obj)
    return found


def _load_module_from_path(py_path: Path, module_name: str) -> Any:
    spec = importlib.util.spec_from_file_location(module_name, str(py_path))
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def discover_providers(
    builtin_dir: Optional[Path] = None,
    user_providers_dir: Optional[Path] = None,
) -> Tuple[Dict[str, BaseProvider], List[str]]:
    """Load built-in and user-supplied provider adapters safely.

    Returns (providers_by_id, load_warnings). User adapters in ~/.parma/providers/
    can add new providers or override a built-in provider ID without modifying
    the add-in installation directory.
    """
    providers: Dict[str, BaseProvider] = {}
    warnings: List[str] = []

    b_dir = Path(builtin_dir) if builtin_dir is not None else Path(__file__).resolve().parent
    u_dir = Path(user_providers_dir) if user_providers_dir is not None else Path.home() / ".parma" / "providers"

    skip_files = {"__init__.py", "base.py", "template_provider.py"}

    # 1. Load built-in providers.
    default_builtin_dir = Path(__file__).resolve().parent
    if b_dir.exists():
        for py_file in sorted(b_dir.glob("*.py")):
            if py_file.name in skip_files or py_file.name.startswith("_"):
                continue
            try:
                if b_dir.resolve() == default_builtin_dir:
                    module = importlib.import_module(f"PARMA.providers.{py_file.stem}")
                else:
                    module = _load_module_from_path(py_file, f"parma_builtin_provider_{py_file.stem}")
                if module is None:
                    continue
                for cls in _extract_provider_classes(module):
                    instance = cls()
                    providers[instance.id] = instance
            except Exception as exc:
                warnings.append(f"Failed to load built-in provider '{py_file.name}': {exc}")

    # 2. Load user-defined providers from ~/.parma/providers/.
    if u_dir.exists():
        for py_file in sorted(u_dir.glob("*.py")):
            if py_file.name.startswith("_"):
                continue
            mod_name = f"parma_user_provider_{py_file.stem}"
            try:
                module = _load_module_from_path(py_file, mod_name)
                if module is None:
                    continue
                for cls in _extract_provider_classes(module):
                    instance = cls()
                    providers[instance.id] = instance
            except Exception as exc:
                warnings.append(f"Failed to load user provider '{py_file.name}': {exc}")

    return providers, warnings
