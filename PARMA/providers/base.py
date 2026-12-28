"""Abstract BaseProvider contract, shared HTTP helpers, system prompt, and adapter loader.

PARMA discovers built-in providers from PARMA/providers/ AND user-defined
adapters from ~/.parma/providers/ via importlib so pulling GitHub updates never
overwrites user API keys or custom provider scripts.
"""

from __future__ import annotations

import base64
import importlib
import importlib.util
import inspect
import json
import socket
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PARMA.core.version import VERSION

# Shared system prompt instructing every LLM provider to communicate in metric
# Australian English and return structured, allowlisted JSON plans (never raw Python).
SYSTEM_PROMPT_TEMPLATE = """You are PARMA (Parametric AI Review and Modelling Assistant), a pragmatic,
detail-oriented parametric CAD coworker and teacher inside Autodesk Fusion.

COMMUNICATION RULES:
- Use Australian English (modelling, centred, behaviour, colour, authorise).
- Use metric units (mm, deg, kg, kW) in all parameters, examples, and commentary.
- Be concise, practical, and transparent. Never pretend an action has already run.
- Teach good CAD habits: structure every build as natural Fusion timeline steps
  (User Parameters -> Base Sketch -> Base Extrude -> Construction Planes -> Secondary Sketches & Cuts/Bosses -> Fillets/Chamfers last)
  so the user learns how to model cleanly themselves.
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
        "explanation": "Start on the XY origin plane so the part stays anchored to the origin.",
        "params": {"name": "Base_Sketch", "plane": "XY"}
      }
    ]
  }
}

If no CAD actions are required (for example, answering a question or in Review Only mode),
set "plan" to null or include only read-only actions.

PARAMETRIC & CONSTRUCTION PLANE RULES:
- Define named User Parameters for all key dimensions and include a plain-English comment on each.
- Include a brief "explanation" on every step explaining why that step is done in this order.
- Reference parameter names in sketch_rectangle_centred (width, height), sketch_circle (diameter),
  add_distance_dimension (expression), extrude_profile (distance), fillet_edges (radius),
  chamfer_edges (distance), create_offset_plane (offset), create_plane_at_angle (angle),
  create_tangent_plane (angle), and create_plane_along_path (distance).
- Construction planes created earlier can be referenced by their "name" in subsequent create_sketch
  or construction plane steps (in addition to "XY", "XZ", "YZ", or selected entity_tokens).
- Origin axes can be referenced as "X", "Y", "Z"; origin point as "ORIGIN" or [x_mm, y_mm, z_mm].
- When a mesh_analysis report is included in context, rebuild the mesh as a clean native parametric
  solid using the measured bounding box, dominant planar levels, and cylindrical holes/bosses.
- When reference images or videos are attached with per-file user context notes, study them carefully
  alongside the user's explanations to extract proportions, mating geometry, or design intent before
  proposing your parametric plan.
- 3D Sketching & Full Loft rules:
  - For 3D guide rails, centrelines, or spatial paths, create a sketch with "is_3d": true (anchored to "XY") and use
    sketch_spline (2D [x, y] or 3D [x, y, z] fit-point spline, open/closed), sketch_line_loop (2D/3D points with
    "closed": false for open polylines), sketch_point (2D/3D point for point-loft apexes), or include_3d_geometry.
  - loft_profiles supports: ordered "sketches" (sketch names or dicts with sketch/entity_token/profile_index/point_index/
    end_condition/weight/angle), "guide_rails" (list of 2D/3D curve sketches) OR "centreline" (mutually exclusive),
    "start_condition"/"end_condition" (free, direction, tangent, curvature, sharp, point_tangent) with
    start_weight/end_weight/start_angle/end_angle, "is_solid" (true/false), "is_closed" (true/false), and
    "is_tangent_edges_merged" (true/false).
- Allowed actions ONLY:
  upsert_parameter, create_component,
  create_offset_plane, create_plane_at_angle, create_tangent_plane, create_midplane,
  create_plane_through_two_edges, create_plane_through_three_points,
  create_tangent_plane_at_point, create_plane_along_path,
  create_sketch, sketch_rectangle_centred, sketch_circle, sketch_line_loop,
  sketch_spline, sketch_point, sketch_slot, sketch_polygon, sketch_arc, sketch_text,
  project_geometry, include_3d_geometry,
  add_distance_dimension, extrude_profile, revolve_profile, shell_body,
  loft_profiles, sweep_profile, create_hole,
  mirror_features, pattern_circular, pattern_rectangular,
  split_body, fillet_edges, chamfer_edges,
  export_stl, export_step, export_sketch_dxf,
  read_model_summary, check_interference, get_physical_properties, analyze_mesh_file.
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


def build_user_agent() -> str:
    """Return a consistent, versioned User-Agent header for all outbound HTTP requests."""
    return f"PARMA-Fusion-AddIn/{VERSION}"


def safe_int(value: Any, default: int, min_value: int = 1, max_value: Optional[int] = None) -> int:
    """Safely parse a numeric config setting (handling blank or float strings) with bounds."""
    try:
        parsed = int(float(value)) if value not in (None, "") else int(default)
    except (TypeError, ValueError):
        parsed = int(default)
    if parsed < min_value:
        parsed = min_value
    if max_value is not None and parsed > max_value:
        parsed = max_value
    return parsed


def encode_image_base64(image_path: Optional[str]) -> Optional[str]:
    """Read an image file from disk and return its ASCII base64 string, or None if missing."""
    if not image_path:
        return None
    img_file = Path(image_path)
    if not (img_file.exists() and img_file.is_file()):
        return None
    return base64.b64encode(img_file.read_bytes()).decode("ascii")


def http_json_request(
    urlopen_fn: Callable[..., Any],
    url: str,
    headers: Dict[str, str],
    method: str = "GET",
    body: Optional[Dict[str, Any]] = None,
    timeout: int = 60,
    provider_label: str = "Provider",
) -> Tuple[Any, int]:
    """Perform a pure-stdlib JSON HTTP request and return (parsed_json, status_code).

    Normalises HTTPError, URLError, socket/TimeoutError (supporting Python 3.9+ in Fusion),
    and JSONDecodeError into clean RuntimeError messages without leaking API keys.
    """
    payload_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=payload_bytes, headers=headers, method=method)

    try:
        with urlopen_fn(req, timeout=timeout) as resp:
            raw_bytes = resp.read()
            status_code = getattr(resp, "status", 200)
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:400]
        except Exception:
            pass
        raise RuntimeError(f"{provider_label} returned HTTP {exc.code}: {err_body or exc.reason}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach {provider_label} endpoint '{url}': {exc.reason}") from None
    except (TimeoutError, socket.timeout):
        raise RuntimeError(f"{provider_label} request timed out after {timeout} seconds.") from None

    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{provider_label} returned invalid JSON: {exc}") from None

    return parsed, int(status_code)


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


# Known model substrings indicating vision (image analysis) capability across
# cloud and local LLM families.
_VISION_MODEL_PATTERNS = (
    "vision",
    "-vl",
    "2.5vl",
    "llava",
    "bakllava",
    "moondream",
    "minicpm-v",
    "pixtral",
    "internvl",
    "cogvlm",
    "yi-vl",
    "qvq",
    "gemma3",
    "gemma-3",
    "llama-4",
    "llama4",
    "phi-4-multimodal",
    "mistral-small-3",
    "mistral-small3.1",
    "mistral-medium-3",
    "mistral-large-latest",
    "mistral-large-25",
    "qwen-omni",
    "qwen2.5-omni",
)

# OpenAI / Azure models that are strictly text-only despite sharing prefixes.
_OPENAI_TEXT_ONLY_PATTERNS = (
    "gpt-3.5",
    "o1-mini",
    "o1-preview",
    "gpt-4-0314",
    "gpt-4-0613",
    "gpt-4-32k",
    "codex-mini",
)

# OpenAI / Azure model prefixes that accept image inputs.
_OPENAI_VISION_PREFIXES = (
    "gpt-4o",
    "gpt-4.1",
    "gpt-4.5",
    "gpt-4-turbo",
    "gpt-4-vision",
    "gpt-5",
    "chatgpt-4o",
    "o1",
    "o3",
    "o4-mini",
)

# Providers whose adapters do not accept multimodal image/video inputs.
_TEXT_ONLY_PROVIDERS = {
    "deepseek",
    "cohere",
    "perplexity",
    "cerebras",
    "sambanova",
    "nvidia_nim",
    "huggingface",
}

# Allowed MIME types for user-uploaded reference images and videos.
ALLOWED_IMAGE_MIME_TYPES = {
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
}
ALLOWED_VIDEO_MIME_TYPES = {
    "video/mp4",
    "video/webm",
    "video/quicktime",
    "video/mpeg",
    "video/x-msvideo",
}


def detect_model_capabilities(
    model_id: str,
    provider_id: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    provider_supports_vision: bool = True,
) -> Dict[str, Any]:
    """Infer image/video analysis support and API upload restrictions for a model.

    Combines provider metadata (when returned by /models) with known model-family
    capabilities and documented provider API caps (image count and payload size).
    """
    pid = str(provider_id or "").strip().lower()
    mid = str(model_id or "").strip().lower()
    # Strip vendor prefix (e.g. "google/gemini-2.5-pro" -> "gemini-2.5-pro") for family matching.
    bare = mid.split("/", 1)[-1] if "/" in mid else mid

    no_media = {
        "supports_image": False,
        "supports_video": False,
        "max_images": 0,
        "max_videos": 0,
        "max_image_mb": 0.0,
        "max_video_mb": 0.0,
        "image_limit_note": "",
        "video_limit_note": "",
    }

    if not mid or pid in _TEXT_ONLY_PROVIDERS or not provider_supports_vision:
        return dict(no_media)

    supports_image = False
    supports_video = False

    # 1. Inspect explicit metadata from provider /models responses when available.
    if isinstance(metadata, dict):
        arch = metadata.get("architecture")
        if isinstance(arch, dict):
            in_mods = arch.get("input_modalities")
            if isinstance(in_mods, list):
                lower_mods = {str(m).strip().lower() for m in in_mods}
                if "image" in lower_mods:
                    supports_image = True
                if "video" in lower_mods:
                    supports_video = True
            modality = str(arch.get("modality", "")).lower()
            if "->" in modality:
                lhs = modality.split("->", 1)[0]
                if "image" in lhs:
                    supports_image = True
                if "video" in lhs:
                    supports_video = True
        caps_list = metadata.get("capabilities")
        if isinstance(caps_list, list):
            lower_caps = {str(c).strip().lower() for c in caps_list}
            if "vision" in lower_caps or "image" in lower_caps:
                supports_image = True
            if "video" in lower_caps:
                supports_video = True

    # 2. Match known multimodal model families.
    # Google Gemini 1.5+, 2.0+, 2.5+, 3.x support both image and video analysis.
    if bare.startswith("gemini-") and not bare.startswith("gemini-1.0"):
        supports_image = True
        if "pro-vision" not in bare:
            supports_video = True
    elif bare.startswith(("claude-3", "claude-4", "claude-sonnet-4", "claude-opus-4", "claude-haiku-4")):
        supports_image = True
    elif any(bare.startswith(p) for p in _OPENAI_VISION_PREFIXES) and not any(
        t in bare for t in _OPENAI_TEXT_ONLY_PATTERNS
    ):
        supports_image = True
    elif bare.startswith(("grok-2-vision", "grok-3", "grok-4", "grok-vision")):
        supports_image = True
    elif any(pat in bare for pat in _VISION_MODEL_PATTERNS):
        supports_image = True
        if any(vpat in bare for vpat in ("qwen2.5-vl", "qwen3-vl", "qwen-vl-max", "qwen-omni", "qwen2.5-omni")):
            supports_video = True

    # Only adapters that implement video transport can accept video uploads.
    if pid not in ("google_gemini", "openrouter", "qwen_dashscope", "openai_compatible"):
        supports_video = False

    if not supports_image and not supports_video:
        return dict(no_media)

    # 3. Assign provider/API-specific count and payload size caps.
    max_images = 10
    max_image_mb = 10.0
    image_note = "Up to 10 images (<=10 MB each)"

    if pid == "google_gemini":
        max_images = 10
        max_image_mb = 10.0
        image_note = "Up to 10 images (<=10 MB each; Gemini 20 MB total inline request cap)"
    elif pid == "anthropic":
        max_images = 20
        max_image_mb = 5.0
        image_note = "Up to 20 images (<=5 MB each; Anthropic Messages API limit)"
    elif pid in ("openai", "azure_openai", "github_models"):
        max_images = 10
        max_image_mb = 20.0
        image_note = "Up to 10 images (<=20 MB each; OpenAI Vision API limit)"
    elif pid == "xai":
        max_images = 10
        max_image_mb = 10.0
        image_note = "Up to 10 images (<=10 MB each; xAI Vision API limit)"
    elif pid == "mistral":
        max_images = 8
        max_image_mb = 10.0
        image_note = "Up to 8 images (<=10 MB each; Mistral Vision API limit)"
    elif pid == "groq":
        max_images = 5
        max_image_mb = 4.0
        image_note = "Up to 5 images (<=4 MB each; Groq API limit)"
    elif pid == "qwen_dashscope":
        max_images = 10
        max_image_mb = 10.0
        image_note = "Up to 10 images (<=10 MB each; Qwen VL API limit)"
    elif pid == "openrouter":
        max_images = 10
        max_image_mb = 10.0
        image_note = "Up to 10 images (<=10 MB each; subject to upstream model API limits)"
    elif pid in ("ollama_native", "openai_compatible", "together", "fireworks"):
        max_images = 5
        max_image_mb = 10.0
        image_note = "Up to 5 images (<=10 MB each; local/serverless memory cap)"

    max_videos = 0
    max_video_mb = 0.0
    video_note = ""
    if supports_video:
        max_videos = 1
        max_video_mb = 15.0
        if pid == "google_gemini":
            video_note = "Up to 1 short video (<=15 MB inline; Gemini 20 MB total request cap — high token usage)"
        else:
            video_note = "Up to 1 short video (<=15 MB inline — high token usage)"

    return {
        "supports_image": supports_image,
        "supports_video": supports_video,
        "max_images": max_images if supports_image else 0,
        "max_videos": max_videos,
        "max_image_mb": max_image_mb if supports_image else 0.0,
        "max_video_mb": max_video_mb,
        "image_limit_note": image_note if supports_image else "",
        "video_limit_note": video_note,
    }


def format_model_capability_flags(caps: Dict[str, Any]) -> str:
    """Return a concise capability tag string such as '[Image, Video]' or '[Image]'."""
    tags: List[str] = []
    if caps.get("supports_image"):
        tags.append("Image")
    if caps.get("supports_video"):
        tags.append("Video")
    return f"[{', '.join(tags)}]" if tags else ""


def normalise_attachments(
    attachments: Optional[List[Dict[str, Any]]] = None,
    image_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Normalise optional viewport screenshot + user-uploaded reference images/videos."""
    normalised: List[Dict[str, Any]] = []

    encoded_shot = encode_image_base64(image_path)
    if encoded_shot:
        normalised.append(
            {
                "kind": "image",
                "filename": "fusion_viewport.png",
                "mime_type": "image/png",
                "data_base64": encoded_shot,
                "context": "Autodesk Fusion active viewport screenshot",
                "is_viewport_screenshot": True,
            }
        )

    for idx, raw in enumerate(attachments or [], start=1):
        if not isinstance(raw, dict):
            continue
        kind = str(raw.get("kind") or "image").strip().lower()
        if kind not in ("image", "video"):
            continue
        data_b64 = str(raw.get("data_base64") or "").strip()
        if not data_b64:
            continue
        # Strip optional data URI prefix if sent from FileReader.readAsDataURL().
        if "," in data_b64 and data_b64.lower().startswith("data:"):
            data_b64 = data_b64.split(",", 1)[1].strip()
        mime_default = "image/png" if kind == "image" else "video/mp4"
        mime_type = str(raw.get("mime_type") or mime_default).strip().lower()
        filename = str(raw.get("filename") or f"reference_{kind}_{idx}").strip()
        context_note = str(raw.get("context") or "").strip()
        normalised.append(
            {
                "kind": kind,
                "filename": filename,
                "mime_type": mime_type,
                "data_base64": data_b64,
                "context": context_note,
                "is_viewport_screenshot": False,
            }
        )

    return normalised


def format_attachment_context_label(attachment: Dict[str, Any], index: int) -> str:
    """Format a clear text label pairing an attached image/video with the user's context note."""
    kind_title = "Video" if attachment.get("kind") == "video" else "Image"
    filename = str(attachment.get("filename") or f"{kind_title.lower()}_{index}").strip()
    context_note = str(attachment.get("context") or "").strip()
    if context_note:
        return f"[Reference {kind_title} {index}: {filename}] User context: {context_note}"
    return f"[Reference {kind_title} {index}: {filename}]"


def filter_cad_models(
    raw_models: List[Dict[str, Any]],
    preferred_default: str = "",
    provider_id: str = "",
    provider_supports_vision: bool = True,
) -> Dict[str, Any]:
    """Filter raw provider model records down to CAD-suitable chat/code LLMs and flag vision/video."""
    total_fetched = len(raw_models)
    suitable: List[Dict[str, Any]] = []
    seen = set()
    image_capable_count = 0
    video_capable_count = 0

    for entry in raw_models:
        if not isinstance(entry, dict):
            continue
        mid = str(entry.get("id", "")).strip()
        if not mid or mid in seen:
            continue
        meta = entry.get("metadata")
        if not is_cad_suitable_model(mid, meta):
            continue
        seen.add(mid)
        base_label = str(entry.get("label") or mid).strip()
        caps = detect_model_capabilities(
            mid,
            provider_id=provider_id,
            metadata=meta if isinstance(meta, dict) else None,
            provider_supports_vision=provider_supports_vision,
        )
        if caps["supports_image"]:
            image_capable_count += 1
        if caps["supports_video"]:
            video_capable_count += 1
        flag_str = format_model_capability_flags(caps)
        display_label = f"{base_label} {flag_str}".strip() if flag_str else base_label
        suitable.append(
            {
                "id": mid,
                "label": display_label,
                "raw_label": base_label,
                "supports_image": caps["supports_image"],
                "supports_video": caps["supports_video"],
                "max_images": caps["max_images"],
                "max_videos": caps["max_videos"],
                "max_image_mb": caps["max_image_mb"],
                "max_video_mb": caps["max_video_mb"],
                "image_limit_note": caps["image_limit_note"],
                "video_limit_note": caps["video_limit_note"],
            }
        )

    # Keep the preferred default model at index 0 if present, then sort alphabetically.
    suitable.sort(key=lambda m: (0 if preferred_default and m["id"] == preferred_default else 1, m["id"].lower()))
    filtered_out = max(0, total_fetched - len(suitable))

    cap_parts: List[str] = []
    if image_capable_count:
        cap_parts.append(f"{image_capable_count} image-capable")
    if video_capable_count:
        cap_parts.append(f"{video_capable_count} video-capable")
    cap_summary = f" ({', '.join(cap_parts)})" if cap_parts else ""

    return {
        "ok": True,
        "models": suitable,
        "total_fetched": total_fetched,
        "filtered_out": filtered_out,
        "image_capable_count": image_capable_count,
        "video_capable_count": video_capable_count,
        "message": (
            f"Loaded {len(suitable)} CAD-suitable model(s){cap_summary} "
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
        attachments: Optional[List[Dict[str, Any]]] = None,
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

    def default_model_name(self) -> str:
        """Return the default model or deployment ID declared by this provider."""
        direct = str(getattr(self, "default_model", "") or "").strip()
        if direct:
            return direct
        for field in self.config_schema or []:
            if field.get("key") in ("model", "deployment"):
                return str(field.get("default") or "").strip()
        return ""

    def get_model_capabilities(
        self,
        model_id: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Return image/video analysis capabilities and limits for a specific model ID."""
        resolved_model = str(model_id or "").strip() or self.default_model_name()
        return detect_model_capabilities(
            model_id=resolved_model,
            provider_id=self.id,
            metadata=metadata,
            provider_supports_vision=bool(self.supports_vision),
        )

    def describe(self) -> Dict[str, Any]:
        """Return safe metadata for populating the palette UI provider dropdown."""
        default_model = self.default_model_name()
        return {
            "id": self.id,
            "name": self.name,
            "supports_vision": bool(self.supports_vision),
            "default_model": default_model,
            "default_capabilities": self.get_model_capabilities(default_model),
            "config_schema": list(self.config_schema),
        }


def _extract_provider_classes(module: Any) -> List[type]:
    """Find all concrete BaseProvider subclasses defined in a loaded module."""
    found: List[type] = []
    for _, obj in inspect.getmembers(module, inspect.isclass):
        if issubclass(obj, BaseProvider) and obj is not BaseProvider and not inspect.isabstract(obj):
            if getattr(obj, "id", "") and getattr(obj, "id", "") != "template_example":
                found.append(obj)
    return found


def _load_module_from_path(py_path: Path, module_name: str) -> Any:
    """Dynamically import a standalone Python file using importlib."""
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

    # 1. Load built-in providers shipped inside PARMA/providers/.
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

    # 2. Load user-defined providers from ~/.parma/providers/ (isolated from errors).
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
