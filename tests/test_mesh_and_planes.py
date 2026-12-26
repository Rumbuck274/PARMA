"""Unit tests for all 8 Fusion construction plane types and pure-stdlib STL/OBJ mesh analysis."""

from __future__ import annotations

import math
import struct
import tempfile
import types
import unittest
from pathlib import Path

from PARMA.core.builder import ParametricBuilder
from PARMA.core.mesh_analyzer import (
    analyze_fusion_mesh_body,
    analyze_mesh_file,
    build_mesh_rebuild_prompt,
)
from PARMA.core.plan_schema import validate_plan
from tests.test_builder_mocks import _FakeCollection, _build_mock_adsk, _build_mock_design


def _make_box_triangles(sx: float, sy: float, sz: float):
    """Build 12 outward-facing triangles for an axis-aligned box [0..sx] x [0..sy] x [0..sz]."""
    p000 = (0.0, 0.0, 0.0)
    p100 = (sx, 0.0, 0.0)
    p110 = (sx, sy, 0.0)
    p010 = (0.0, sy, 0.0)
    p001 = (0.0, 0.0, sz)
    p101 = (sx, 0.0, sz)
    p111 = (sx, sy, sz)
    p011 = (0.0, sy, sz)
    return [
        # Bottom (-Z)
        (p000, p010, p110),
        (p000, p110, p100),
        # Top (+Z)
        (p001, p101, p111),
        (p001, p111, p011),
        # Front (-Y)
        (p000, p100, p101),
        (p000, p101, p001),
        # Back (+Y)
        (p010, p011, p111),
        (p010, p111, p110),
        # Left (-X)
        (p000, p001, p011),
        (p000, p011, p010),
        # Right (+X)
        (p100, p110, p111),
        (p100, p111, p101),
    ]


def _write_binary_stl(path: Path, triangles) -> None:
    buf = bytearray(b"PARMA_TEST_BINARY_STL".ljust(80, b" "))
    buf.extend(struct.pack("<I", len(triangles)))
    for v1, v2, v3 in triangles:
        buf.extend(struct.pack("<12fH", 0.0, 0.0, 0.0, *v1, *v2, *v3, 0))
    path.write_bytes(bytes(buf))


def _write_ascii_stl(path: Path, triangles) -> None:
    lines = ["solid test_box"]
    for v1, v2, v3 in triangles:
        lines.append("  facet normal 0 0 0")
        lines.append("    outer loop")
        lines.append(f"      vertex {v1[0]} {v1[1]} {v1[2]}")
        lines.append(f"      vertex {v2[0]} {v2[1]} {v2[2]}")
        lines.append(f"      vertex {v3[0]} {v3[1]} {v3[2]}")
        lines.append("    endloop")
        lines.append("  endfacet")
    lines.append("endsolid test_box")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _make_cylinder_triangles(cx: float, cy: float, radius: float, height: float, segments: int = 32):
    """Generate a watertight triangulated cylinder along Z for cylindrical feature detection tests."""
    tris = []
    bottom_c = (cx, cy, 0.0)
    top_c = (cx, cy, height)
    for i in range(segments):
        a0 = 2.0 * math.pi * i / segments
        a1 = 2.0 * math.pi * ((i + 1) % segments) / segments
        b0 = (cx + radius * math.cos(a0), cy + radius * math.sin(a0), 0.0)
        b1 = (cx + radius * math.cos(a1), cy + radius * math.sin(a1), 0.0)
        t0 = (cx + radius * math.cos(a0), cy + radius * math.sin(a0), height)
        t1 = (cx + radius * math.cos(a1), cy + radius * math.sin(a1), height)
        # Side wall (outward normals)
        tris.append((b0, b1, t1))
        tris.append((b0, t1, t0))
        # Top cap (+Z)
        tris.append((top_c, t0, t1))
        # Bottom cap (-Z)
        tris.append((bottom_c, b1, b0))
    return tris


class TestConstructionPlanes(unittest.TestCase):
    def test_all_eight_construction_plane_types_and_sketch_on_offset_plane(self) -> None:
        adsk_mod = _build_mock_adsk()
        adsk_mod.core.ValueInput.createByReal = lambda r: types.SimpleNamespace(value=r, expression=str(r))
        design = _build_mock_design(design_type=1)

        recorded_calls = []
        created_planes = _FakeCollection()

        def _create_plane_input():
            inp = types.SimpleNamespace()
            inp.setByOffset = lambda base, dist: recorded_calls.append(("offset", base, dist.expression))
            inp.setByAngle = lambda lin, ang, ref: recorded_calls.append(("angle", lin, ang.expression, ref))
            inp.setByTangent = lambda face, ang, ref: recorded_calls.append(("tangent", face, ang.expression, ref))
            inp.setByTwoPlanes = lambda p1, p2: recorded_calls.append(("midplane", p1, p2))
            inp.setByTwoEdges = lambda e1, e2: recorded_calls.append(("two_edges", e1, e2))
            inp.setByThreePoints = lambda p1, p2, p3: recorded_calls.append(("three_points", p1, p2, p3))
            inp.setByTangentAtPoint = lambda face, pt: recorded_calls.append(("tangent_at_point", face, pt))
            inp.setByDistanceOnPath = lambda path, dist: recorded_calls.append(("along_path", path, dist.expression))
            return inp

        def _add_plane(inp):
            pl = types.SimpleNamespace(name="Plane", healthState=0, errorOrWarningMessage="")
            created_planes.add(pl)
            design.timeline.advance()
            return pl

        def _create_point_input():
            inp = types.SimpleNamespace(pt=None)
            inp.setByPoint = lambda p: setattr(inp, "pt", p)
            return inp

        design.rootComponent.constructionPlanes = types.SimpleNamespace(
            createInput=_create_plane_input,
            add=_add_plane,
            itemByName=created_planes.itemByName,
        )
        design.rootComponent.constructionPoints = types.SimpleNamespace(
            createInput=_create_point_input,
            add=lambda inp: types.SimpleNamespace(kind="ConstructionPoint", pt=inp.pt),
            itemByName=lambda name: None,
        )
        design.rootComponent.xConstructionAxis = "X_AXIS"
        design.rootComponent.yConstructionAxis = "Y_AXIS"
        design.rootComponent.zConstructionAxis = "Z_AXIS"
        design.rootComponent.originConstructionPoint = "ORIGIN_PT"
        design.findEntityByToken = lambda tok: [f"ENTITY_{tok}"]

        plan = {
            "title": "All 8 Construction Planes",
            "summary": "Tests all 8 Autodesk Fusion construction plane types.",
            "parameters": [
                {"name": "step_z", "expression": "25 mm", "unit": "mm", "comment": "Upper shelf height"},
                {"name": "tilt_deg", "expression": "30 deg", "unit": "deg", "comment": "Plane tilt angle"},
            ],
            "steps": [
                {
                    "id": "p1",
                    "action": "create_offset_plane",
                    "label": "Offset Plane at step_z",
                    "explanation": "Step a sketch plane off XY by step_z for the upper shelf.",
                    "params": {"name": "Top_Offset", "plane": "XY", "offset": "step_z"},
                },
                {
                    "id": "p2",
                    "action": "create_plane_at_angle",
                    "label": "Plane at Angle around X axis",
                    "params": {"name": "Angled_Plane", "linear_entity": "X", "angle": "tilt_deg", "reference_plane": "XY"},
                },
                {
                    "id": "p3",
                    "action": "create_tangent_plane",
                    "label": "Tangent Plane on cylinder",
                    "params": {"name": "Cyl_Tangent", "tangent_face": "tok_cyl_face", "angle": "0 deg", "reference_plane": "XZ"},
                },
                {
                    "id": "p4",
                    "action": "create_midplane",
                    "label": "Midplane between XY and Top_Offset",
                    "params": {"name": "Center_Midplane", "plane_one": "XY", "plane_two": "Top_Offset"},
                },
                {
                    "id": "p5",
                    "action": "create_plane_through_two_edges",
                    "label": "Plane Through Two Edges",
                    "params": {"name": "Two_Edge_Plane", "edge_one": "X", "edge_two": "Y"},
                },
                {
                    "id": "p6",
                    "action": "create_plane_through_three_points",
                    "label": "Plane Through Three Points",
                    "params": {
                        "name": "Tri_Plane",
                        "point_one": "ORIGIN",
                        "point_two": [50, 0, 0],
                        "point_three": [0, 50, 20],
                    },
                },
                {
                    "id": "p7",
                    "action": "create_tangent_plane_at_point",
                    "label": "Tangent Plane at Point",
                    "params": {"name": "Tan_Pt_Plane", "tangent_face": "tok_cyl_face", "point": "tok_vertex"},
                },
                {
                    "id": "p8",
                    "action": "create_plane_along_path",
                    "label": "Plane Along Path at midpoint",
                    "params": {"name": "Path_Mid_Plane", "path": "tok_spline", "distance": 0.5},
                },
                {
                    "id": "s1",
                    "action": "create_sketch",
                    "label": "Sketch on Top_Offset plane",
                    "explanation": "Reference the named Offset Plane created in step 1.",
                    "params": {"name": "Upper_Sketch", "plane": "Top_Offset"},
                },
            ],
        }

        cleaned = validate_plan(plan)
        self.assertEqual(cleaned["steps"][0]["explanation"], "Step a sketch plane off XY by step_z for the upper shelf.")

        builder = ParametricBuilder(adsk_override=adsk_mod)
        builder.load_plan(plan)
        outcome = builder.apply_all(design)
        self.assertTrue(outcome["ok"], outcome.get("message"))
        self.assertTrue(outcome["done"])

        call_kinds = [c[0] for c in recorded_calls]
        self.assertEqual(
            call_kinds,
            ["offset", "angle", "tangent", "midplane", "two_edges", "three_points", "tangent_at_point", "along_path"],
        )
        # Verify midplane resolved the previously created Top_Offset plane object.
        self.assertIs(recorded_calls[3][2], created_planes.item(0))


class TestMeshAnalyzer(unittest.TestCase):
    def test_binary_stl_box_measurements_and_planes(self) -> None:
        tris = _make_box_triangles(60.0, 40.0, 20.0)
        with tempfile.TemporaryDirectory() as tmp:
            stl_path = Path(tmp) / "bracket.stl"
            _write_binary_stl(stl_path, tris)
            res = analyze_mesh_file(str(stl_path), source_unit="mm")

        self.assertTrue(res["ok"])
        self.assertEqual(res["format"], "binary_stl")
        self.assertEqual(res["triangle_count"], 12)
        self.assertTrue(res["is_watertight"])
        self.assertEqual(res["bounding_box_mm"]["size_x_mm"], 60.0)
        self.assertEqual(res["bounding_box_mm"]["size_y_mm"], 40.0)
        self.assertEqual(res["bounding_box_mm"]["size_z_mm"], 20.0)
        self.assertAlmostEqual(res["volume_mm3"], 48000.0, places=1)
        self.assertAlmostEqual(res["surface_area_mm2"], 8800.0, places=1)
        self.assertGreaterEqual(len(res["dominant_planes"]), 6)

        prompt = build_mesh_rebuild_prompt(res, user_notes="Add M5 holes")
        self.assertIn("bracket.stl", prompt)
        self.assertIn("Add M5 holes", prompt)

    def test_ascii_stl_inch_conversion_and_obj_quad_triangulation(self) -> None:
        # 2 in x 1 in x 0.5 in box => 50.8 mm x 25.4 mm x 12.7 mm
        tris = _make_box_triangles(2.0, 1.0, 0.5)
        with tempfile.TemporaryDirectory() as tmp:
            ascii_path = Path(tmp) / "imperial.stl"
            _write_ascii_stl(ascii_path, tris)
            res_stl = analyze_mesh_file(str(ascii_path), source_unit="in")

            # Simple OBJ cube using quad faces (4 vertices per face).
            obj_path = Path(tmp) / "quad_cube.obj"
            obj_path.write_text(
                "v 0 0 0\nv 10 0 0\nv 10 10 0\nv 0 10 0\n"
                "v 0 0 10\nv 10 0 10\nv 10 10 10\nv 0 10 10\n"
                "f 1 4 3 2\nf 5 6 7 8\nf 1 2 6 5\nf 3 4 8 7\nf 1 5 8 4\nf 2 3 7 6\n",
                encoding="utf-8",
            )
            res_obj = analyze_mesh_file(str(obj_path), source_unit="mm")

        self.assertTrue(res_stl["ok"])
        self.assertEqual(res_stl["format"], "ascii_stl")
        self.assertAlmostEqual(res_stl["bounding_box_mm"]["size_x_mm"], 50.8, places=1)
        self.assertAlmostEqual(res_stl["bounding_box_mm"]["size_z_mm"], 12.7, places=1)

        self.assertTrue(res_obj["ok"])
        self.assertEqual(res_obj["format"], "obj")
        self.assertEqual(res_obj["triangle_count"], 12)
        self.assertTrue(res_obj["is_watertight"])
        self.assertAlmostEqual(res_obj["volume_mm3"], 1000.0, places=1)

    def test_cylinder_mesh_detects_diameter_and_fusion_mesh_body(self) -> None:
        # Cylinder of radius 15 mm (diameter 30 mm) centred at (10, -5), height 40 mm.
        tris = _make_cylinder_triangles(10.0, -5.0, 15.0, 40.0, segments=36)
        with tempfile.TemporaryDirectory() as tmp:
            stl_path = Path(tmp) / "boss.stl"
            _write_binary_stl(stl_path, tris)
            res = analyze_mesh_file(str(stl_path), source_unit="mm")

        self.assertTrue(res["ok"])
        self.assertTrue(res["is_watertight"])
        self.assertGreaterEqual(len(res["cylindrical_features"]), 1)
        cyl = res["cylindrical_features"][0]
        self.assertEqual(cyl["kind"], "cylinder_or_boss")
        self.assertAlmostEqual(cyl["diameter_mm"], 30.0, delta=0.5)
        self.assertAlmostEqual(cyl["centre_x_mm"], 10.0, delta=0.5)
        self.assertAlmostEqual(cyl["centre_y_mm"], -5.0, delta=0.5)

        # Also verify Fusion MeshBody cm->mm extraction.
        fake_mesh_body = types.SimpleNamespace(
            name="Imported_Mesh",
            mesh=types.SimpleNamespace(
                nodeCoordinatesAsDouble=[0.0, 0.0, 0.0, 2.0, 0.0, 0.0, 0.0, 3.0, 0.0],
                nodeIndices=[0, 1, 2],
            ),
        )
        res_fusion = analyze_fusion_mesh_body(fake_mesh_body)
        self.assertTrue(res_fusion["ok"])
        self.assertEqual(res_fusion["bounding_box_mm"]["size_x_mm"], 20.0)
        self.assertEqual(res_fusion["bounding_box_mm"]["size_y_mm"], 30.0)


if __name__ == "__main__":
    unittest.main()
