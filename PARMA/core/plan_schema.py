"""Strict JSON plan validator, action allowlist, and safe expression checks.

PARMA never calls exec() or eval() on AI output. Every AI proposal must conform
to this structured plan schema and only reference allowlisted CAD actions.
"""

from __future__ import annotations

import json
import keyword
import math
import re
from typing import Any, Dict, List, Optional, Tuple

# Actions that modify the active Fusion design (blocked when Review Only mode is enabled).
MUTATING_ACTIONS = frozenset(
    {
        "upsert_parameter",
        "create_component",
        "create_offset_plane",
        "create_plane_at_angle",
        "create_tangent_plane",
        "create_midplane",
        "create_plane_through_two_edges",
        "create_plane_through_three_points",
        "create_tangent_plane_at_point",
        "create_plane_along_path",
        "create_sketch",
        "sketch_rectangle_centred",
        "sketch_circle",
        "sketch_line_loop",
        "sketch_spline",
        "sketch_point",
        "sketch_slot",
        "sketch_polygon",
        "sketch_arc",
        "sketch_text",
        "project_geometry",
        "include_3d_geometry",
        "add_distance_dimension",
        "extrude_profile",
        "revolve_profile",
        "shell_body",
        "loft_profiles",
        "sweep_profile",
        "create_hole",
        "mirror_features",
        "pattern_circular",
        "pattern_rectangular",
        "split_body",
        "fillet_edges",
        "chamfer_edges",
    }
)

# Read-only inspection and export actions permitted even in Review Only mode.
NON_MUTATING_ACTIONS = frozenset(
    {
        "export_stl",
        "export_step",
        "export_sketch_dxf",
        "read_model_summary",
        "check_interference",
        "get_physical_properties",
        "analyze_mesh_file",
    }
)

# Complete allowlist of actions accepted by ParametricBuilder.
ALLOWED_ACTIONS = MUTATING_ACTIONS | NON_MUTATING_ACTIONS

# Valid Autodesk Fusion Loft start/end continuity conditions.
ALLOWED_LOFT_END_CONDITIONS = frozenset(
    {
        "free",
        "direction",
        "tangent",
        "curvature",
        "smooth",
        "sharp",
        "point_tangent",
    }
)

# Human-readable Autodesk Fusion toolbar paths for Guided "Build It Yourself" Mode.
FUSION_MENU_HINTS: Dict[str, str] = {
    "upsert_parameter": "Modify → Change Parameters (fx)",
    "create_component": "Assemble → New Component",
    "create_offset_plane": "Construct → Offset Plane",
    "create_plane_at_angle": "Construct → Plane at Angle",
    "create_tangent_plane": "Construct → Tangent Plane",
    "create_midplane": "Construct → Midplane",
    "create_plane_through_two_edges": "Construct → Plane Through Two Edges",
    "create_plane_through_three_points": "Construct → Plane Through Three Points",
    "create_tangent_plane_at_point": "Construct → Tangent Plane at Point",
    "create_plane_along_path": "Construct → Plane Along Path",
    "create_sketch": "Create → Create Sketch",
    "sketch_rectangle_centred": "Sketch → Create → Rectangle → Center Rectangle",
    "sketch_circle": "Sketch → Create → Circle → Center Diameter Circle (C)",
    "sketch_line_loop": "Sketch → Create → Line (L)",
    "sketch_spline": "Sketch → Create → Spline → Fit Point Spline",
    "sketch_point": "Sketch → Create → Point",
    "sketch_slot": "Sketch → Create → Slot → Center to Center Slot",
    "sketch_polygon": "Sketch → Create → Polygon → Circumscribed Polygon",
    "sketch_arc": "Sketch → Create → Arc → Center Point Arc",
    "sketch_text": "Sketch → Create → Text",
    "project_geometry": "Sketch → Create → Project / Include → Project (P)",
    "include_3d_geometry": "Sketch → Create → Project / Include → Include 3D Geometry",
    "add_distance_dimension": "Sketch → Create → Sketch Dimension (D)",
    "extrude_profile": "Solid → Create → Extrude (E)",
    "revolve_profile": "Solid → Create → Revolve",
    "shell_body": "Solid → Modify → Shell",
    "loft_profiles": "Solid → Create → Loft",
    "sweep_profile": "Solid → Create → Sweep",
    "create_hole": "Solid → Create → Hole (H)",
    "mirror_features": "Solid → Create → Mirror",
    "pattern_circular": "Solid → Create → Pattern → Circular Pattern",
    "pattern_rectangular": "Solid → Create → Pattern → Rectangular Pattern",
    "split_body": "Solid → Modify → Split Body",
    "fillet_edges": "Solid → Modify → Fillet (F)",
    "chamfer_edges": "Solid → Modify → Chamfer",
    "export_stl": "File → Export → STL / Save As Mesh",
    "export_step": "File → Export → STEP",
    "export_sketch_dxf": "Browser → Right-click Sketch → Save As DXF",
    "read_model_summary": "Inspect → Browser & Timeline",
    "check_interference": "Inspect → Interference",
    "get_physical_properties": "Browser → Right-click Body → Properties",
    "analyze_mesh_file": "Mesh → Insert Mesh / Inspect",
}

# Fusion parameter units permitted in validated plans (empty string = unitless/default).
ALLOWED_UNITS = frozenset(
    {"", "mm", "cm", "m", "deg", "rad", "kg", "g", "kW", "W", "in", "ul"}
)

# Valid Fusion parameter / feature identifier: letter or underscore followed by up to 63 alnum/_.
VALID_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")

# Safe Fusion parameter expression characters: numbers, identifiers, spaces,
# arithmetic operators, parentheses, decimal points, and commas for min/max.
SAFE_EXPRESSION_CHARS_RE = re.compile(r"^[A-Za-z0-9_+\-*/^().,\s]+$")

# Substrings that should never appear inside a CAD dimension expression.
FORBIDDEN_EXPRESSION_TOKENS = (
    "__",
    "import",
    "exec",
    "eval",
    "lambda",
    "open",
    "compile",
    "globals",
    "locals",
    "getattr",
    "setattr",
    "delattr",
    "os.",
    "sys.",
)

# Required keys inside each step's "params" object, keyed by action name.
REQUIRED_STEP_PARAMS: Dict[str, Tuple[str, ...]] = {
    "upsert_parameter": ("name", "expression", "comment"),
    "create_component": ("name",),
    "create_offset_plane": ("name", "plane", "offset"),
    "create_plane_at_angle": ("name", "linear_entity", "angle"),
    "create_tangent_plane": ("name", "tangent_face", "angle", "reference_plane"),
    "create_midplane": ("name", "plane_one", "plane_two"),
    "create_plane_through_two_edges": ("name", "edge_one", "edge_two"),
    "create_plane_through_three_points": ("name", "point_one", "point_two", "point_three"),
    "create_tangent_plane_at_point": ("name", "tangent_face", "point"),
    "create_plane_along_path": ("name", "path", "distance"),
    "create_sketch": ("name", "plane"),
    "sketch_rectangle_centred": ("sketch", "width", "height"),
    "sketch_circle": ("sketch", "diameter"),
    "sketch_line_loop": ("sketch", "points"),
    "sketch_spline": ("sketch", "points"),
    "sketch_point": ("sketch", "x_mm", "y_mm"),
    "sketch_slot": ("sketch", "length", "width"),
    "sketch_polygon": ("sketch", "sides", "diameter"),
    "sketch_arc": ("sketch", "start_x_mm", "start_y_mm", "sweep_angle"),
    "sketch_text": ("sketch", "text"),
    "project_geometry": ("sketch", "entity_tokens"),
    "include_3d_geometry": ("sketch", "entity_tokens"),
    "add_distance_dimension": ("sketch", "expression"),
    "extrude_profile": ("sketch", "distance"),
    "revolve_profile": ("sketch", "axis"),
    "shell_body": ("thickness",),
    "loft_profiles": ("sketches",),
    "sweep_profile": ("profile_sketch", "path_sketch"),
    "create_hole": ("diameter", "depth"),
    "mirror_features": ("mirror_plane",),
    "pattern_circular": ("axis", "quantity"),
    "pattern_rectangular": ("direction_one", "quantity_one", "distance_one"),
    "split_body": ("splitting_plane",),
    "fillet_edges": ("radius",),
    "chamfer_edges": ("distance",),
    "export_stl": ("output_path",),
    "export_step": ("output_path",),
    "export_sketch_dxf": ("sketch", "output_path"),
    "read_model_summary": (),
    "check_interference": (),
    "get_physical_properties": (),
    "analyze_mesh_file": ("file_path",),
}


class PlanValidationError(ValueError):
    """Raised when an AI-generated plan fails schema or safety validation."""

    def __init__(self, errors: List[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors))


def is_safe_identifier(name: str) -> bool:
    """Return True if name is a safe Fusion parameter or feature identifier."""
    if not isinstance(name, str) or not name:
        return False
    if not VALID_NAME_RE.match(name):
        return False
    # Reject Python keywords and dunder names to keep standalone exported scripts clean.
    if keyword.iskeyword(name) or name.startswith("__"):
        return False
    return True


def is_safe_expression(expression: Any) -> bool:
    """Validate that a Fusion parameter expression contains no code injection."""
    # Reject booleans explicitly because bool is a subclass of int in Python.
    if isinstance(expression, bool):
        return False
    if isinstance(expression, (int, float)):
        return math.isfinite(expression)
    if not isinstance(expression, str):
        return False

    cleaned = expression.strip()
    if not cleaned or len(cleaned) > 160:
        return False
    if not SAFE_EXPRESSION_CHARS_RE.match(cleaned):
        return False

    lowered = cleaned.lower()
    for token in FORBIDDEN_EXPRESSION_TOKENS:
        if token in lowered:
            return False

    # Verify balanced parentheses so malformed formulas fail before hitting Fusion.
    depth = 0
    for ch in cleaned:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _is_finite_number(value: Any) -> bool:
    """Return True for finite int/float values (excluding bool)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_parameter(param: Any, index: int) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """Validate a single User Parameter definition."""
    errors: List[str] = []
    if not isinstance(param, dict):
        return None, [f"Parameter #{index + 1} must be a JSON object."]

    name = str(param.get("name", "")).strip()
    raw_expression = param.get("expression", "")
    # Preserve non-string types (e.g. bool) so is_safe_expression can reject them properly.
    expression_for_check = raw_expression if isinstance(raw_expression, (bool, int, float)) else str(raw_expression).strip()
    expression = str(raw_expression).strip() if not isinstance(raw_expression, bool) else ""
    unit = str(param.get("unit", "mm")).strip()
    comment = str(param.get("comment", "")).strip()

    if not is_safe_identifier(name):
        errors.append(f"Parameter #{index + 1} has an invalid name: '{name}'.")
    if not is_safe_expression(expression_for_check):
        errors.append(f"Parameter '{name or index + 1}' has an unsafe or empty expression: '{raw_expression}'.")
    if unit not in ALLOWED_UNITS:
        errors.append(f"Parameter '{name or index + 1}' has an unsupported unit: '{unit}'.")
    if not comment:
        errors.append(f"Parameter '{name or index + 1}' must include a plain-English comment.")

    if errors:
        return None, errors

    return {
        "name": name,
        "expression": expression,
        "unit": unit,
        "comment": comment,
    }, []


def validate_step(step: Any, index: int, review_only: bool = False) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """Validate a single ordered CAD step."""
    errors: List[str] = []
    if not isinstance(step, dict):
        return None, [f"Step #{index + 1} must be a JSON object."]

    action = str(step.get("action", "")).strip()
    if action not in ALLOWED_ACTIONS:
        errors.append(f"Step #{index + 1} uses disallowed action '{action}'.")
        return None, errors

    if review_only and action in MUTATING_ACTIONS:
        errors.append(
            f"Step #{index + 1} ('{action}') is blocked because Review Only mode is enabled."
        )
        return None, errors

    step_id = str(step.get("id", f"step_{index + 1}")).strip() or f"step_{index + 1}"
    label = str(step.get("label", action.replace("_", " ").title())).strip()
    # Optional plain-English teaching note explaining why this step is performed in Fusion.
    explanation = str(step.get("explanation", "")).strip()
    params = step.get("params", {})
    if not isinstance(params, dict):
        errors.append(f"Step #{index + 1} ('{action}') params must be a JSON object.")
        return None, errors

    # Verify all required step parameters are present and non-empty (including whitespace-only strings).
    for req_key in REQUIRED_STEP_PARAMS.get(action, ()):
        val = params.get(req_key)
        is_blank_str = isinstance(val, str) and not val.strip()
        if req_key not in params or val is None or is_blank_str:
            errors.append(f"Step #{index + 1} ('{action}') is missing required field '{req_key}'.")

    # Validate expression fields inside step params so every dimension, offset, angle, or count is safe.
    expr_fields = (
        "expression",
        "width",
        "height",
        "length",
        "diameter",
        "distance",
        "distance_one",
        "distance_two",
        "radius",
        "thickness",
        "depth",
        "taper_angle",
        "offset",
        "angle",
        "total_angle",
        "sweep_angle",
        "quantity",
        "quantity_one",
        "quantity_two",
        "counterbore_diameter",
        "counterbore_depth",
        "countersink_diameter",
        "countersink_angle",
        "text_height",
        "start_angle",
        "end_angle",
        "start_weight",
        "end_weight",
    )
    for field in expr_fields:
        if field in params and params[field] not in (None, ""):
            if not is_safe_expression(params[field]):
                errors.append(
                    f"Step #{index + 1} ('{action}') has unsafe expression in '{field}': '{params[field]}'."
                )

    if action == "upsert_parameter":
        _, p_errors = validate_parameter(params, index)
        errors.extend(p_errors)

    if action in ("sketch_line_loop", "sketch_spline"):
        points = params.get("points")
        default_closed = action == "sketch_line_loop"
        closed = bool(params.get("closed", default_closed))
        min_pts = 3 if closed else 2
        if not isinstance(points, list) or len(points) < min_pts:
            errors.append(
                f"Step #{index + 1} ('{action}') requires at least {min_pts} [x, y] or [x, y, z] points."
            )
        else:
            for pt_idx, pt in enumerate(points):
                if (
                    not isinstance(pt, (list, tuple))
                    or len(pt) not in (2, 3)
                    or not all(_is_finite_number(c) for c in pt)
                ):
                    errors.append(
                        f"Step #{index + 1} point #{pt_idx + 1} must be a 2- or 3-element numeric [x, y] or [x, y, z] coordinate."
                    )

    if action == "sketch_point":
        for coord_key in ("x_mm", "y_mm"):
            if coord_key in params and not _is_finite_number(params[coord_key]):
                errors.append(
                    f"Step #{index + 1} ('sketch_point') field '{coord_key}' must be a finite number."
                )
        if "z_mm" in params and params["z_mm"] is not None and not _is_finite_number(params["z_mm"]):
            errors.append(
                f"Step #{index + 1} ('sketch_point') field 'z_mm' must be a finite number."
            )

    if action == "loft_profiles":
        sketches = params.get("sketches")
        if not isinstance(sketches, list) or len(sketches) < 2:
            errors.append(f"Step #{index + 1} ('loft_profiles') requires at least 2 sketch profiles or sections.")
        else:
            for sec_idx, sec in enumerate(sketches):
                if isinstance(sec, str):
                    if not sec.strip():
                        errors.append(
                            f"Step #{index + 1} ('loft_profiles') section #{sec_idx + 1} name cannot be empty."
                        )
                elif isinstance(sec, dict):
                    has_ref = bool(
                        str(sec.get("sketch", "")).strip()
                        or str(sec.get("entity_token", "")).strip()
                    )
                    if not has_ref:
                        errors.append(
                            f"Step #{index + 1} ('loft_profiles') section #{sec_idx + 1} must specify 'sketch' or 'entity_token'."
                        )
                    sec_cond = sec.get("end_condition")
                    if sec_cond not in (None, "") and str(sec_cond).strip().lower() not in ALLOWED_LOFT_END_CONDITIONS:
                        errors.append(
                            f"Step #{index + 1} ('loft_profiles') section #{sec_idx + 1} has unsupported end_condition '{sec_cond}'."
                        )
                    for sec_expr_key in ("weight", "angle"):
                        if sec_expr_key in sec and sec[sec_expr_key] not in (None, ""):
                            if not is_safe_expression(sec[sec_expr_key]):
                                errors.append(
                                    f"Step #{index + 1} ('loft_profiles') section #{sec_idx + 1} has unsafe expression in '{sec_expr_key}'."
                                )
                else:
                    errors.append(
                        f"Step #{index + 1} ('loft_profiles') section #{sec_idx + 1} must be a sketch name or section object."
                    )

        for cond_key in ("start_condition", "end_condition"):
            cond_val = params.get(cond_key)
            if cond_val not in (None, "") and str(cond_val).strip().lower() not in ALLOWED_LOFT_END_CONDITIONS:
                errors.append(
                    f"Step #{index + 1} ('loft_profiles') has unsupported {cond_key} '{cond_val}'."
                )

        guide_rails = params.get("guide_rails")
        centreline = params.get("centreline") or params.get("centerline")
        if guide_rails is not None:
            if not isinstance(guide_rails, list):
                errors.append(f"Step #{index + 1} ('loft_profiles') 'guide_rails' must be a list.")
            else:
                for rail_idx, rail in enumerate(guide_rails):
                    if isinstance(rail, str):
                        if not rail.strip():
                            errors.append(
                                f"Step #{index + 1} ('loft_profiles') guide rail #{rail_idx + 1} cannot be empty."
                            )
                    elif isinstance(rail, dict):
                        if not (str(rail.get("sketch", "")).strip() or str(rail.get("entity_token", "")).strip()):
                            errors.append(
                                f"Step #{index + 1} ('loft_profiles') guide rail #{rail_idx + 1} must specify 'sketch' or 'entity_token'."
                            )
                    else:
                        errors.append(
                            f"Step #{index + 1} ('loft_profiles') guide rail #{rail_idx + 1} must be a sketch name or object."
                        )

        if guide_rails and centreline:
            errors.append(
                f"Step #{index + 1} ('loft_profiles') cannot combine 'guide_rails' and 'centreline'/'centerline' in the same loft."
            )

    if errors:
        return None, errors

    return {
        "id": step_id,
        "action": action,
        "label": label,
        "explanation": explanation,
        "fusion_menu": FUSION_MENU_HINTS.get(action, ""),
        "params": params,
    }, []


def validate_plan(plan: Any, review_only: bool = False) -> Dict[str, Any]:
    """Validate and normalise a complete PARMA JSON plan.

    Raises PlanValidationError if any rule fails.
    """
    if not isinstance(plan, dict):
        raise PlanValidationError(["Plan must be a JSON object."])

    errors: List[str] = []
    title = str(plan.get("title", "PARMA Plan")).strip() or "PARMA Plan"
    summary = str(plan.get("summary", "")).strip()

    raw_parameters = plan.get("parameters", [])
    if not isinstance(raw_parameters, list):
        errors.append("'parameters' must be a JSON array.")
        raw_parameters = []

    if review_only and len(raw_parameters) > 0:
        errors.append("Parameter edits are blocked because Review Only mode is enabled.")

    normalised_parameters: List[Dict[str, Any]] = []
    seen_param_names = set()
    for idx, raw_param in enumerate(raw_parameters):
        clean_param, p_errors = validate_parameter(raw_param, idx)
        if p_errors:
            errors.extend(p_errors)
        elif clean_param is not None:
            if clean_param["name"] in seen_param_names:
                errors.append(f"Duplicate parameter name '{clean_param['name']}'.")
            else:
                seen_param_names.add(clean_param["name"])
                normalised_parameters.append(clean_param)

    raw_steps = plan.get("steps", [])
    if not isinstance(raw_steps, list):
        errors.append("'steps' must be a JSON array.")
        raw_steps = []

    normalised_steps: List[Dict[str, Any]] = []
    for idx, raw_step in enumerate(raw_steps):
        clean_step, s_errors = validate_step(raw_step, idx, review_only=review_only)
        if s_errors:
            errors.extend(s_errors)
        elif clean_step is not None:
            normalised_steps.append(clean_step)

    if errors:
        raise PlanValidationError(errors)

    return {
        "title": title,
        "summary": summary,
        "parameters": normalised_parameters,
        "steps": normalised_steps,
    }


def plan_has_mutations(plan: Optional[Dict[str, Any]]) -> bool:
    """Return True if the plan defines parameters or any mutating CAD step."""
    if not isinstance(plan, dict):
        return False
    if plan.get("parameters"):
        return True
    for step in plan.get("steps", []):
        if isinstance(step, dict) and step.get("action") in MUTATING_ACTIONS:
            return True
    return False


def extract_plan_from_response(raw_text: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Extract a plain-English reply and optional JSON plan from an AI response.

    Supports either a top-level JSON object with {'reply': ..., 'plan': ...}
    or prose followed by a fenced ```json ... ``` block.
    """
    text = (raw_text or "").strip()
    if not text:
        return "", None

    # Case 1: entire response is a JSON object.
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            if "reply" in parsed or "plan" in parsed:
                reply = str(parsed.get("reply", "")).strip()
                plan = parsed.get("plan")
                return reply, plan if isinstance(plan, dict) else None
            if "steps" in parsed or "parameters" in parsed:
                return str(parsed.get("summary", "Proposed parametric plan ready for review.")), parsed
    except json.JSONDecodeError:
        pass

    # Case 2: prose with a fenced ```json ... ``` block.
    fence_match = re.search(r"```json\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        json_str = fence_match.group(1)
        prose = (text[: fence_match.start()] + text[fence_match.end() :]).strip()
        try:
            parsed = json.loads(json_str)
            if isinstance(parsed, dict):
                if "plan" in parsed and isinstance(parsed["plan"], dict):
                    reply = str(parsed.get("reply", "")).strip() or prose
                    return reply, parsed["plan"]
                return prose or str(parsed.get("summary", "")), parsed
        except json.JSONDecodeError:
            pass

    return text, None
