"""Parametric CAD builder, health checker, timeline grouper, and undo/redo helpers.

Executes only validated, user-approved structured JSON plans through Autodesk
Fusion's native parametric API so full history is captured on the timeline,
dimensions remain linked to named User Parameters, and native Undo/Redo works.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

try:
    import adsk.core  # type: ignore
    import adsk.fusion  # type: ignore
except ImportError:  # pragma: no cover - unit tests run outside Fusion
    adsk = None

from .context_reader import check_interference, get_physical_properties, read_model_summary
from .exporter import export_sketch_dxf, export_step, export_stl
from .mesh_analyzer import analyze_mesh_file
from .plan_schema import plan_has_mutations, validate_plan


def _adsk_module(adsk_override: Any = None) -> Any:
    """Return the injected mock adsk module during tests, or the live Fusion module."""
    return adsk_override if adsk_override is not None else adsk


def _clean_label(raw: str, fallback: str = "Feature") -> str:
    """Sanitise a human-readable title into a concise Fusion feature/group name."""
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", (raw or "").strip()).strip("_")
    return cleaned[:48] if cleaned else fallback


def check_parametric_design(design: Any, adsk_mod: Any = None) -> Dict[str, Any]:
    """Verify Capture Design History is enabled without mutating designType."""
    mod = _adsk_module(adsk_mod)
    if design is None:
        return {"ok": False, "message": "No active Fusion design is open."}

    parametric_enum = (
        mod.fusion.DesignTypes.ParametricDesignType
        if mod is not None and hasattr(mod, "fusion")
        else 1
    )
    # Never flip design.designType programmatically because doing so can alter
    # or discard an existing Direct Modelling document unexpectedly.
    if getattr(design, "designType", None) != parametric_enum:
        return {
            "ok": False,
            "message": (
                "Capture Design History is currently turned off (Direct Modelling mode). "
                "Please right-click the top-level document component in the Browser and "
                "select 'Capture Design History' manually before applying parametric steps."
            ),
        }
    return {"ok": True, "message": "Parametric design history is active."}


def inspect_feature_health(feature: Any, adsk_mod: Any = None) -> Dict[str, Any]:
    """Inspect feature.healthState and errorOrWarningMessage after a step runs."""
    mod = _adsk_module(adsk_mod)
    state = getattr(feature, "healthState", None)
    message = str(getattr(feature, "errorOrWarningMessage", "") or "").strip()

    # Default numeric values match Fusion's FeatureHealthStates enum for unit-test mocks.
    healthy_val = 0
    warning_val = 1
    error_val = 2
    if mod is not None and hasattr(mod, "fusion") and hasattr(mod.fusion, "FeatureHealthStates"):
        states = mod.fusion.FeatureHealthStates
        healthy_val = states.HealthyFeatureHealthState
        warning_val = states.WarningFeatureHealthState
        error_val = states.ErrorFeatureHealthState

    if state == error_val:
        status = "error"
    elif state == warning_val:
        status = "warning"
    elif state == healthy_val or state is None:
        status = "healthy"
    else:
        status = "unknown"

    return {
        "status": status,
        "healthy": status == "healthy",
        "warning": status == "warning",
        "error": status == "error",
        "message": message,
        "feature_name": str(getattr(feature, "name", "")),
    }


def timeline_step_back(design: Any, steps: int = 1, prune: bool = False) -> Dict[str, Any]:
    """Roll the parametric timeline marker backwards; optionally prune only when requested."""
    if design is None or not hasattr(design, "timeline") or design.timeline is None:
        return {"ok": False, "message": "No parametric timeline is available."}

    timeline = design.timeline
    before = int(getattr(timeline, "markerPosition", 0))
    if before <= 0:
        return {
            "ok": True,
            "marker_before": before,
            "marker_after": before,
            "pruned": False,
            "message": "Timeline is already at the beginning.",
        }

    step_count = max(1, int(steps))
    target = max(0, before - step_count)
    if step_count == 1 and hasattr(timeline, "moveToPreviousStep"):
        timeline.moveToPreviousStep()
    else:
        timeline.markerPosition = target

    # Only delete features after the marker when the caller explicitly passes prune=True.
    pruned = False
    if prune and hasattr(timeline, "deleteAllAfterMarker"):
        timeline.deleteAllAfterMarker()
        pruned = True

    after = int(getattr(timeline, "markerPosition", target))
    return {
        "ok": True,
        "marker_before": before,
        "marker_after": after,
        "pruned": pruned,
        "message": (
            f"Rolled timeline back from {before} to {after} and pruned later steps."
            if pruned
            else f"Rolled timeline marker back from {before} to {after}."
        ),
    }


def timeline_step_forward(design: Any, steps: int = 1) -> Dict[str, Any]:
    """Advance the parametric timeline marker forward safely."""
    if design is None or not hasattr(design, "timeline") or design.timeline is None:
        return {"ok": False, "message": "No parametric timeline is available."}

    timeline = design.timeline
    before = int(getattr(timeline, "markerPosition", 0))
    total = int(getattr(timeline, "count", before))
    step_count = max(1, int(steps))
    target = min(total, before + step_count)
    if step_count == 1 and hasattr(timeline, "moveToNextStep"):
        timeline.moveToNextStep()
    else:
        timeline.markerPosition = target
    after = int(getattr(timeline, "markerPosition", target))
    return {
        "ok": True,
        "marker_before": before,
        "marker_after": after,
        "message": f"Advanced timeline marker from {before} to {after}.",
    }


def trigger_native_undo(ui: Any) -> Dict[str, Any]:
    """Trigger Fusion's native UndoCommand asynchronously.

    CommandDefinition.execute() runs after the current handler exits, so we
    honestly report status='issued' and verified=False.
    """
    if ui is None or not hasattr(ui, "commandDefinitions"):
        return {
            "status": "unavailable",
            "verified": False,
            "command": "UndoCommand",
            "message": "Fusion UI is unavailable.",
        }
    cmd = ui.commandDefinitions.itemById("UndoCommand")
    if cmd is None:
        return {
            "status": "unavailable",
            "verified": False,
            "command": "UndoCommand",
            "message": "UndoCommand was not found.",
        }
    cmd.execute()
    return {
        "status": "issued",
        "verified": False,
        "command": "UndoCommand",
        "message": "Issued native Fusion UndoCommand (executes asynchronously).",
    }


def trigger_native_redo(ui: Any) -> Dict[str, Any]:
    """Trigger Fusion's native RedoCommand asynchronously."""
    if ui is None or not hasattr(ui, "commandDefinitions"):
        return {
            "status": "unavailable",
            "verified": False,
            "command": "RedoCommand",
            "message": "Fusion UI is unavailable.",
        }
    cmd = ui.commandDefinitions.itemById("RedoCommand")
    if cmd is None:
        return {
            "status": "unavailable",
            "verified": False,
            "command": "RedoCommand",
            "message": "RedoCommand was not found.",
        }
    cmd.execute()
    return {
        "status": "issued",
        "verified": False,
        "command": "RedoCommand",
        "message": "Issued native Fusion RedoCommand (executes asynchronously).",
    }


class ParametricBuilder:
    """Executes validated PARMA plans step-by-step or in full with timeline grouping."""

    def __init__(self, adsk_override: Any = None) -> None:
        self._adsk = _adsk_module(adsk_override)
        self.turn_counter: int = 0
        self._active_plan: Optional[Dict[str, Any]] = None
        self._next_step_index: int = 0
        self._parameters_applied: bool = False
        self._turn_start_marker: Optional[int] = None
        self._turn_prefix: str = "PARMA_01"
        self._sketches: Dict[str, Any] = {}
        self._planes: Dict[str, Any] = {}
        self._last_feature: Any = None
        self._step_results: List[Dict[str, Any]] = []

    @property
    def active_plan(self) -> Optional[Dict[str, Any]]:
        return self._active_plan

    @property
    def next_step_index(self) -> int:
        return self._next_step_index

    def load_plan(self, raw_plan: Dict[str, Any], review_only: bool = False) -> Dict[str, Any]:
        """Validate and stage a proposed plan for step-by-step or full execution."""
        clean_plan = validate_plan(raw_plan, review_only=review_only)
        self._active_plan = clean_plan
        self._next_step_index = 0
        self._parameters_applied = False
        self._turn_start_marker = None
        self._step_results = []
        return clean_plan

    def update_staged_parameters(self, parameters: List[Dict[str, Any]], review_only: bool = False) -> Dict[str, Any]:
        """Allow inline editing of User Parameter values before applying the plan."""
        if self._active_plan is None:
            raise ValueError("No proposed plan is currently loaded.")
        updated = dict(self._active_plan)
        updated["parameters"] = parameters
        self._active_plan = validate_plan(updated, review_only=review_only)
        return self._active_plan

    def cancel_plan(self) -> None:
        """Discard the currently staged plan."""
        self._active_plan = None
        self._next_step_index = 0
        self._parameters_applied = False
        self._turn_start_marker = None
        self._step_results = []

    def _begin_turn_if_needed(self, design: Any) -> None:
        """Record the starting timeline marker position once per approved plan turn."""
        if self._turn_start_marker is None:
            self.turn_counter += 1
            self._turn_prefix = f"PARMA_{self.turn_counter:02d}"
            timeline = getattr(design, "timeline", None)
            self._turn_start_marker = int(getattr(timeline, "markerPosition", 0)) if timeline is not None else 0

    def _finalise_timeline_group(self, design: Any) -> Optional[str]:
        """Collapse all features created during this turn into one named TimelineGroup."""
        if self._active_plan is None or self._turn_start_marker is None:
            return None
        timeline = getattr(design, "timeline", None)
        if timeline is None or not hasattr(timeline, "timelineGroups"):
            return None

        start_index = self._turn_start_marker
        end_index = int(getattr(timeline, "markerPosition", start_index))
        self._turn_start_marker = None

        # TimelineGroups.add expects inclusive (startIndex, endIndex) bounds.
        if end_index > start_index:
            try:
                group = timeline.timelineGroups.add(start_index, end_index - 1)
                group_name = f"{self._turn_prefix}_{_clean_label(self._active_plan.get('title', 'Turn'))}"
                group.name = group_name
                return group_name
            except Exception:
                # Grouping is a convenience; never fail a completed build if Fusion rejects grouping.
                return None
        return None

    def _apply_plan_parameters(self, design: Any) -> List[Dict[str, Any]]:
        """Apply top-level plan User Parameters once before the first CAD step executes."""
        if self._active_plan is None or self._parameters_applied:
            return []
        applied: List[Dict[str, Any]] = []
        for param in self._active_plan.get("parameters", []):
            res = self._action_upsert_parameter(design, param)
            applied.append(res)
        self._parameters_applied = True
        return applied

    def run_next_step(self, design: Any, review_only: bool = False) -> Dict[str, Any]:
        """Execute the next step of the staged plan and return detailed health info."""
        if self._active_plan is None:
            return {"ok": False, "done": True, "message": "No proposed plan is staged."}

        # Re-validate with review_only to guarantee mutating plans are never executed in Review Only mode.
        validate_plan(self._active_plan, review_only=review_only)

        if plan_has_mutations(self._active_plan):
            param_check = check_parametric_design(design, self._adsk)
            if not param_check["ok"]:
                return {"ok": False, "done": False, "paused": True, "message": param_check["message"]}

        self._begin_turn_if_needed(design)
        param_results = self._apply_plan_parameters(design)

        steps = self._active_plan.get("steps", [])
        if self._next_step_index >= len(steps):
            group_name = self._finalise_timeline_group(design)
            return {
                "ok": True,
                "done": True,
                "parameters_applied": param_results,
                "timeline_group": group_name,
                "next_step_index": self._next_step_index,
                "total_steps": len(steps),
                "message": "All plan steps have completed.",
            }

        step = steps[self._next_step_index]
        step_result = self._execute_single_step(design, step)
        step_result["step_index"] = self._next_step_index
        step_result["step_id"] = step["id"]
        step_result["label"] = step["label"]
        self._step_results.append(step_result)
        self._next_step_index += 1

        is_done = self._next_step_index >= len(steps)
        group_name = None
        if is_done:
            group_name = self._finalise_timeline_group(design)

        health = step_result.get("health") or {}
        has_error = bool(health.get("error")) or not step_result.get("ok", True)

        return {
            "ok": not has_error,
            "done": is_done,
            "paused": has_error and not is_done,
            "parameters_applied": param_results,
            "step_result": step_result,
            "timeline_group": group_name,
            "next_step_index": self._next_step_index,
            "total_steps": len(steps),
            "message": step_result.get("message", "Step completed."),
        }

    def apply_all(self, design: Any, review_only: bool = False) -> Dict[str, Any]:
        """Run all remaining steps, pausing immediately if any feature reports an error."""
        if self._active_plan is None:
            return {"ok": False, "done": True, "results": [], "message": "No proposed plan is staged."}

        validate_plan(self._active_plan, review_only=review_only)

        if plan_has_mutations(self._active_plan):
            param_check = check_parametric_design(design, self._adsk)
            if not param_check["ok"]:
                return {"ok": False, "done": False, "paused": True, "results": [], "message": param_check["message"]}

        results: List[Dict[str, Any]] = []
        timeline_group = None

        # Handle parameter-only plans cleanly without entering the step loop.
        steps = self._active_plan.get("steps", [])
        if not steps:
            self._begin_turn_if_needed(design)
            param_results = self._apply_plan_parameters(design)
            timeline_group = self._finalise_timeline_group(design)
            return {
                "ok": True,
                "done": True,
                "paused": False,
                "parameters_applied": param_results,
                "results": [],
                "timeline_group": timeline_group,
                "next_step_index": 0,
                "message": f"Updated {len(param_results)} User Parameter(s).",
            }

        while self._next_step_index < len(steps):
            outcome = self.run_next_step(design, review_only=review_only)
            if outcome.get("step_result"):
                results.append(outcome["step_result"])
            if outcome.get("timeline_group"):
                timeline_group = outcome["timeline_group"]
            if not outcome.get("ok", False):
                return {
                    "ok": False,
                    "done": False,
                    "paused": True,
                    "results": results,
                    "timeline_group": timeline_group,
                    "next_step_index": self._next_step_index,
                    "message": (
                        f"Paused on step {self._next_step_index} due to an error: "
                        f"{outcome.get('message', 'Unknown feature error')}"
                    ),
                }

        return {
            "ok": True,
            "done": True,
            "paused": False,
            "results": results,
            "timeline_group": timeline_group,
            "next_step_index": self._next_step_index,
            "message": f"Applied all {len(results)} step(s) cleanly.",
        }

    def _execute_single_step(self, design: Any, step: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatch a single validated action and catch runtime CAD errors cleanly."""
        action = step["action"]
        params = step.get("params", {})

        dispatch = {
            "upsert_parameter": self._action_upsert_parameter,
            "create_offset_plane": self._action_create_offset_plane,
            "create_plane_at_angle": self._action_create_plane_at_angle,
            "create_tangent_plane": self._action_create_tangent_plane,
            "create_midplane": self._action_create_midplane,
            "create_plane_through_two_edges": self._action_create_plane_through_two_edges,
            "create_plane_through_three_points": self._action_create_plane_through_three_points,
            "create_tangent_plane_at_point": self._action_create_tangent_plane_at_point,
            "create_plane_along_path": self._action_create_plane_along_path,
            "create_sketch": self._action_create_sketch,
            "sketch_rectangle_centred": self._action_sketch_rectangle_centred,
            "sketch_circle": self._action_sketch_circle,
            "sketch_line_loop": self._action_sketch_line_loop,
            "add_distance_dimension": self._action_add_distance_dimension,
            "extrude_profile": self._action_extrude_profile,
            "fillet_edges": self._action_fillet_edges,
            "chamfer_edges": self._action_chamfer_edges,
            "export_stl": self._action_export_stl,
            "export_step": self._action_export_step,
            "export_sketch_dxf": self._action_export_sketch_dxf,
            "read_model_summary": self._action_read_model_summary,
            "check_interference": self._action_check_interference,
            "get_physical_properties": self._action_get_physical_properties,
            "analyze_mesh_file": self._action_analyze_mesh_file,
        }
        handler = dispatch.get(action)
        if handler is None:
            return {"ok": False, "action": action, "message": f"Unsupported action: {action}"}
        try:
            return handler(design, params)
        except Exception as exc:
            # Convert unexpected Fusion RuntimeErrors or ValueErrors into structured step failures
            # so apply_all pauses gracefully instead of leaving the builder state corrupted.
            return {"ok": False, "action": action, "message": f"{action} failed: {exc}"}

    def _action_upsert_parameter(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Create or update a named User Parameter with a plain-English comment."""
        name = str(params["name"])
        expr = str(params["expression"])
        comment = str(params.get("comment", "PARMA parameter"))
        default_unit = getattr(getattr(design, "unitsManager", None), "defaultLengthUnits", "mm")
        unit = str(params.get("unit") or default_unit)

        existing = design.userParameters.itemByName(name)
        if existing is not None:
            existing.expression = expr
            existing.comment = comment
            return {
                "ok": True,
                "action": "upsert_parameter",
                "name": name,
                "expression": expr,
                "unit": unit,
                "updated": True,
                "message": f"Updated User Parameter '{name}' = {expr}.",
            }

        val_input = self._adsk.core.ValueInput.createByString(expr)
        design.userParameters.add(name, val_input, unit, comment)
        return {
            "ok": True,
            "action": "upsert_parameter",
            "name": name,
            "expression": expr,
            "unit": unit,
            "updated": False,
            "message": f"Created User Parameter '{name}' = {expr} ({unit}).",
        }

    def _resolve_sketch(self, design: Any, sketch_ref: str) -> Any:
        """Look up a sketch by unprefixed plan name, turn-prefixed name, or entityToken."""
        if sketch_ref in self._sketches:
            return self._sketches[sketch_ref]
        prefixed = f"{self._turn_prefix}_{_clean_label(sketch_ref, 'Sketch')}"
        if prefixed in self._sketches:
            return self._sketches[prefixed]
        root = design.rootComponent
        if hasattr(root, "sketches"):
            found = root.sketches.itemByName(sketch_ref) or root.sketches.itemByName(prefixed)
            if found is not None:
                return found
        if sketch_ref and hasattr(design, "findEntityByToken"):
            try:
                by_token = design.findEntityByToken(sketch_ref)
                if by_token:
                    return by_token[0]
            except Exception:
                pass
        raise ValueError(f"Sketch '{sketch_ref}' could not be found.")

    def _resolve_entity_token(self, design: Any, token: Any) -> Any:
        """Resolve a Fusion entityToken into its live B-Rep face, edge, curve, or vertex."""
        if not token or not hasattr(design, "findEntityByToken"):
            return None
        try:
            found = design.findEntityByToken(str(token))
            if found:
                return found[0]
        except Exception:
            return None
        return None

    def _resolve_plane(self, design: Any, spec: Any, default_xy: bool = False) -> Any:
        """Resolve XY/XZ/YZ, a named construction plane from this or earlier turns, or an entityToken."""
        root = design.rootComponent
        ref = str(spec or "").strip()
        if ref:
            # 1. Check construction planes created earlier in this session.
            if ref in self._planes:
                return self._planes[ref]
            prefixed = f"{self._turn_prefix}_{_clean_label(ref, 'Plane')}"
            if prefixed in self._planes:
                return self._planes[prefixed]

            # 2. Check Fusion's three standard origin construction planes.
            upper = ref.upper()
            if upper == "XY":
                return root.xYConstructionPlane
            if upper == "XZ":
                return root.xZConstructionPlane
            if upper == "YZ":
                return root.yZConstructionPlane

            # 3. Check existing construction planes on the root component by name.
            cplanes = getattr(root, "constructionPlanes", None)
            if cplanes is not None and hasattr(cplanes, "itemByName"):
                found = cplanes.itemByName(ref) or cplanes.itemByName(prefixed)
                if found is not None:
                    return found

            # 4. Finally resolve as a Fusion entityToken (e.g. a selected planar B-Rep face).
            by_tok = self._resolve_entity_token(design, ref)
            if by_tok is not None:
                return by_tok

        if default_xy:
            return root.xYConstructionPlane
        raise ValueError(f"Planar face or construction plane '{spec}' could not be resolved.")

    def _resolve_linear_entity(self, design: Any, spec: Any) -> Any:
        """Resolve X/Y/Z origin axes, a named construction axis, or a straight edge/line entityToken."""
        root = design.rootComponent
        ref = str(spec or "").strip()
        upper = ref.upper()
        if upper in ("X", "X_AXIS"):
            return root.xConstructionAxis
        if upper in ("Y", "Y_AXIS"):
            return root.yConstructionAxis
        if upper in ("Z", "Z_AXIS"):
            return root.zConstructionAxis

        axes = getattr(root, "constructionAxes", None)
        if axes is not None and hasattr(axes, "itemByName"):
            found = axes.itemByName(ref)
            if found is not None:
                return found

        by_tok = self._resolve_entity_token(design, ref)
        if by_tok is not None:
            return by_tok
        raise ValueError(f"Linear edge or axis '{spec}' could not be resolved.")

    def _resolve_point_entity(self, design: Any, spec: Any) -> Any:
        """Resolve ORIGIN, an [x_mm, y_mm, z_mm] coordinate (creating a ConstructionPoint), or an entityToken."""
        root = design.rootComponent
        # Allow [x_mm, y_mm, z_mm] numeric triples by creating a real parametric ConstructionPoint.
        if isinstance(spec, (list, tuple)) and len(spec) == 3:
            pt3d = self._adsk.core.Point3D.create(
                float(spec[0]) / 10.0,
                float(spec[1]) / 10.0,
                float(spec[2]) / 10.0,
            )
            cpoints = getattr(root, "constructionPoints", None)
            if cpoints is not None and hasattr(cpoints, "createInput"):
                pt_input = cpoints.createInput()
                pt_input.setByPoint(pt3d)
                return cpoints.add(pt_input)
            return pt3d

        ref = str(spec or "").strip()
        if ref.upper() == "ORIGIN":
            return root.originConstructionPoint

        cpoints = getattr(root, "constructionPoints", None)
        if cpoints is not None and hasattr(cpoints, "itemByName"):
            found = cpoints.itemByName(ref)
            if found is not None:
                return found

        by_tok = self._resolve_entity_token(design, ref)
        if by_tok is not None:
            return by_tok
        raise ValueError(f"Point or vertex '{spec}' could not be resolved.")

    def _register_plane(self, plane: Any, raw_name: str, fallback: str = "Plane") -> str:
        """Rename a newly created ConstructionPlane and index it for later sketches/planes."""
        full_name = f"{self._turn_prefix}_{_clean_label(raw_name, fallback)}"
        plane.name = full_name
        self._planes[raw_name] = plane
        self._planes[full_name] = plane
        return full_name

    def _action_create_offset_plane(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Offset Plane: parallel to an existing plane or planar face at a parametric distance."""
        root = design.rootComponent
        base_plane = (
            self._resolve_entity_token(design, params.get("entity_token"))
            or self._resolve_plane(design, params.get("plane", "XY"), default_xy=True)
        )
        offset_expr = str(params["offset"])
        cplanes = root.constructionPlanes
        plane_input = cplanes.createInput()
        plane_input.setByOffset(base_plane, self._adsk.core.ValueInput.createByString(offset_expr))
        plane = cplanes.add(plane_input)
        full_name = self._register_plane(plane, str(params.get("name", "Offset_Plane")), "Offset_Plane")

        # Keep the live User Parameter link on the offset plane definition.
        fusion_mod = self._adsk.fusion
        if hasattr(fusion_mod, "OffsetConstructionPlaneDefinition"):
            defn = fusion_mod.OffsetConstructionPlaneDefinition.cast(getattr(plane, "definition", None))
            if defn is not None and getattr(defn, "offset", None) is not None:
                defn.offset.expression = offset_expr

        health = inspect_feature_health(plane, self._adsk)
        return {
            "ok": not health["error"],
            "action": "create_offset_plane",
            "name": full_name,
            "offset_expression": offset_expr,
            "health": health,
            "message": f"Created Offset Plane '{full_name}' at offset {offset_expr}.",
        }

    def _action_create_plane_at_angle(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Plane at Angle: rotated around an axis or straight edge by a parametric angle."""
        root = design.rootComponent
        linear = self._resolve_linear_entity(design, params["linear_entity"])
        ref_plane = self._resolve_plane(design, params.get("reference_plane", "XY"), default_xy=True)
        angle_expr = str(params["angle"])

        cplanes = root.constructionPlanes
        plane_input = cplanes.createInput()
        plane_input.setByAngle(linear, self._adsk.core.ValueInput.createByString(angle_expr), ref_plane)
        plane = cplanes.add(plane_input)
        full_name = self._register_plane(plane, str(params.get("name", "Angle_Plane")), "Angle_Plane")

        fusion_mod = self._adsk.fusion
        if hasattr(fusion_mod, "AngleConstructionPlaneDefinition"):
            defn = fusion_mod.AngleConstructionPlaneDefinition.cast(getattr(plane, "definition", None))
            if defn is not None and getattr(defn, "angle", None) is not None:
                defn.angle.expression = angle_expr

        health = inspect_feature_health(plane, self._adsk)
        return {
            "ok": not health["error"],
            "action": "create_plane_at_angle",
            "name": full_name,
            "angle_expression": angle_expr,
            "health": health,
            "message": f"Created Plane at Angle '{full_name}' rotated by {angle_expr}.",
        }

    def _action_create_tangent_plane(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Tangent Plane: tangent to a cylindrical/curved face at a parametric angle to a reference plane."""
        root = design.rootComponent
        face = self._resolve_entity_token(design, params["tangent_face"])
        if face is None:
            return {
                "ok": False,
                "action": "create_tangent_plane",
                "message": "Could not resolve 'tangent_face'. Select a cylindrical/curved face and send selection first.",
            }
        ref_plane = self._resolve_plane(design, params.get("reference_plane", "XY"), default_xy=True)
        angle_expr = str(params["angle"])

        cplanes = root.constructionPlanes
        plane_input = cplanes.createInput()
        plane_input.setByTangent(face, self._adsk.core.ValueInput.createByString(angle_expr), ref_plane)
        plane = cplanes.add(plane_input)
        full_name = self._register_plane(plane, str(params.get("name", "Tangent_Plane")), "Tangent_Plane")

        fusion_mod = self._adsk.fusion
        if hasattr(fusion_mod, "TangentConstructionPlaneDefinition"):
            defn = fusion_mod.TangentConstructionPlaneDefinition.cast(getattr(plane, "definition", None))
            if defn is not None and getattr(defn, "angle", None) is not None:
                defn.angle.expression = angle_expr

        health = inspect_feature_health(plane, self._adsk)
        return {
            "ok": not health["error"],
            "action": "create_tangent_plane",
            "name": full_name,
            "angle_expression": angle_expr,
            "health": health,
            "message": f"Created Tangent Plane '{full_name}' at angle {angle_expr}.",
        }

    def _action_create_midplane(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Midplane: sits halfway between two selected faces or construction planes."""
        root = design.rootComponent
        plane_one = self._resolve_plane(design, params["plane_one"])
        plane_two = self._resolve_plane(design, params["plane_two"])

        cplanes = root.constructionPlanes
        plane_input = cplanes.createInput()
        plane_input.setByTwoPlanes(plane_one, plane_two)
        plane = cplanes.add(plane_input)
        full_name = self._register_plane(plane, str(params.get("name", "Midplane")), "Midplane")

        health = inspect_feature_health(plane, self._adsk)
        return {
            "ok": not health["error"],
            "action": "create_midplane",
            "name": full_name,
            "health": health,
            "message": f"Created Midplane '{full_name}' between two planes/faces.",
        }

    def _action_create_plane_through_two_edges(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Plane Through Two Edges: defined by two coplanar straight edges or axes."""
        root = design.rootComponent
        edge_one = self._resolve_linear_entity(design, params["edge_one"])
        edge_two = self._resolve_linear_entity(design, params["edge_two"])

        cplanes = root.constructionPlanes
        plane_input = cplanes.createInput()
        plane_input.setByTwoEdges(edge_one, edge_two)
        plane = cplanes.add(plane_input)
        full_name = self._register_plane(plane, str(params.get("name", "TwoEdges_Plane")), "TwoEdges_Plane")

        health = inspect_feature_health(plane, self._adsk)
        return {
            "ok": not health["error"],
            "action": "create_plane_through_two_edges",
            "name": full_name,
            "health": health,
            "message": f"Created Plane Through Two Edges '{full_name}'.",
        }

    def _action_create_plane_through_three_points(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Plane Through Three Points: defined by three non-collinear vertices, points, or [x, y, z] mm coords."""
        root = design.rootComponent
        p1 = self._resolve_point_entity(design, params["point_one"])
        p2 = self._resolve_point_entity(design, params["point_two"])
        p3 = self._resolve_point_entity(design, params["point_three"])

        cplanes = root.constructionPlanes
        plane_input = cplanes.createInput()
        plane_input.setByThreePoints(p1, p2, p3)
        plane = cplanes.add(plane_input)
        full_name = self._register_plane(plane, str(params.get("name", "ThreePoints_Plane")), "ThreePoints_Plane")

        health = inspect_feature_health(plane, self._adsk)
        return {
            "ok": not health["error"],
            "action": "create_plane_through_three_points",
            "name": full_name,
            "health": health,
            "message": f"Created Plane Through Three Points '{full_name}'.",
        }

    def _action_create_tangent_plane_at_point(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Tangent Plane at Point: tangent to a curved face pinned at a specific vertex or point."""
        root = design.rootComponent
        face = self._resolve_entity_token(design, params["tangent_face"])
        if face is None:
            return {
                "ok": False,
                "action": "create_tangent_plane_at_point",
                "message": "Could not resolve 'tangent_face'. Select a curved face and send selection first.",
            }
        point = self._resolve_point_entity(design, params["point"])

        cplanes = root.constructionPlanes
        plane_input = cplanes.createInput()
        plane_input.setByTangentAtPoint(face, point)
        plane = cplanes.add(plane_input)
        full_name = self._register_plane(plane, str(params.get("name", "TangentPoint_Plane")), "TangentPoint_Plane")

        health = inspect_feature_health(plane, self._adsk)
        return {
            "ok": not health["error"],
            "action": "create_tangent_plane_at_point",
            "name": full_name,
            "health": health,
            "message": f"Created Tangent Plane at Point '{full_name}'.",
        }

    def _action_create_plane_along_path(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Plane Along Path: perpendicular to an edge or sketch curve at a ratio (0..1) or physical distance."""
        root = design.rootComponent
        path_entity = self._resolve_entity_token(design, params["path"])
        if path_entity is None:
            # Also allow referencing a sketch line by name/index if passed as linear entity.
            try:
                path_entity = self._resolve_linear_entity(design, params["path"])
            except ValueError:
                return {
                    "ok": False,
                    "action": "create_plane_along_path",
                    "message": "Could not resolve 'path'. Select a sketch curve or edge and send selection first.",
                }

        raw_dist = params["distance"]
        dist_expr = str(raw_dist)
        if isinstance(raw_dist, (int, float)) and not isinstance(raw_dist, bool):
            val_input = self._adsk.core.ValueInput.createByReal(float(raw_dist))
        else:
            val_input = self._adsk.core.ValueInput.createByString(dist_expr)

        cplanes = root.constructionPlanes
        plane_input = cplanes.createInput()
        plane_input.setByDistanceOnPath(path_entity, val_input)
        plane = cplanes.add(plane_input)
        full_name = self._register_plane(plane, str(params.get("name", "Path_Plane")), "Path_Plane")

        fusion_mod = self._adsk.fusion
        if hasattr(fusion_mod, "DistanceOnPathConstructionPlaneDefinition"):
            defn = fusion_mod.DistanceOnPathConstructionPlaneDefinition.cast(getattr(plane, "definition", None))
            if defn is not None and getattr(defn, "distance", None) is not None and isinstance(raw_dist, str):
                defn.distance.expression = dist_expr

        health = inspect_feature_health(plane, self._adsk)
        return {
            "ok": not health["error"],
            "action": "create_plane_along_path",
            "name": full_name,
            "distance_expression": dist_expr,
            "health": health,
            "message": f"Created Plane Along Path '{full_name}' at {dist_expr}.",
        }

    def _action_create_sketch(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Create a new sketch on XY, XZ, YZ, any named construction plane, or a planar face entityToken."""
        root = design.rootComponent
        plane_spec = str(params.get("plane", "XY"))
        plane_entity = self._resolve_entity_token(design, params.get("entity_token"))
        if plane_entity is None:
            plane_entity = self._resolve_plane(design, plane_spec, default_xy=True)

        sketch = root.sketches.add(plane_entity)
        raw_name = str(params.get("name", "Sketch"))
        full_name = f"{self._turn_prefix}_{_clean_label(raw_name, 'Sketch')}"
        sketch.name = full_name
        # Index under both the plan's short name and Fusion's prefixed name for later steps.
        self._sketches[raw_name] = sketch
        self._sketches[full_name] = sketch
        health = inspect_feature_health(sketch, self._adsk)
        return {
            "ok": not health["error"],
            "action": "create_sketch",
            "name": full_name,
            "health": health,
            "message": f"Created sketch '{full_name}' on {plane_spec}.",
        }

    def _action_sketch_rectangle_centred(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Draw a centre-point rectangle and link its width/height dimensions to expressions."""
        sketch = self._resolve_sketch(design, str(params["sketch"]))
        width_expr = str(params["width"])
        height_expr = str(params["height"])
        # Fusion's sketch API always operates in centimetres internally (mm / 10.0).
        cx = float(params.get("centre_x_mm", 0.0)) / 10.0
        cy = float(params.get("centre_y_mm", 0.0)) / 10.0

        centre = self._adsk.core.Point3D.create(cx, cy, 0.0)
        corner = self._adsk.core.Point3D.create(cx + 2.0, cy + 1.5, 0.0)
        lines = sketch.sketchCurves.sketchLines.addCenterPointRectangle(centre, corner)

        top_line = lines.item(0)
        side_line = lines.item(1)

        # Assign live parameter expressions to the sketch dimensions so editing User
        # Parameters later dynamically resizes the rectangle.
        orientations = self._adsk.fusion.DimensionOrientations
        dim_w = sketch.sketchDimensions.addDistanceDimension(
            top_line.startSketchPoint,
            top_line.endSketchPoint,
            orientations.HorizontalDimensionOrientation,
            self._adsk.core.Point3D.create(cx, cy + 2.5, 0.0),
        )
        dim_w.parameter.expression = width_expr

        dim_h = sketch.sketchDimensions.addDistanceDimension(
            side_line.startSketchPoint,
            side_line.endSketchPoint,
            orientations.VerticalDimensionOrientation,
            self._adsk.core.Point3D.create(cx + 3.0, cy, 0.0),
        )
        dim_h.parameter.expression = height_expr

        return {
            "ok": True,
            "action": "sketch_rectangle_centred",
            "sketch": sketch.name,
            "width_expression": width_expr,
            "height_expression": height_expr,
            "message": f"Added centred rectangle to '{sketch.name}' constrained to {width_expr} x {height_expr}.",
        }

    def _action_sketch_circle(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Draw a circle and link its diameter dimension to a named parameter or expression."""
        sketch = self._resolve_sketch(design, str(params["sketch"]))
        diameter_expr = str(params["diameter"])
        # Convert mm centre coordinates to Fusion's internal cm units.
        cx = float(params.get("centre_x_mm", 0.0)) / 10.0
        cy = float(params.get("centre_y_mm", 0.0)) / 10.0

        centre = self._adsk.core.Point3D.create(cx, cy, 0.0)
        circle = sketch.sketchCurves.sketchCircles.addByCenterRadius(centre, 1.0)
        dim_d = sketch.sketchDimensions.addDiameterDimension(
            circle,
            self._adsk.core.Point3D.create(cx + 1.5, cy + 1.5, 0.0),
        )
        dim_d.parameter.expression = diameter_expr

        return {
            "ok": True,
            "action": "sketch_circle",
            "sketch": sketch.name,
            "diameter_expression": diameter_expr,
            "message": f"Added circle to '{sketch.name}' with diameter linked to {diameter_expr}.",
        }

    def _action_sketch_line_loop(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Draw a closed polygon loop by chaining SketchPoint endpoints into a watertight profile."""
        sketch = self._resolve_sketch(design, str(params["sketch"]))
        points = params["points"]
        lines_api = sketch.sketchCurves.sketchLines

        # Convert [x_mm, y_mm] coordinates into Fusion Point3D objects in centimetres.
        pts_3d = [
            self._adsk.core.Point3D.create(float(pt[0]) / 10.0, float(pt[1]) / 10.0, 0.0)
            for pt in points
        ]
        created_lines = []
        # Chain consecutive lines using the previous line's endSketchPoint and close onto
        # first_line.startSketchPoint so Fusion guarantees a closed, extrudable profile.
        first_line = lines_api.addByTwoPoints(pts_3d[0], pts_3d[1])
        created_lines.append(first_line)
        prev_end = first_line.endSketchPoint
        for pt in pts_3d[2:]:
            seg = lines_api.addByTwoPoints(prev_end, pt)
            created_lines.append(seg)
            prev_end = seg.endSketchPoint
        closing_seg = lines_api.addByTwoPoints(prev_end, first_line.startSketchPoint)
        created_lines.append(closing_seg)

        return {
            "ok": True,
            "action": "sketch_line_loop",
            "sketch": sketch.name,
            "segment_count": len(created_lines),
            "message": f"Added closed {len(created_lines)}-segment line loop to '{sketch.name}'.",
        }

    def _action_add_distance_dimension(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Add a horizontal, vertical, or aligned sketch dimension linked to an expression."""
        sketch = self._resolve_sketch(design, str(params["sketch"]))
        expr = str(params["expression"])
        orientation_key = str(params.get("orientation", "aligned")).lower()

        orientations = self._adsk.fusion.DimensionOrientations
        orient_map = {
            "horizontal": orientations.HorizontalDimensionOrientation,
            "vertical": orientations.VerticalDimensionOrientation,
            "aligned": orientations.AlignedDimensionOrientation,
        }
        orientation = orient_map.get(orientation_key, orientations.AlignedDimensionOrientation)

        p1 = None
        p2 = None
        if params.get("entity_one_token") and params.get("entity_two_token"):
            e1 = design.findEntityByToken(str(params["entity_one_token"]))
            e2 = design.findEntityByToken(str(params["entity_two_token"]))
            if e1 and e2:
                p1, p2 = e1[0], e2[0]
        elif hasattr(sketch, "sketchCurves") and sketch.sketchCurves.sketchLines.count > 0:
            line_idx = int(params.get("line_index", 0))
            line_count = int(sketch.sketchCurves.sketchLines.count)
            if line_idx < 0 or line_idx >= line_count:
                return {
                    "ok": False,
                    "action": "add_distance_dimension",
                    "message": f"Line index {line_idx} is out of range for '{sketch.name}' ({line_count} line(s)).",
                }
            line = sketch.sketchCurves.sketchLines.item(line_idx)
            p1 = line.startSketchPoint
            p2 = line.endSketchPoint

        if p1 is None or p2 is None:
            return {
                "ok": False,
                "action": "add_distance_dimension",
                "message": "Could not resolve two points for distance dimension.",
            }

        dim = sketch.sketchDimensions.addDistanceDimension(
            p1,
            p2,
            orientation,
            self._adsk.core.Point3D.create(1.0, 1.0, 0.0),
        )
        dim.parameter.expression = expr
        return {
            "ok": True,
            "action": "add_distance_dimension",
            "sketch": sketch.name,
            "expression": expr,
            "message": f"Added distance dimension linked to '{expr}' on '{sketch.name}'.",
        }

    def _action_extrude_profile(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Extrude a closed sketch profile and preserve its live parameter expression link."""
        root = design.rootComponent
        sketch = self._resolve_sketch(design, str(params["sketch"]))
        profile_index = int(params.get("profile_index", 0))
        profile_count = int(getattr(sketch.profiles, "count", 0))
        if profile_index < 0 or profile_index >= profile_count:
            return {
                "ok": False,
                "action": "extrude_profile",
                "message": f"Profile index {profile_index} not found on '{sketch.name}' ({profile_count} profile(s)).",
            }

        profile = sketch.profiles.item(profile_index)
        op_name = str(params.get("operation", "new_body")).lower()
        ops = self._adsk.fusion.FeatureOperations
        op_map = {
            "new_body": ops.NewBodyFeatureOperation,
            "join": ops.JoinFeatureOperation,
            "cut": ops.CutFeatureOperation,
            "intersect": ops.IntersectFeatureOperation,
        }
        operation = op_map.get(op_name, ops.NewBodyFeatureOperation)

        distance_expr = str(params["distance"])
        symmetric = bool(params.get("symmetric", False))
        extrudes = root.features.extrudeFeatures
        ext_input = extrudes.createInput(profile, operation)
        dist_val = self._adsk.core.ValueInput.createByString(distance_expr)

        # Prefer Fusion's modern setSymmetricExtent / setOneSideExtent APIs over the
        # retired setDistanceExtent method, falling back safely for older builds or mocks.
        fusion_mod = self._adsk.fusion
        if symmetric and hasattr(ext_input, "setSymmetricExtent"):
            ext_input.setSymmetricExtent(dist_val, True)
        elif (
            not symmetric
            and hasattr(ext_input, "setOneSideExtent")
            and hasattr(fusion_mod, "DistanceExtentDefinition")
            and hasattr(fusion_mod.DistanceExtentDefinition, "create")
            and hasattr(fusion_mod, "ExtentDirections")
        ):
            extent_def = fusion_mod.DistanceExtentDefinition.create(dist_val)
            ext_input.setOneSideExtent(extent_def, fusion_mod.ExtentDirections.PositiveExtentDirection)
        else:
            ext_input.setDistanceExtent(symmetric, dist_val)

        ext = extrudes.add(ext_input)
        raw_name = str(params.get("name", "Extrude"))
        ext.name = f"{self._turn_prefix}_{_clean_label(raw_name, 'Extrude')}"

        # Explicitly cast extentOne and re-assign the live parameter expression so
        # Fusion keeps the parametric link instead of baking an evaluated number.
        ext_def = None
        if symmetric and hasattr(fusion_mod, "SymmetricExtentDefinition"):
            ext_def = fusion_mod.SymmetricExtentDefinition.cast(ext.extentOne)
        if ext_def is None and hasattr(fusion_mod, "DistanceExtentDefinition"):
            ext_def = fusion_mod.DistanceExtentDefinition.cast(ext.extentOne)
        if ext_def is not None and getattr(ext_def, "distance", None) is not None:
            ext_def.distance.expression = distance_expr

        self._last_feature = ext
        health = inspect_feature_health(ext, self._adsk)
        return {
            "ok": not health["error"],
            "action": "extrude_profile",
            "name": ext.name,
            "distance_expression": distance_expr,
            "health": health,
            "message": (
                f"Created extrude '{ext.name}' linked to {distance_expr}."
                if not health["error"]
                else f"Extrude '{ext.name}' reported an error: {health['message']}"
            ),
        }

    def _collect_edges(self, design: Any, params: Dict[str, Any]) -> Any:
        """Resolve edges from explicit entityTokens, or default to the last feature's bodies."""
        edges = self._adsk.core.ObjectCollection.create()
        tokens = params.get("edge_tokens") or []
        if tokens and hasattr(design, "findEntityByToken"):
            for token in tokens:
                found = design.findEntityByToken(str(token))
                if found:
                    edges.add(found[0])
        elif self._last_feature is not None and hasattr(self._last_feature, "bodies"):
            for b_idx in range(self._last_feature.bodies.count):
                body = self._last_feature.bodies.item(b_idx)
                for e_idx in range(body.edges.count):
                    edges.add(body.edges.item(e_idx))
        return edges

    def _action_fillet_edges(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Apply a constant-radius fillet using edgeSetInputs (with legacy fallback)."""
        root = design.rootComponent
        edges = self._collect_edges(design, params)
        if getattr(edges, "count", 0) == 0:
            return {
                "ok": False,
                "action": "fillet_edges",
                "message": "No edges were found to fillet. Select edges or pass edge_tokens.",
            }

        radius_expr = str(params["radius"])
        fillets = root.features.filletFeatures
        fillet_input = fillets.createInput()
        radius_val = self._adsk.core.ValueInput.createByString(radius_expr)

        # FilletFeatureInput.addConstantRadiusEdgeSet was retired in Nov 2022 in favour
        # of edgeSetInputs.addConstantRadiusEdgeSet; keep the old call as a fallback.
        if hasattr(fillet_input, "edgeSetInputs"):
            fillet_input.edgeSetInputs.addConstantRadiusEdgeSet(edges, radius_val, True)
        else:
            fillet_input.addConstantRadiusEdgeSet(edges, radius_val, True)

        fillet = fillets.add(fillet_input)
        fillet.name = f"{self._turn_prefix}_{_clean_label(str(params.get('name', 'Fillet')), 'Fillet')}"
        self._last_feature = fillet
        health = inspect_feature_health(fillet, self._adsk)
        return {
            "ok": not health["error"],
            "action": "fillet_edges",
            "name": fillet.name,
            "radius_expression": radius_expr,
            "health": health,
            "message": f"Created fillet '{fillet.name}' with radius {radius_expr}.",
        }

    def _action_chamfer_edges(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        """Apply an equal-distance chamfer using Fusion's modern createInput2 API."""
        root = design.rootComponent
        edges = self._collect_edges(design, params)
        if getattr(edges, "count", 0) == 0:
            return {
                "ok": False,
                "action": "chamfer_edges",
                "message": "No edges were found to chamfer. Select edges or pass edge_tokens.",
            }

        dist_expr = str(params["distance"])
        chamfers = root.features.chamferFeatures
        chamfer_input = chamfers.createInput2()
        chamfer_input.chamferEdgeSets.addEqualDistanceChamferEdgeSet(
            edges,
            self._adsk.core.ValueInput.createByString(dist_expr),
            True,
        )
        chamfer = chamfers.add(chamfer_input)
        chamfer.name = f"{self._turn_prefix}_{_clean_label(str(params.get('name', 'Chamfer')), 'Chamfer')}"
        self._last_feature = chamfer
        health = inspect_feature_health(chamfer, self._adsk)
        return {
            "ok": not health["error"],
            "action": "chamfer_edges",
            "name": chamfer.name,
            "distance_expression": dist_expr,
            "health": health,
            "message": f"Created chamfer '{chamfer.name}' with distance {dist_expr}.",
        }

    def _action_export_stl(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        return export_stl(design, str(params["output_path"]))

    def _action_export_step(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        return export_step(design, str(params["output_path"]))

    def _action_export_sketch_dxf(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        sketch = self._resolve_sketch(design, str(params["sketch"]))
        return export_sketch_dxf(design, sketch, str(params["output_path"]))

    def _action_read_model_summary(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        summary = read_model_summary(design)
        return {"ok": True, "action": "read_model_summary", "data": summary, "message": "Read model summary."}

    def _action_check_interference(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        return check_interference(design, params.get("entity_tokens"))

    def _action_get_physical_properties(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        return get_physical_properties(design, params.get("entity_tokens"))

    def _action_analyze_mesh_file(self, design: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        return analyze_mesh_file(
            str(params["file_path"]),
            source_unit=str(params.get("unit", "mm")),
        )
