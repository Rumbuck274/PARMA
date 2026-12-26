"""Read-only Fusion model context, selection capture, screenshots, and inspection.

Collects compact, metric-formatted design summaries, active selection entityTokens,
opt-in viewport screenshots, interference checks, and physical properties.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import adsk.core  # type: ignore
    import adsk.fusion  # type: ignore
except ImportError:  # pragma: no cover - unit tests run outside Fusion
    adsk = None


def estimate_context_size(payload: Any) -> Dict[str, int]:
    """Return approximate character count and rough token estimate (~4 chars/token)."""
    if isinstance(payload, str):
        text = payload
    else:
        text = json.dumps(payload, ensure_ascii=False)
    chars = len(text)
    tokens = max(1, (chars + 3) // 4) if chars > 0 else 0
    return {"chars": chars, "approx_tokens": tokens}


def _health_state_label(state: Any) -> str:
    """Convert a Fusion FeatureHealthStates enum (or mock integer) to a lowercase label."""
    if adsk is not None and hasattr(adsk, "fusion") and hasattr(adsk.fusion, "FeatureHealthStates"):
        states = adsk.fusion.FeatureHealthStates
        if state == states.HealthyFeatureHealthState:
            return "healthy"
        if state == states.WarningFeatureHealthState:
            return "warning"
        if state == states.ErrorFeatureHealthState:
            return "error"
    if isinstance(state, str):
        return state.lower()
    if state == 0:
        return "healthy"
    if state == 1:
        return "warning"
    if state == 2:
        return "error"
    return "unknown"


def _find_entity_safely(design: Any, token: str) -> Optional[Any]:
    """Resolve a Fusion entityToken without crashing if the token is stale or deleted."""
    if not token or not hasattr(design, "findEntityByToken"):
        return None
    try:
        found = design.findEntityByToken(str(token))
        if found:
            return found[0]
    except Exception:
        return None
    return None


def read_model_summary(design: Any, max_timeline_items: int = 80) -> Dict[str, Any]:
    """Build a compact summary of the active Fusion design in metric units."""
    if design is None:
        return {"error": "No active Fusion design found."}

    units_mgr = getattr(design, "unitsManager", None)
    default_units = getattr(units_mgr, "defaultLengthUnits", "mm") if units_mgr else "mm"

    # Determine whether Capture Design History (Parametric mode) is enabled.
    if adsk is not None and hasattr(adsk, "fusion") and hasattr(adsk.fusion, "DesignTypes"):
        is_parametric = getattr(design, "designType", None) == adsk.fusion.DesignTypes.ParametricDesignType
    else:
        is_parametric = getattr(design, "designType", 1) == 1

    # Collect named User Parameters so the AI can reference existing parameters by name.
    parameters: List[Dict[str, Any]] = []
    user_params = getattr(design, "userParameters", None)
    if user_params is not None:
        for idx in range(getattr(user_params, "count", 0)):
            param = user_params.item(idx)
            parameters.append(
                {
                    "name": getattr(param, "name", ""),
                    "expression": getattr(param, "expression", ""),
                    "unit": getattr(param, "unit", default_units),
                    "comment": getattr(param, "comment", ""),
                }
            )

    # Collect the most recent timeline items (bounded to keep LLM context compact).
    timeline_items: List[Dict[str, Any]] = []
    timeline = getattr(design, "timeline", None)
    if timeline is not None:
        total_items = getattr(timeline, "count", 0)
        start_idx = max(0, total_items - max(1, int(max_timeline_items)))
        for idx in range(start_idx, total_items):
            item = timeline.item(idx)
            timeline_items.append(
                {
                    "index": idx,
                    "name": getattr(item, "name", f"Item_{idx}"),
                    "is_group": bool(getattr(item, "isGroup", False)),
                    "is_suppressed": bool(getattr(item, "isSuppressed", False)),
                    "health": _health_state_label(getattr(item, "healthState", 0)),
                    "message": getattr(item, "errorOrWarningMessage", "") or "",
                }
            )

    # Collect root component sketches, construction planes, B-Rep bodies, and mesh bodies.
    root = getattr(design, "rootComponent", None)
    sketches: List[str] = []
    construction_planes: List[str] = []
    bodies: List[Dict[str, Any]] = []
    mesh_bodies: List[Dict[str, Any]] = []
    if root is not None:
        root_sketches = getattr(root, "sketches", None)
        if root_sketches is not None:
            for idx in range(getattr(root_sketches, "count", 0)):
                sketches.append(getattr(root_sketches.item(idx), "name", f"Sketch_{idx}"))

        root_planes = getattr(root, "constructionPlanes", None)
        if root_planes is not None:
            for idx in range(getattr(root_planes, "count", 0)):
                construction_planes.append(getattr(root_planes.item(idx), "name", f"Plane_{idx}"))

        root_bodies = getattr(root, "bRepBodies", None)
        if root_bodies is not None:
            for idx in range(getattr(root_bodies, "count", 0)):
                body = root_bodies.item(idx)
                bodies.append(
                    {
                        "name": getattr(body, "name", f"Body_{idx}"),
                        "is_solid": bool(getattr(body, "isSolid", True)),
                        "entity_token": getattr(body, "entityToken", ""),
                    }
                )

        root_meshes = getattr(root, "meshBodies", None)
        if root_meshes is not None:
            for idx in range(getattr(root_meshes, "count", 0)):
                mesh = root_meshes.item(idx)
                mesh_bodies.append(
                    {
                        "name": getattr(mesh, "name", f"MeshBody_{idx}"),
                        "entity_token": getattr(mesh, "entityToken", ""),
                    }
                )

    return {
        "design_name": getattr(getattr(design, "parentDocument", None), "name", "Untitled"),
        "parametric": is_parametric,
        "default_length_units": default_units,
        "parameter_count": len(parameters),
        "parameters": parameters,
        "timeline_count": getattr(timeline, "count", 0) if timeline is not None else 0,
        "timeline_marker": getattr(timeline, "markerPosition", 0) if timeline is not None else 0,
        "timeline": timeline_items,
        "sketches": sketches,
        "construction_planes": construction_planes,
        "bodies": bodies,
        "mesh_bodies": mesh_bodies,
    }


def read_active_selection(ui: Any) -> List[Dict[str, Any]]:
    """Capture active Fusion selections including names, types, and entityTokens."""
    if ui is None or not hasattr(ui, "activeSelections"):
        return []

    selections: List[Dict[str, Any]] = []
    active = ui.activeSelections
    count = getattr(active, "count", 0)
    for idx in range(count):
        sel = active.item(idx)
        entity = getattr(sel, "entity", None)
        if entity is None:
            continue
        selections.append(
            {
                "index": idx,
                "object_type": getattr(entity, "objectType", type(entity).__name__),
                "name": getattr(entity, "name", "") or f"Selection_{idx + 1}",
                "entity_token": getattr(entity, "entityToken", "") or "",
            }
        )
    return selections


def capture_viewport_screenshot(
    app: Any,
    temp_dir: Optional[Path] = None,
    width: int = 1024,
    height: int = 768,
) -> Dict[str, Any]:
    """Save the active Fusion viewport to a temporary PNG file for opt-in vision calls."""
    if app is None or not hasattr(app, "activeViewport") or app.activeViewport is None:
        return {"ok": False, "path": "", "message": "No active Fusion viewport available."}

    target_dir = Path(temp_dir) if temp_dir is not None else Path(tempfile.gettempdir()) / "parma_screenshots"
    target_dir.mkdir(parents=True, exist_ok=True)
    out_path = target_dir / "parma_viewport.png"

    success = app.activeViewport.saveAsImageFile(str(out_path), int(width), int(height))
    if not success:
        return {"ok": False, "path": "", "message": "Fusion failed to capture the viewport screenshot."}
    return {"ok": True, "path": str(out_path), "message": f"Captured viewport screenshot ({width}x{height})."}


def check_interference(design: Any, entity_tokens: Optional[List[str]] = None) -> Dict[str, Any]:
    """Run Fusion interference analysis across selected or all root solid bodies."""
    if design is None:
        return {"ok": False, "interferences": [], "message": "No active Fusion design."}

    entities = adsk.core.ObjectCollection.create() if adsk is not None else []

    def _add_entity(ent: Any) -> None:
        if hasattr(entities, "add"):
            entities.add(ent)
        else:
            entities.append(ent)

    if entity_tokens:
        for token in entity_tokens:
            ent = _find_entity_safely(design, token)
            if ent is not None:
                _add_entity(ent)
    else:
        root = getattr(design, "rootComponent", None)
        if root is not None and getattr(root, "bRepBodies", None) is not None:
            for idx in range(root.bRepBodies.count):
                _add_entity(root.bRepBodies.item(idx))

    count = entities.count if hasattr(entities, "count") else len(entities)
    if count < 2:
        return {
            "ok": True,
            "interferences": [],
            "message": "Need at least two bodies to run interference analysis.",
        }

    interference_input = design.createInterferenceInput(entities)
    results = design.analyzeInterference(interference_input)

    findings: List[Dict[str, Any]] = []
    if results is not None:
        for idx in range(getattr(results, "count", 0)):
            item = results.item(idx)
            body1 = getattr(item, "entityOne", None)
            body2 = getattr(item, "entityTwo", None)
            # Fusion reports internal volume in cubic centimetres (cm^3); 1 cm^3 = 1000 mm^3.
            vol_cm3 = float(getattr(item, "interferenceVolume", 0.0) or 0.0)
            findings.append(
                {
                    "entity_one": getattr(body1, "name", "Body 1"),
                    "entity_two": getattr(body2, "name", "Body 2"),
                    "volume_cm3": round(vol_cm3, 4),
                    "volume_mm3": round(vol_cm3 * 1000.0, 2),
                }
            )

    summary = (
        f"Found {len(findings)} interference(s)."
        if findings
        else "No interferences detected between checked bodies."
    )
    return {"ok": True, "interferences": findings, "message": summary}


def get_physical_properties(design: Any, entity_tokens: Optional[List[str]] = None) -> Dict[str, Any]:
    """Read metric mass, volume, surface area, and centre of mass for bodies/root."""
    if design is None:
        return {"ok": False, "items": [], "message": "No active Fusion design."}

    targets: List[Any] = []
    if entity_tokens:
        for token in entity_tokens:
            ent = _find_entity_safely(design, token)
            if ent is not None:
                targets.append(ent)
    else:
        root = getattr(design, "rootComponent", None)
        if root is not None:
            bodies = getattr(root, "bRepBodies", None)
            if bodies is not None and getattr(bodies, "count", 0) > 0:
                for idx in range(bodies.count):
                    targets.append(bodies.item(idx))
            else:
                targets.append(root)

    items: List[Dict[str, Any]] = []
    for target in targets:
        props = getattr(target, "physicalProperties", None)
        if props is None:
            continue
        # Fusion internal units: mass in kg, volume in cm^3, area in cm^2, coordinates in cm.
        mass_kg = float(getattr(props, "mass", 0.0) or 0.0)
        vol_cm3 = float(getattr(props, "volume", 0.0) or 0.0)
        area_cm2 = float(getattr(props, "area", 0.0) or 0.0)
        com = getattr(props, "centerOfMass", None)
        com_mm = None
        if com is not None:
            # Convert centre-of-mass coordinates from Fusion cm to mm (* 10).
            com_mm = {
                "x_mm": round(float(getattr(com, "x", 0.0)) * 10.0, 3),
                "y_mm": round(float(getattr(com, "y", 0.0)) * 10.0, 3),
                "z_mm": round(float(getattr(com, "z", 0.0)) * 10.0, 3),
            }
        items.append(
            {
                "name": getattr(target, "name", "Component"),
                "mass_kg": round(mass_kg, 4),
                "volume_cm3": round(vol_cm3, 4),
                "volume_mm3": round(vol_cm3 * 1000.0, 2),
                "area_cm2": round(area_cm2, 4),
                "area_mm2": round(area_cm2 * 100.0, 2),
                "centre_of_mass_mm": com_mm,
            }
        )

    return {
        "ok": True,
        "items": items,
        "message": f"Measured physical properties for {len(items)} item(s).",
    }
