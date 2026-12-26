"""Optional TemporaryBRepManager + customGraphicsGroups ghost preview.

Builds translucent preview geometry before the user commits a plan, and tracks
every created customGraphicsGroup so it is guaranteed to be deleted on Apply,
Cancel, Add-in stop, DocumentSaving, and DocumentClosing.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

try:
    import adsk.core  # type: ignore
    import adsk.fusion  # type: ignore
except ImportError:  # pragma: no cover - unit tests run outside Fusion
    adsk = None


PREVIEW_GROUP_PREFIX = "PARMA_PREVIEW_"


def _parse_mm_to_cm(expr: Any, param_map: Dict[str, float], fallback_mm: float = 20.0) -> float:
    """Best-effort numeric estimate in cm (Fusion internal unit) for ghost previews."""
    if isinstance(expr, (int, float)):
        return max(0.1, float(expr) / 10.0)
    text = str(expr or "").strip()
    if text in param_map:
        return max(0.1, param_map[text] / 10.0)
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    if match:
        val_mm = abs(float(match.group(0)))
        if "cm" in text.lower() and "mm" not in text.lower():
            return max(0.1, val_mm)
        return max(0.1, val_mm / 10.0)
    return max(0.1, fallback_mm / 10.0)


class PreviewManager:
    """Manages temporary ghost preview graphics with guaranteed cleanup."""

    def __init__(self) -> None:
        self._active_groups: List[Any] = []
        self._active_group_ids: List[str] = []

    @property
    def active_group_ids(self) -> List[str]:
        return list(self._active_group_ids)

    def show_plan_preview(self, design: Any, plan: Dict[str, Any]) -> Dict[str, Any]:
        """Render rough ghost geometry for a proposed plan using TemporaryBRepManager."""
        self.clear_previews(design)

        if design is None or adsk is None:
            return {"ok": False, "count": 0, "message": "Preview requires an active Fusion design."}

        root = getattr(design, "rootComponent", None)
        if root is None or not hasattr(root, "customGraphicsGroups"):
            return {"ok": False, "count": 0, "message": "Root component does not support custom graphics."}

        temp_mgr = adsk.fusion.TemporaryBRepManager.get()
        if temp_mgr is None:
            return {"ok": False, "count": 0, "message": "TemporaryBRepManager is unavailable."}

        # Build a rough lookup of proposed parameter numeric values in mm.
        param_mm: Dict[str, float] = {}
        for param in plan.get("parameters", []):
            name = str(param.get("name", ""))
            expr = str(param.get("expression", ""))
            match = re.search(r"-?\d+(?:\.\d+)?", expr)
            if name and match:
                param_mm[name] = abs(float(match.group(0)))

        # Estimate rough bounding box or cylinder from sketch + extrude steps.
        width_cm = 4.0
        height_cm = 4.0
        depth_cm = 1.0
        is_cylinder = False
        diameter_cm = 4.0

        for step in plan.get("steps", []):
            action = step.get("action", "")
            params = step.get("params", {})
            if action == "sketch_rectangle_centred":
                width_cm = _parse_mm_to_cm(params.get("width"), param_mm, 40.0)
                height_cm = _parse_mm_to_cm(params.get("height"), param_mm, 40.0)
                is_cylinder = False
            elif action == "sketch_circle":
                diameter_cm = _parse_mm_to_cm(params.get("diameter"), param_mm, 40.0)
                is_cylinder = True
            elif action == "extrude_profile":
                depth_cm = _parse_mm_to_cm(params.get("distance"), param_mm, 10.0)

        group = root.customGraphicsGroups.add()
        group_id = f"{PREVIEW_GROUP_PREFIX}{len(self._active_group_ids) + 1}"
        try:
            group.id = group_id
        except Exception:
            pass

        if is_cylinder:
            p1 = adsk.core.Point3D.create(0.0, 0.0, 0.0)
            p2 = adsk.core.Point3D.create(0.0, 0.0, depth_cm)
            temp_body = temp_mgr.createCylinderOrCone(p1, diameter_cm / 2.0, p2, diameter_cm / 2.0)
        else:
            centre = adsk.core.Point3D.create(0.0, 0.0, depth_cm / 2.0)
            x_dir = adsk.core.Vector3D.create(1.0, 0.0, 0.0)
            y_dir = adsk.core.Vector3D.create(0.0, 1.0, 0.0)
            box = adsk.core.OrientedBoundingBox3D.create(centre, x_dir, y_dir, width_cm, height_cm, depth_cm)
            temp_body = temp_mgr.createBox(box)

        cg_body = group.addBRepBody(temp_body)
        if cg_body is not None:
            colour = adsk.core.Color.create(45, 165, 245, 110)
            cg_body.color = adsk.fusion.CustomGraphicsSolidColorEffect.create(colour)

        self._active_groups.append(group)
        self._active_group_ids.append(group_id)
        return {
            "ok": True,
            "count": 1,
            "group_id": group_id,
            "message": "Ghost preview rendered. It will be cleared automatically before saving or applying.",
        }

    def clear_previews(self, design: Optional[Any] = None) -> int:
        """Delete all tracked preview graphics groups so none are saved into .f3d files."""
        removed = 0
        for group in list(self._active_groups):
            try:
                if getattr(group, "isValid", True):
                    group.deleteMe()
                    removed += 1
            except Exception:
                pass
        self._active_groups.clear()
        self._active_group_ids.clear()

        # Defensive sweep of root component graphics groups matching our prefix.
        if design is not None:
            root = getattr(design, "rootComponent", None)
            groups = getattr(root, "customGraphicsGroups", None) if root is not None else None
            if groups is not None:
                for idx in range(getattr(groups, "count", 0) - 1, -1, -1):
                    try:
                        grp = groups.item(idx)
                        gid = str(getattr(grp, "id", "") or "")
                        if gid.startswith(PREVIEW_GROUP_PREFIX):
                            grp.deleteMe()
                            removed += 1
                    except Exception:
                        pass
        return removed
