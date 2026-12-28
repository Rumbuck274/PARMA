"""Export helpers (STL, STEP, runtime-guarded DXF) and standalone Fusion script generator."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Optional


def export_stl(design: Any, output_path: str, target_entity: Optional[Any] = None) -> Dict[str, Any]:
    """Export the root component or a target body/component to STL via ExportManager."""
    if design is None or not hasattr(design, "exportManager"):
        return {"ok": False, "message": "No active Fusion design available for STL export."}

    out = Path(output_path).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    geometry = target_entity if target_entity is not None else design.rootComponent

    export_mgr = design.exportManager
    # Note Fusion's argument order: createSTLExportOptions(geometry, filename).
    options = export_mgr.createSTLExportOptions(geometry, str(out))
    if hasattr(options, "isBinaryFormat"):
        # Binary STL produces much smaller files than ASCII STL.
        options.isBinaryFormat = True
    success = export_mgr.execute(options)
    return {
        "ok": bool(success),
        "path": str(out),
        "message": f"Exported STL to {out}" if success else f"STL export failed for {out}",
    }


def export_step(design: Any, output_path: str, target_entity: Optional[Any] = None) -> Dict[str, Any]:
    """Export the root component or a target component to STEP via ExportManager."""
    if design is None or not hasattr(design, "exportManager"):
        return {"ok": False, "message": "No active Fusion design available for STEP export."}

    out = Path(output_path).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    geometry = target_entity if target_entity is not None else design.rootComponent

    export_mgr = design.exportManager
    # Note Fusion's argument order: createSTEPExportOptions(filename, component).
    options = export_mgr.createSTEPExportOptions(str(out), geometry)
    success = export_mgr.execute(options)
    return {
        "ok": bool(success),
        "path": str(out),
        "message": f"Exported STEP to {out}" if success else f"STEP export failed for {out}",
    }


def export_sketch_dxf(design: Any, sketch: Any, output_path: str) -> Dict[str, Any]:
    """Export a sketch to DXF using the runtime-guarded createDXFSketchExportOptions API.

    Checks hasattr(export_mgr, 'createDXFSketchExportOptions') at runtime because
    this API replaced the retired Sketch.saveAsDXF method in January 2025.
    Falls back gracefully to Sketch.saveAsDXF on older Fusion builds if available.
    """
    if design is None or not hasattr(design, "exportManager"):
        return {"ok": False, "message": "No active Fusion design available for DXF export."}
    if sketch is None:
        return {"ok": False, "message": "No sketch was provided for DXF export."}

    out = Path(output_path).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    export_mgr = design.exportManager

    if hasattr(export_mgr, "createDXFSketchExportOptions"):
        # Try Fusion's (filename, sketch) signature first, falling back to (sketch, filename)
        # in case a preview build or mock reverses the argument order.
        try:
            options = export_mgr.createDXFSketchExportOptions(str(out), sketch)
        except TypeError:
            options = export_mgr.createDXFSketchExportOptions(sketch, str(out))
        success = export_mgr.execute(options)
        return {
            "ok": bool(success),
            "path": str(out),
            "message": f"Exported sketch DXF to {out}" if success else f"DXF export failed for {out}",
        }

    # Compatibility fallback for older Fusion builds prior to createDXFSketchExportOptions.
    if hasattr(sketch, "saveAsDXF"):
        success = sketch.saveAsDXF(str(out))
        return {
            "ok": bool(success),
            "path": str(out),
            "message": f"Exported sketch DXF to {out}" if success else f"DXF export failed for {out}",
        }

    return {
        "ok": False,
        "path": "",
        "message": (
            "DXF sketch export (createDXFSketchExportOptions) is not available in this "
            "Fusion build. Export the sketch manually via right-click > Save As DXF."
        ),
    }


def generate_standalone_script(
    plan: Dict[str, Any],
    output_dir: Path,
    script_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate a ready-to-run local Fusion Python script folder from an approved plan.

    Allows users to rerun repeatable parametric parts inside Fusion with zero AI calls.
    """
    raw_title = script_name or str(plan.get("title", "PARMA_Generated_Part"))
    clean_name = re.sub(r"[^A-Za-z0-9_]", "_", raw_title.strip()).strip("_") or "PARMA_Generated_Part"
    if clean_name[0].isdigit():
        clean_name = f"PARMA_{clean_name}"

    script_folder = Path(output_dir).expanduser() / clean_name
    script_folder.mkdir(parents=True, exist_ok=True)

    manifest_path = script_folder / f"{clean_name}.manifest"
    py_path = script_folder / f"{clean_name}.py"

    # Fusion scripts require a companion .manifest JSON file alongside the .py entry point.
    manifest = {
        "autodeskProduct": "Fusion",
        "type": "script",
        "author": "Generated by PARMA",
        "description": {
            "": str(plan.get("summary", "Standalone parametric Fusion script exported by PARMA."))
        },
        "supportedOS": "windows|mac",
        "editEnabled": True,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    # Embed the plan via json.loads(repr(json_string)) so JSON booleans/nulls
    # (true/false/null) never cause Python NameErrors when the script runs in Fusion.
    plan_json_literal = repr(json.dumps(plan, indent=2, ensure_ascii=False))
    script_source = f'''"""Standalone Autodesk Fusion parametric script generated by PARMA.

Run this script directly from Fusion's Scripts and Add-Ins dialog (Shift+S)
to rebuild the approved parametric design with zero AI API calls.
"""

import json
import traceback
import adsk.core
import adsk.fusion

APPROVED_PLAN = json.loads({plan_json_literal})


def _upsert_parameter(design, name, expression, unit, comment):
    """Create or update a named Fusion User Parameter."""
    existing = design.userParameters.itemByName(name)
    if existing:
        existing.expression = str(expression)
        if comment:
            existing.comment = str(comment)
        return existing
    target_unit = unit or design.unitsManager.defaultLengthUnits
    val_input = adsk.core.ValueInput.createByString(str(expression))
    return design.userParameters.add(name, val_input, target_unit, str(comment or "PARMA parameter"))


def _resolve_plane(root, plane_name):
    """Map XY / XZ / YZ plane names to Fusion's root construction planes."""
    key = str(plane_name or "XY").upper()
    if key == "XZ":
        return root.xZConstructionPlane
    if key == "YZ":
        return root.yZConstructionPlane
    return root.xYConstructionPlane


def run(context):
    ui = None
    try:
        app = adsk.core.Application.get()
        ui = app.userInterface
        design = adsk.fusion.Design.cast(app.activeProduct)
        if not design:
            ui.messageBox("No active Fusion design is open.")
            return
        if design.designType != adsk.fusion.DesignTypes.ParametricDesignType:
            ui.messageBox("Please enable Capture Design History before running this script.")
            return

        root = design.rootComponent
        start_index = design.timeline.markerPosition
        sketches = {{}}
        last_feature = None

        # 1. Create or update all top-level User Parameters first.
        for param in APPROVED_PLAN.get("parameters", []):
            _upsert_parameter(
                design,
                param["name"],
                param["expression"],
                param.get("unit", ""),
                param.get("comment", "PARMA parameter"),
            )

        # 2. Execute each ordered CAD step in the approved plan.
        for step in APPROVED_PLAN.get("steps", []):
            action = step.get("action")
            params = step.get("params", {{}})

            if action == "upsert_parameter":
                _upsert_parameter(
                    design,
                    params["name"],
                    params["expression"],
                    params.get("unit", ""),
                    params.get("comment", "PARMA parameter"),
                )
            elif action == "create_sketch":
                plane = _resolve_plane(root, params.get("plane", "XY"))
                sketch = root.sketches.add(plane)
                sketch.name = params.get("name", "PARMA_Sketch")
                sketches[sketch.name] = sketch
            elif action == "sketch_rectangle_centred":
                sketch = sketches.get(params.get("sketch"))
                if sketch:
                    # Fusion internal coordinates are centimetres (mm / 10).
                    cx = float(params.get("centre_x_mm", 0.0)) / 10.0
                    cy = float(params.get("centre_y_mm", 0.0)) / 10.0
                    centre = adsk.core.Point3D.create(cx, cy, 0)
                    corner = adsk.core.Point3D.create(cx + 2.0, cy + 1.5, 0)
                    lines = sketch.sketchCurves.sketchLines.addCenterPointRectangle(centre, corner)
                    top_line = lines.item(0)
                    side_line = lines.item(1)
                    dim_w = sketch.sketchDimensions.addDistanceDimension(
                        top_line.startSketchPoint,
                        top_line.endSketchPoint,
                        adsk.fusion.DimensionOrientations.HorizontalDimensionOrientation,
                        adsk.core.Point3D.create(cx, cy + 2.5, 0),
                    )
                    dim_w.parameter.expression = str(params["width"])
                    dim_h = sketch.sketchDimensions.addDistanceDimension(
                        side_line.startSketchPoint,
                        side_line.endSketchPoint,
                        adsk.fusion.DimensionOrientations.VerticalDimensionOrientation,
                        adsk.core.Point3D.create(cx + 3.0, cy, 0),
                    )
                    dim_h.parameter.expression = str(params["height"])
            elif action == "sketch_circle":
                sketch = sketches.get(params.get("sketch"))
                if sketch:
                    cx = float(params.get("centre_x_mm", 0.0)) / 10.0
                    cy = float(params.get("centre_y_mm", 0.0)) / 10.0
                    circle = sketch.sketchCurves.sketchCircles.addByCenterRadius(
                        adsk.core.Point3D.create(cx, cy, 0), 1.0
                    )
                    dim_d = sketch.sketchDimensions.addDiameterDimension(
                        circle, adsk.core.Point3D.create(cx + 1.5, cy + 1.5, 0)
                    )
                    dim_d.parameter.expression = str(params["diameter"])
            elif action == "sketch_line_loop":
                sketch = sketches.get(params.get("sketch"))
                points = params.get("points", [])
                closed = bool(params.get("closed", True))
                if sketch and len(points) >= (3 if closed else 2):
                    lines_api = sketch.sketchCurves.sketchLines
                    pts_3d = [
                        adsk.core.Point3D.create(
                            float(p[0]) / 10.0,
                            float(p[1]) / 10.0,
                            float(p[2]) / 10.0 if len(p) >= 3 else 0.0,
                        )
                        for p in points
                    ]
                    first_line = lines_api.addByTwoPoints(pts_3d[0], pts_3d[1])
                    prev_end = first_line.endSketchPoint
                    for pt in pts_3d[2:]:
                        seg = lines_api.addByTwoPoints(prev_end, pt)
                        prev_end = seg.endSketchPoint
                    if closed:
                        lines_api.addByTwoPoints(prev_end, first_line.startSketchPoint)
            elif action == "sketch_spline":
                sketch = sketches.get(params.get("sketch"))
                points = params.get("points", [])
                if sketch and len(points) >= 2:
                    pts = adsk.core.ObjectCollection.create()
                    for p in points:
                        pts.add(
                            adsk.core.Point3D.create(
                                float(p[0]) / 10.0,
                                float(p[1]) / 10.0,
                                float(p[2]) / 10.0 if len(p) >= 3 else 0.0,
                            )
                        )
                    sp = sketch.sketchCurves.sketchFittedSplines.add(pts)
                    if bool(params.get("closed", False)) and hasattr(sp, "isClosed"):
                        sp.isClosed = True
            elif action == "sketch_point":
                sketch = sketches.get(params.get("sketch"))
                if sketch:
                    sketch.sketchPoints.add(
                        adsk.core.Point3D.create(
                            float(params.get("x_mm", 0.0)) / 10.0,
                            float(params.get("y_mm", 0.0)) / 10.0,
                            float(params.get("z_mm", 0.0) or 0.0) / 10.0,
                        )
                    )
            elif action == "include_3d_geometry":
                sketch = sketches.get(params.get("sketch"))
                if sketch and hasattr(sketch, "include"):
                    for tok in params.get("entity_tokens", []):
                        found = design.findEntityByToken(str(tok))
                        if found:
                            sketch.include(found[0])
            elif action == "loft_profiles":
                op_map = {{
                    "new_body": adsk.fusion.FeatureOperations.NewBodyFeatureOperation,
                    "join": adsk.fusion.FeatureOperations.JoinFeatureOperation,
                    "cut": adsk.fusion.FeatureOperations.CutFeatureOperation,
                    "intersect": adsk.fusion.FeatureOperations.IntersectFeatureOperation,
                }}
                op = op_map.get(str(params.get("operation", "new_body")).lower(), adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
                l_input = root.features.loftFeatures.createInput(op)
                l_input.isSolid = bool(params.get("is_solid", True))
                l_input.isClosed = bool(params.get("is_closed", False))
                l_input.isTangentEdgesMerged = bool(params.get("is_tangent_edges_merged", True))
                secs = []
                for spec in params.get("sketches", []):
                    sk_name = spec.get("sketch") if isinstance(spec, dict) else str(spec)
                    sk = sketches.get(sk_name)
                    if sk:
                        ent = sk.profiles.item(int(spec.get("profile_index", 0)) if isinstance(spec, dict) else 0) if sk.profiles.count > 0 else sk.sketchPoints.item(sk.sketchPoints.count - 1)
                        secs.append((l_input.loftSections.add(ent), spec if isinstance(spec, dict) else {{}}))
                def _set_cond(sec, cond, wt=None, ang=None):
                    c = str(cond or "").lower()
                    w = adsk.core.ValueInput.createByString(str(wt if wt not in (None, "") else "1.0"))
                    a = adsk.core.ValueInput.createByString(str(ang if ang not in (None, "") else "0 deg"))
                    if c == "free":
                        sec.setFreeEndCondition()
                    elif c == "direction":
                        sec.setDirectionEndCondition(a, w)
                    elif c == "tangent":
                        sec.setTangentEndCondition(w)
                    elif c in ("curvature", "smooth"):
                        sec.setSmoothEndCondition(w)
                    elif c == "sharp":
                        sec.setPointSharpEndCondition()
                    elif c == "point_tangent":
                        sec.setPointTangentEndCondition(w)
                if secs and not l_input.isClosed:
                    for sec, sp in secs:
                        if sp.get("end_condition"):
                            _set_cond(sec, sp["end_condition"], sp.get("weight"), sp.get("angle"))
                    if params.get("start_condition"):
                        _set_cond(secs[0][0], params["start_condition"], params.get("start_weight"), params.get("start_angle"))
                    if params.get("end_condition"):
                        _set_cond(secs[-1][0], params["end_condition"], params.get("end_weight"), params.get("end_angle"))
                def _sk_path(ref):
                    r_name = ref.get("sketch") if isinstance(ref, dict) else str(ref)
                    r_sk = sketches.get(r_name)
                    if not r_sk:
                        return None
                    col = adsk.core.ObjectCollection.create()
                    for ci in range(r_sk.sketchCurves.count):
                        col.add(r_sk.sketchCurves.item(ci))
                    return root.features.createPath(col, True) if col.count > 0 else None
                for rail in params.get("guide_rails", []) or []:
                    rp = _sk_path(rail)
                    if rp:
                        l_input.centerLineOrRails.addRail(rp)
                cl_ref = params.get("centreline") or params.get("centerline")
                if cl_ref:
                    cp = _sk_path(cl_ref)
                    if cp:
                        l_input.centerLineOrRails.addCenterLine(cp)
                last_feature = root.features.loftFeatures.add(l_input)
                last_feature.name = params.get("name", "PARMA_Loft")
            elif action == "extrude_profile":
                sketch = sketches.get(params.get("sketch"))
                profile_idx = int(params.get("profile_index", 0))
                if sketch and 0 <= profile_idx < sketch.profiles.count:
                    profile = sketch.profiles.item(profile_idx)
                    op_name = str(params.get("operation", "new_body")).lower()
                    op_map = {{
                        "new_body": adsk.fusion.FeatureOperations.NewBodyFeatureOperation,
                        "join": adsk.fusion.FeatureOperations.JoinFeatureOperation,
                        "cut": adsk.fusion.FeatureOperations.CutFeatureOperation,
                        "intersect": adsk.fusion.FeatureOperations.IntersectFeatureOperation,
                    }}
                    op = op_map.get(op_name, adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
                    ext_input = root.features.extrudeFeatures.createInput(profile, op)
                    dist_val = adsk.core.ValueInput.createByString(str(params["distance"]))
                    symmetric = bool(params.get("symmetric", False))
                    if symmetric and hasattr(ext_input, "setSymmetricExtent"):
                        ext_input.setSymmetricExtent(dist_val, True)
                    elif not symmetric and hasattr(ext_input, "setOneSideExtent"):
                        ext_input.setOneSideExtent(
                            adsk.fusion.DistanceExtentDefinition.create(dist_val),
                            adsk.fusion.ExtentDirections.PositiveExtentDirection,
                        )
                    else:
                        ext_input.setDistanceExtent(symmetric, dist_val)
                    ext = root.features.extrudeFeatures.add(ext_input)
                    ext.name = params.get("name", "PARMA_Extrude")
                    ext_def = adsk.fusion.DistanceExtentDefinition.cast(ext.extentOne)
                    if ext_def is not None:
                        ext_def.distance.expression = str(params["distance"])
                    last_feature = ext
            elif action == "fillet_edges" and last_feature is not None and hasattr(last_feature, "bodies"):
                edges = adsk.core.ObjectCollection.create()
                for b_idx in range(last_feature.bodies.count):
                    body = last_feature.bodies.item(b_idx)
                    for e_idx in range(body.edges.count):
                        edges.add(body.edges.item(e_idx))
                if edges.count > 0:
                    fillets = root.features.filletFeatures
                    f_input = fillets.createInput()
                    r_val = adsk.core.ValueInput.createByString(str(params["radius"]))
                    if hasattr(f_input, "edgeSetInputs"):
                        f_input.edgeSetInputs.addConstantRadiusEdgeSet(edges, r_val, True)
                    else:
                        f_input.addConstantRadiusEdgeSet(edges, r_val, True)
                    last_feature = fillets.add(f_input)
            elif action == "chamfer_edges" and last_feature is not None and hasattr(last_feature, "bodies"):
                edges = adsk.core.ObjectCollection.create()
                for b_idx in range(last_feature.bodies.count):
                    body = last_feature.bodies.item(b_idx)
                    for e_idx in range(body.edges.count):
                        edges.add(body.edges.item(e_idx))
                if edges.count > 0:
                    chamfers = root.features.chamferFeatures
                    c_input = chamfers.createInput2()
                    d_val = adsk.core.ValueInput.createByString(str(params["distance"]))
                    c_input.chamferEdgeSets.addEqualDistanceChamferEdgeSet(edges, d_val, True)
                    last_feature = chamfers.add(c_input)

        # 3. Group all newly created timeline features under one labelled group.
        end_index = design.timeline.markerPosition
        if end_index > start_index:
            group = design.timeline.timelineGroups.add(start_index, end_index - 1)
            group.name = "{clean_name}"

        ui.messageBox("PARMA standalone script completed: {clean_name}")
    except Exception:
        if ui:
            ui.messageBox("Script failed:\\n" + traceback.format_exc())
'''
    py_path.write_text(script_source, encoding="utf-8")

    return {
        "ok": True,
        "folder": str(script_folder),
        "script_path": str(py_path),
        "manifest_path": str(manifest_path),
        "message": f"Saved standalone Fusion script to {script_folder}",
    }
