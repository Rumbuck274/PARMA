"""Intelligent 'Split to Printer' analyser for 3D printer beds, materials, joinery, and mating labels.

Instead of blindly chopping a model along an arbitrary bounding-box grid, this
module reads the active Fusion model's exact metric body dimensions, pairs them
with the user's 3D printer build volume and filament/resin material properties,
and produces a structured engineering brief so the AI splits the part along
sensible feature lines with material-tuned joinery (tabs/slots, dovetails, pins)
and matching assembly labels (A1 <-> A1, A2 <-> A2, ...).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

# Curated common 3D printer build volumes in metric millimetres (X, Y, Z).
PRINTER_PROFILES: Dict[str, Dict[str, Any]] = {
    "bambu_a1_mini": {"name": "Bambu Lab A1 Mini", "bed_x_mm": 180.0, "bed_y_mm": 180.0, "bed_z_mm": 180.0, "type": "FDM"},
    "bambu_x1c_p1s_a1": {"name": "Bambu Lab X1C / P1S / A1", "bed_x_mm": 256.0, "bed_y_mm": 256.0, "bed_z_mm": 256.0, "type": "FDM"},
    "prusa_mk4": {"name": "Prusa MK4 / MK4S", "bed_x_mm": 250.0, "bed_y_mm": 210.0, "bed_z_mm": 220.0, "type": "FDM"},
    "prusa_mini": {"name": "Prusa MINI+", "bed_x_mm": 180.0, "bed_y_mm": 180.0, "bed_z_mm": 180.0, "type": "FDM"},
    "prusa_xl": {"name": "Prusa XL", "bed_x_mm": 360.0, "bed_y_mm": 360.0, "bed_z_mm": 360.0, "type": "FDM"},
    "creality_ender3_k1": {"name": "Creality Ender-3 / K1", "bed_x_mm": 220.0, "bed_y_mm": 220.0, "bed_z_mm": 250.0, "type": "FDM"},
    "voron_24_300": {"name": "Voron 2.4 (300 mm)", "bed_x_mm": 300.0, "bed_y_mm": 300.0, "bed_z_mm": 280.0, "type": "FDM"},
    "voron_24_350": {"name": "Voron 2.4 (350 mm)", "bed_x_mm": 350.0, "bed_y_mm": 350.0, "bed_z_mm": 330.0, "type": "FDM"},
    "elegoo_neptune4_plus": {"name": "Elegoo Neptune 4 Plus", "bed_x_mm": 320.0, "bed_y_mm": 320.0, "bed_z_mm": 385.0, "type": "FDM"},
    "resin_medium_sla": {"name": "Resin MSLA (e.g. Saturn 4 / M5s)", "bed_x_mm": 218.0, "bed_y_mm": 122.0, "bed_z_mm": 220.0, "type": "Resin"},
    "custom": {"name": "Custom Printer Bed", "bed_x_mm": 220.0, "bed_y_mm": 220.0, "bed_z_mm": 250.0, "type": "FDM"},
}

# Material-specific clearances, minimum tab thicknesses, and joinery recommendations.
MATERIAL_PROFILES: Dict[str, Dict[str, Any]] = {
    "PLA": {
        "name": "PLA",
        "joint_clearance_mm": 0.20,
        "min_tab_thickness_mm": 2.4,
        "min_wall_mm": 1.6,
        "shrinkage_percent": 0.2,
        "recommended_joinery": "Interlocking slots & tabs, dovetails, or alignment pins + CA superglue.",
        "notes": "Rigid and dimensionally accurate; avoid thin high-deflection snap clips that can snap brittlely.",
    },
    "PETG": {
        "name": "PETG",
        "joint_clearance_mm": 0.25,
        "min_tab_thickness_mm": 2.4,
        "min_wall_mm": 1.6,
        "shrinkage_percent": 0.3,
        "recommended_joinery": "Snap-fit tabs & slots, stepped lap joints, or alignment pins + epoxy.",
        "notes": "More flexible than PLA (great for click-together snap tabs), needs slightly wider clearance for stringing.",
    },
    "ABS_ASA": {
        "name": "ABS / ASA",
        "joint_clearance_mm": 0.25,
        "min_tab_thickness_mm": 2.6,
        "min_wall_mm": 2.0,
        "shrinkage_percent": 0.6,
        "recommended_joinery": "Stepped lap joints, dovetails, or alignment pins (supports acetone/slurry welding).",
        "notes": "Higher thermal shrinkage; place splits along flat structural steps to minimise warping along seams.",
    },
    "TPU": {
        "name": "TPU (Flexible)",
        "joint_clearance_mm": 0.35,
        "min_tab_thickness_mm": 3.5,
        "min_wall_mm": 2.4,
        "shrinkage_percent": 0.3,
        "recommended_joinery": "Wide interlocking dovetails or bolted flanges (avoid rigid snap tabs).",
        "notes": "Flexible elastomer; thin tabs pull out easily, so use deep mechanical interlocks.",
    },
    "NYLON_CF": {
        "name": "Nylon / PA-CF",
        "joint_clearance_mm": 0.25,
        "min_tab_thickness_mm": 2.8,
        "min_wall_mm": 2.0,
        "shrinkage_percent": 0.8,
        "recommended_joinery": "Bolted flanges (ISO M3/M4/M5), heat-set inserts, or thick stepped lap joints.",
        "notes": "High structural strength; adhesive bonding is weaker on Nylon, so prefer mechanical interlocks or bolts.",
    },
    "RESIN": {
        "name": "Resin (SLA / MSLA)",
        "joint_clearance_mm": 0.15,
        "min_tab_thickness_mm": 2.5,
        "min_wall_mm": 2.0,
        "shrinkage_percent": 0.4,
        "recommended_joinery": "Precision alignment pins/sockets + keyed stepped seams (avoid flexing snap clips).",
        "notes": "Very crisp detail for A1/A2 labels and tight joints, but standard resins are brittle under flex.",
    },
}


def list_printer_and_material_options() -> Dict[str, Any]:
    """Return printer and material catalogues for populating the Split-to-Printer UI dialog."""
    return {
        "printers": [{"id": pid, **pdata} for pid, pdata in PRINTER_PROFILES.items()],
        "materials": [{"id": mid, **mdata} for mid, mdata in MATERIAL_PROFILES.items()],
    }


def measure_design_bodies_mm(design: Any) -> List[Dict[str, Any]]:
    """Measure every solid BRepBody bounding box in the active Fusion design (converted cm -> mm)."""
    if design is None:
        return []
    root = getattr(design, "rootComponent", None)
    if root is None:
        return []
    bodies = getattr(root, "bRepBodies", None)
    if bodies is None:
        return []

    measured: List[Dict[str, Any]] = []
    for idx in range(getattr(bodies, "count", 0)):
        body = bodies.item(idx)
        bbox = getattr(body, "boundingBox", None)
        if bbox is None:
            continue
        pmin = getattr(bbox, "minPoint", None)
        pmax = getattr(bbox, "maxPoint", None)
        if pmin is None or pmax is None:
            continue
        # Fusion boundingBox coordinates are always centimetres; multiply by 10.0 for mm.
        min_x, min_y, min_z = float(pmin.x) * 10.0, float(pmin.y) * 10.0, float(pmin.z) * 10.0
        max_x, max_y, max_z = float(pmax.x) * 10.0, float(pmax.y) * 10.0, float(pmax.z) * 10.0
        measured.append(
            {
                "name": getattr(body, "name", f"Body_{idx + 1}"),
                "entity_token": getattr(body, "entityToken", ""),
                "min_mm": [round(min_x, 2), round(min_y, 2), round(min_z, 2)],
                "max_mm": [round(max_x, 2), round(max_y, 2), round(max_z, 2)],
                "size_x_mm": round(max_x - min_x, 2),
                "size_y_mm": round(max_y - min_y, 2),
                "size_z_mm": round(max_z - min_z, 2),
            }
        )
    return measured


def assess_model_for_printer_split(
    design: Any,
    printer_id: str = "bambu_x1c_p1s_a1",
    material_id: str = "PLA",
    custom_bed_mm: Optional[Dict[str, float]] = None,
    bed_margin_mm: float = 10.0,
    joinery_style: str = "auto",
    label_faces: bool = True,
    mesh_analysis: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compare active model/mesh bounds against printer build volume and material rules."""
    printer = dict(PRINTER_PROFILES.get(printer_id, PRINTER_PROFILES["custom"]))
    if printer_id == "custom" or custom_bed_mm:
        cb = custom_bed_mm or {}
        if cb.get("x"):
            printer["bed_x_mm"] = max(50.0, float(cb["x"]))
        if cb.get("y"):
            printer["bed_y_mm"] = max(50.0, float(cb["y"]))
        if cb.get("z"):
            printer["bed_z_mm"] = max(50.0, float(cb["z"]))

    material = dict(MATERIAL_PROFILES.get(material_id, MATERIAL_PROFILES["PLA"]))
    margin = max(0.0, float(bed_margin_mm))
    usable_x = max(20.0, printer["bed_x_mm"] - margin)
    usable_y = max(20.0, printer["bed_y_mm"] - margin)
    usable_z = max(20.0, printer["bed_z_mm"] - margin)

    bodies = measure_design_bodies_mm(design)
    # Fall back to an attached external mesh analysis if no solid body is open yet.
    if not bodies and isinstance(mesh_analysis, dict) and mesh_analysis.get("bounding_box_mm"):
        mb = mesh_analysis["bounding_box_mm"]
        bodies = [
            {
                "name": mesh_analysis.get("source_name", "External_Mesh"),
                "entity_token": "",
                "min_mm": mb.get("min", [0, 0, 0]),
                "max_mm": mb.get("max", [0, 0, 0]),
                "size_x_mm": float(mb.get("size_x_mm", 0.0)),
                "size_y_mm": float(mb.get("size_y_mm", 0.0)),
                "size_z_mm": float(mb.get("size_z_mm", 0.0)),
            }
        ]

    if not bodies:
        return {
            "ok": False,
            "message": "No solid bodies (or analysed mesh) found to assess for printer splitting.",
        }

    # Compute overall assembly bounding box across all measured bodies.
    overall_min_x = min(b["min_mm"][0] for b in bodies)
    overall_min_y = min(b["min_mm"][1] for b in bodies)
    overall_min_z = min(b["min_mm"][2] for b in bodies)
    overall_max_x = max(b["max_mm"][0] for b in bodies)
    overall_max_y = max(b["max_mm"][1] for b in bodies)
    overall_max_z = max(b["max_mm"][2] for b in bodies)

    span_x = round(overall_max_x - overall_min_x, 2)
    span_y = round(overall_max_y - overall_min_y, 2)
    span_z = round(overall_max_z - overall_min_z, 2)

    # Check if the part fits in any 90-degree XY bed rotation before recommending splits.
    fits_normal = span_x <= usable_x and span_y <= usable_y and span_z <= usable_z
    fits_rotated = span_y <= usable_x and span_x <= usable_y and span_z <= usable_z
    fits_without_split = fits_normal or fits_rotated

    # Minimum segment count along each axis (upper bound guidance — AI chooses actual feature-aligned seams).
    splits_x = max(1, int(math.ceil(span_x / usable_x))) if span_x > usable_x else 1
    splits_y = max(1, int(math.ceil(span_y / usable_y))) if span_y > usable_y else 1
    splits_z = max(1, int(math.ceil(span_z / usable_z))) if span_z > usable_z else 1

    # Estimate minimum seam count and generate mating label pairs (A1/A1, A2/A2, ...).
    total_seams = (splits_x - 1) + (splits_y - 1) + (splits_z - 1)
    seam_labels = [f"A{i + 1}" for i in range(max(1, total_seams))]

    return {
        "ok": True,
        "printer": printer,
        "usable_bed_mm": {"x": round(usable_x, 1), "y": round(usable_y, 1), "z": round(usable_z, 1)},
        "bed_margin_mm": margin,
        "material": material,
        "joinery_style": joinery_style,
        "label_faces": bool(label_faces),
        "bodies": bodies,
        "overall_size_mm": {"x": span_x, "y": span_y, "z": span_z},
        "fits_without_split": fits_without_split,
        "min_segments_per_axis": {"x": splits_x, "y": splits_y, "z": splits_z},
        "suggested_mating_labels": seam_labels,
        "message": (
            f"Model ({span_x} x {span_y} x {span_z} mm) fits on {printer['name']} without splitting."
            if fits_without_split
            else (
                f"Model ({span_x} x {span_y} x {span_z} mm) exceeds {printer['name']} usable bed "
                f"({round(usable_x, 0)} x {round(usable_y, 0)} x {round(usable_z, 0)} mm) — "
                f"recommended minimum segments: {splits_x}x{splits_y}x{splits_z} for {material['name']}."
            )
        ),
    }


def build_split_to_printer_prompt(assessment: Dict[str, Any], user_notes: str = "") -> str:
    """Build a detailed CAD engineering prompt for sensible, feature-aligned printer splitting."""
    printer = assessment["printer"]
    usable = assessment["usable_bed_mm"]
    mat = assessment["material"]
    size = assessment["overall_size_mm"]
    joinery = assessment.get("joinery_style", "auto")
    label_faces = bool(assessment.get("label_faces", True))
    labels = ", ".join(assessment.get("suggested_mating_labels", ["A1"]))
    notes_clause = f"\nUser preferences: {user_notes.strip()}" if user_notes.strip() else ""

    label_instruction = (
        f"- MATING FACE LABELS: Where geometry allows (prefer interior/hidden mating faces near the seam), "
        f"use `sketch_text` + a shallow 0.4 mm `extrude_profile` (operation: 'cut') to label every mating pair "
        f"matching `{labels}` (e.g., face A1 joins to A1, face A2 joins to A2) so assembly is unmistakable.\n"
        if label_faces
        else "- Skip engraved mating labels as requested.\n"
    )

    return (
        f"Plan a sensible 'Split to Printer' workflow for this model ({size['x']} x {size['y']} x {size['z']} mm) "
        f"to print on a **{printer['name']}** (usable bed: {usable['x']} x {usable['y']} x {usable['z']} mm) "
        f"using **{mat['name']}**.\n\n"
        "CRITICAL ENGINEERING RULES:\n"
        "- DO NOT blindly chop the model along an arbitrary bounding-box grid just to maximise bed fill!\n"
        "- Analyse the model's actual features, steps, ribs, holes, and visual lines, and place construction planes "
        "(`create_offset_plane`, `create_midplane`, or `create_plane_at_angle`) along SENSIBLE feature lines where "
        "seams will blend in visually, avoid cutting through mounting holes, and resist shear along glue lines.\n"
        "- Use `split_body` on those sensible planes so each resulting part fits comfortably on the printer bed.\n"
        f"- Define a named User Parameter `joint_clearance` = `{mat['joint_clearance_mm']} mm` "
        f"(tuned for {mat['name']}; min tab thickness {mat['min_tab_thickness_mm']} mm).\n"
        f"- Add interlocking click-together / self-aligning joining features (joinery preference: `{joinery}`; "
        f"material guidance: {mat['recommended_joinery']}) such as tabs & matching clearance slots, dovetails, "
        "or alignment pins & sockets across every split seam so the pieces lock together accurately.\n"
        f"{label_instruction}"
        "- Include a brief teaching `explanation` on each step explaining WHY each split plane and joint was placed there."
        f"{notes_clause}"
    )
