"""Unit tests for advanced CAD features, Guided Mode menu hints, and Split-to-Printer."""

from __future__ import annotations

import types
import unittest

from PARMA.core.builder import ParametricBuilder
from PARMA.core.plan_schema import FUSION_MENU_HINTS, validate_plan
from PARMA.core.printer_splitter import (
    assess_model_for_printer_split,
    build_split_to_printer_prompt,
    list_printer_and_material_options,
)
from tests.test_builder_mocks import _FakeCollection, _build_mock_adsk, _build_mock_design


class TestAdvancedCadActions(unittest.TestCase):
    def test_fusion_menu_hints_attached_and_all_advanced_actions_execute(self) -> None:
        adsk_mod = _build_mock_adsk()
        adsk_mod.core.Matrix3D = types.SimpleNamespace(create=lambda: "MAT3D")
        adsk_mod.fusion.PatternDistanceType = types.SimpleNamespace(SpacingPatternDistanceType=1)

        design = _build_mock_design(design_type=1)
        recorded = []

        # Enhance mock sketch with arcs, texts, project, and curves collection.
        orig_add_sketch = design.rootComponent.sketches.add

        def _enhanced_add_sketch(plane):
            sk = orig_add_sketch(plane)
            sk.sketchCurves.sketchArcs = types.SimpleNamespace(
                addByCenterStartSweep=lambda c, s, sw: types.SimpleNamespace(
                    startSketchPoint=object(), endSketchPoint=object()
                )
            )
            sk.sketchCurves.count = 1
            sk.sketchCurves.item = lambda i: "CURVE_0"
            sk.sketchTexts = types.SimpleNamespace(
                createInput2=lambda txt, h: types.SimpleNamespace(
                    text=txt, height=h, setAsMultiLine=lambda *a: None
                ),
                add=lambda inp: recorded.append(("sketch_text", inp.text)),
            )
            sk.project = lambda ent: recorded.append(("project", ent))
            return sk

        design.rootComponent.sketches.add = _enhanced_add_sketch

        # Add mock occurrences, axes, planes, and all new feature collections.
        design.rootComponent.occurrences = types.SimpleNamespace(
            addNewComponent=lambda mat: types.SimpleNamespace(
                component=types.SimpleNamespace(name="Comp")
            )
        )
        design.rootComponent.xConstructionAxis = "X_AXIS"
        design.rootComponent.yConstructionAxis = "Y_AXIS"
        design.rootComponent.zConstructionAxis = "Z_AXIS"
        design.rootComponent.bRepBodies = _FakeCollection([types.SimpleNamespace(name="Body1", edges=_FakeCollection())])
        design.findEntityByToken = lambda tok: [f"ENT_{tok}"]

        def _feat(label):
            f = types.SimpleNamespace(
                name=label,
                healthState=0,
                errorOrWarningMessage="",
                bodies=_FakeCollection([types.SimpleNamespace(name="B1", edges=_FakeCollection())]),
            )
            design.timeline.advance()
            return f

        feats = design.rootComponent.features
        feats.createPath = lambda curves: "PATH"
        feats.revolveFeatures = types.SimpleNamespace(
            createInput=lambda p, ax, op: types.SimpleNamespace(
                setAngleExtent=lambda sym, val: recorded.append(("revolve", val.expression))
            ),
            add=lambda inp: _feat("Revolve"),
        )
        feats.shellFeatures = types.SimpleNamespace(
            createInput=lambda ents, tc: types.SimpleNamespace(insideThickness=None, outsideThickness=None),
            add=lambda inp: (recorded.append(("shell", inp.insideThickness.expression)), _feat("Shell"))[1],
        )
        feats.loftFeatures = types.SimpleNamespace(
            createInput=lambda op: types.SimpleNamespace(isSolid=True, loftSections=_FakeCollection()),
            add=lambda inp: (recorded.append(("loft", inp.loftSections.count)), _feat("Loft"))[1],
        )
        feats.sweepFeatures = types.SimpleNamespace(
            createInput=lambda prof, path, op: types.SimpleNamespace(prof=prof, path=path),
            add=lambda inp: (recorded.append(("sweep", inp.path)), _feat("Sweep"))[1],
        )
        feats.holeFeatures = types.SimpleNamespace(
            createCounterboreInput=lambda d, cbd, cbdp: types.SimpleNamespace(
                setPositionByPoint=lambda pl, pt: None,
                setDistanceExtent=lambda dp: recorded.append(("hole_cb", d.expression, dp.expression)),
            ),
            add=lambda inp: _feat("Hole"),
        )
        feats.mirrorFeatures = types.SimpleNamespace(
            createInput=lambda ents, pl: types.SimpleNamespace(ents=ents, pl=pl),
            add=lambda inp: (recorded.append(("mirror", inp.pl)), _feat("Mirror"))[1],
        )
        feats.circularPatternFeatures = types.SimpleNamespace(
            createInput=lambda ents, ax: types.SimpleNamespace(quantity=None, totalAngle=None, isSymmetric=False),
            add=lambda inp: (recorded.append(("pat_circ", inp.quantity.expression)), _feat("CircPat"))[1],
        )
        feats.rectangularPatternFeatures = types.SimpleNamespace(
            createInput=lambda ents, d1, q1, dist1, dt: types.SimpleNamespace(
                setDirectionTwo=lambda d2, q2, dist2: recorded.append(("pat_rect_d2", q2.expression))
            ),
            add=lambda inp: (recorded.append(("pat_rect", True)), _feat("RectPat"))[1],
        )
        feats.splitBodyFeatures = types.SimpleNamespace(
            createInput=lambda bodies, tool, ext: types.SimpleNamespace(bodies=bodies, tool=tool),
            add=lambda inp: (recorded.append(("split_body", inp.tool)), _feat("Split"))[1],
        )

        plan = {
            "title": "Full Feature Suite",
            "parameters": [
                {"name": "wall_t", "expression": "2.4 mm", "unit": "mm", "comment": "Shell wall thickness"}
            ],
            "steps": [
                {"id": "c1", "action": "create_component", "params": {"name": "Housing"}},
                {"id": "sk1", "action": "create_sketch", "params": {"name": "S1", "plane": "XY"}},
                {"id": "sk2", "action": "create_sketch", "params": {"name": "S2", "plane": "XZ"}},
                {"id": "sl1", "action": "sketch_slot", "params": {"sketch": "S1", "length": "20 mm", "width": "6 mm"}},
                {"id": "pg1", "action": "sketch_polygon", "params": {"sketch": "S1", "sides": 6, "diameter": "10 mm"}},
                {"id": "ar1", "action": "sketch_arc", "params": {"sketch": "S2", "start_x_mm": 10, "start_y_mm": 0, "sweep_angle": "90 deg"}},
                {"id": "tx1", "action": "sketch_text", "params": {"sketch": "S1", "text": "A1"}},
                {"id": "pr1", "action": "project_geometry", "params": {"sketch": "S1", "entity_tokens": ["edge_1"]}},
                {"id": "rv1", "action": "revolve_profile", "params": {"sketch": "S1", "axis": "Y", "angle": "360 deg"}},
                {"id": "sh1", "action": "shell_body", "params": {"thickness": "wall_t"}},
                {"id": "lf1", "action": "loft_profiles", "params": {"sketches": ["S1", "S2"]}},
                {"id": "sw1", "action": "sweep_profile", "params": {"profile_sketch": "S1", "path_sketch": "S2"}},
                {
                    "id": "hl1",
                    "action": "create_hole",
                    "params": {
                        "hole_type": "counterbore",
                        "diameter": "5.5 mm",
                        "depth": "12 mm",
                        "counterbore_diameter": "9.5 mm",
                        "counterbore_depth": "5 mm",
                    },
                },
                {"id": "mr1", "action": "mirror_features", "params": {"mirror_plane": "YZ"}},
                {"id": "pc1", "action": "pattern_circular", "params": {"axis": "Z", "quantity": "6", "total_angle": "360 deg"}},
                {
                    "id": "pr2",
                    "action": "pattern_rectangular",
                    "params": {
                        "direction_one": "X",
                        "quantity_one": "3",
                        "distance_one": "15 mm",
                        "direction_two": "Y",
                        "quantity_two": "2",
                        "distance_two": "20 mm",
                    },
                },
                {"id": "sp1", "action": "split_body", "params": {"splitting_plane": "XZ"}},
            ],
        }

        cleaned = validate_plan(plan)
        # Verify Guided Mode toolbar menu path hints are populated on every step.
        self.assertEqual(cleaned["steps"][0]["fusion_menu"], FUSION_MENU_HINTS["create_component"])
        self.assertEqual(cleaned["steps"][-1]["fusion_menu"], FUSION_MENU_HINTS["split_body"])

        builder = ParametricBuilder(adsk_override=adsk_mod)
        builder.load_plan(plan)
        outcome = builder.apply_all(design)
        self.assertTrue(outcome["ok"], outcome.get("message"))
        self.assertTrue(outcome["done"])

        kinds = [r[0] for r in recorded]
        for expected in ("sketch_text", "project", "revolve", "shell", "loft", "sweep", "hole_cb", "mirror", "pat_circ", "pat_rect", "split_body"):
            self.assertIn(expected, kinds)

    def test_3d_sketching_and_full_loft_options(self) -> None:
        import ast
        import tempfile
        from pathlib import Path
        from PARMA.core.exporter import generate_standalone_script

        adsk_mod = _build_mock_adsk()
        design = _build_mock_design(design_type=1)
        recorded = []

        orig_add_sketch = design.rootComponent.sketches.add

        def _enhanced_3d_add_sketch(plane):
            sk = orig_add_sketch(plane)
            sk.sketchPoints = _FakeCollection()
            orig_pts_add = sk.sketchPoints.add

            def _add_pt(pt):
                px, py, pz = pt if isinstance(pt, tuple) else (pt.x, pt.y, pt.z)
                p_obj = types.SimpleNamespace(x=px, y=py, z=pz)
                orig_pts_add(p_obj)
                recorded.append(("sketch_point", round(px, 3), round(py, 3), round(pz, 3)))
                return p_obj

            sk.sketchPoints.add = _add_pt

            def _add_spline(pts_col):
                sp = types.SimpleNamespace(isClosed=False, isConstruction=False, count=pts_col.count)
                recorded.append(("sketch_spline", pts_col.count))
                return sp

            sk.sketchCurves.sketchFittedSplines = types.SimpleNamespace(add=_add_spline)
            sk.sketchCurves.count = 1
            sk.sketchCurves.item = lambda i: types.SimpleNamespace(isConstruction=False)
            sk.include = lambda ent: recorded.append(("include_3d", ent))
            return sk

        design.rootComponent.sketches.add = _enhanced_3d_add_sketch
        design.findEntityByToken = lambda tok: [f"ENT3D_{tok}"]

        def _make_section(entity):
            sec = types.SimpleNamespace(entity=entity, cond=None)
            sec.setFreeEndCondition = lambda: recorded.append(("cond_free",))
            sec.setDirectionEndCondition = lambda a, w: recorded.append(("cond_dir", a.expression, w.expression))
            sec.setTangentEndCondition = lambda w: recorded.append(("cond_tan", w.expression))
            sec.setSmoothEndCondition = lambda w: recorded.append(("cond_curv", w.expression))
            sec.setPointSharpEndCondition = lambda: recorded.append(("cond_sharp",))
            sec.setPointTangentEndCondition = lambda w: recorded.append(("cond_pt_tan", w.expression))
            return sec

        class _LoftSectionCol(_FakeCollection):
            def add(self, ent):
                sec = _make_section(ent)
                super().add(sec)
                return sec

        def _make_loft_input(op):
            rails_api = types.SimpleNamespace(
                addRail=lambda p: recorded.append(("loft_rail", p)),
                addCenterLine=lambda p: recorded.append(("loft_centreline", p)),
            )
            return types.SimpleNamespace(
                isSolid=True,
                isClosed=False,
                isTangentEdgesMerged=True,
                loftSections=_LoftSectionCol(),
                centerLineOrRails=rails_api,
            )

        def _add_loft(inp):
            recorded.append(("loft_add", inp.loftSections.count, inp.isSolid, inp.isClosed, inp.isTangentEdgesMerged))
            f = types.SimpleNamespace(name="Loft", healthState=0, errorOrWarningMessage="", bodies=_FakeCollection())
            design.timeline.advance()
            return f

        feats = design.rootComponent.features
        feats.createPath = lambda curves, chained=True: f"PATH_{chained}"
        feats.loftFeatures = types.SimpleNamespace(createInput=_make_loft_input, add=_add_loft)

        plan = {
            "title": "3D Sketching and Full Loft Suite",
            "parameters": [
                {"name": "loft_angle", "expression": "15 deg", "unit": "deg", "comment": "Loft start takeoff angle"},
                {"name": "loft_weight", "expression": "1.2", "unit": "ul", "comment": "Loft tangent weight"},
            ],
            "steps": [
                {"id": "sk1", "action": "create_sketch", "params": {"name": "Base_Profile", "plane": "XY"}},
                {"id": "sk2", "action": "create_sketch", "params": {"name": "Top_Profile", "plane": "XY"}},
                {"id": "sk3d", "action": "create_sketch", "params": {"name": "Rails_3D", "plane": "XY", "is_3d": True}},
                {
                    "id": "ln3d",
                    "action": "sketch_line_loop",
                    "params": {
                        "sketch": "Rails_3D",
                        "closed": False,
                        "points": [[10, 0, 0], [15, 5, 25], [8, 0, 50]],
                    },
                },
                {
                    "id": "sp3d",
                    "action": "sketch_spline",
                    "params": {
                        "sketch": "Rails_3D",
                        "closed": False,
                        "points": [[-10, 0, 0], [-14, -4, 25], [-8, 0, 50]],
                    },
                },
                {"id": "inc3d", "action": "include_3d_geometry", "params": {"sketch": "Rails_3D", "entity_tokens": ["edge_3d"]}},
                {
                    "id": "lf_rails",
                    "action": "loft_profiles",
                    "params": {
                        "name": "Guided_Duct",
                        "sketches": ["Base_Profile", "Top_Profile"],
                        "guide_rails": ["Rails_3D"],
                        "start_condition": "direction",
                        "start_angle": "loft_angle",
                        "start_weight": "loft_weight",
                        "end_condition": "curvature",
                        "end_weight": "1.5",
                        "is_solid": True,
                        "is_closed": False,
                        "is_tangent_edges_merged": True,
                    },
                },
                {"id": "sk_apex", "action": "create_sketch", "params": {"name": "Apex_3D", "plane": "XY", "is_3d": True}},
                {"id": "pt_apex", "action": "sketch_point", "params": {"sketch": "Apex_3D", "x_mm": 0, "y_mm": 0, "z_mm": 60}},
                {"id": "sk_cl", "action": "create_sketch", "params": {"name": "Spine_3D", "plane": "XY", "is_3d": True}},
                {
                    "id": "sp_cl",
                    "action": "sketch_spline",
                    "params": {"sketch": "Spine_3D", "points": [[0, 0, 0], [5, 0, 30], [0, 0, 60]]},
                },
                {
                    "id": "lf_cl",
                    "action": "loft_profiles",
                    "params": {
                        "name": "Nosecone_Loft",
                        "sketches": [
                            {"sketch": "Base_Profile", "end_condition": "tangent", "weight": "1.0"},
                            {"sketch": "Apex_3D", "point_index": 0, "end_condition": "point_tangent", "weight": "0.8"},
                        ],
                        "centerline": "Spine_3D",
                    },
                },
            ],
        }

        cleaned = validate_plan(plan)
        self.assertEqual(cleaned["steps"][4]["fusion_menu"], FUSION_MENU_HINTS["sketch_spline"])
        self.assertEqual(cleaned["steps"][5]["fusion_menu"], FUSION_MENU_HINTS["include_3d_geometry"])
        self.assertEqual(cleaned["steps"][8]["fusion_menu"], FUSION_MENU_HINTS["sketch_point"])

        builder = ParametricBuilder(adsk_override=adsk_mod)
        builder.load_plan(plan)
        outcome = builder.apply_all(design)
        self.assertTrue(outcome["ok"], outcome.get("message"))
        self.assertTrue(outcome["done"])

        self.assertIn(("sketch_spline", 3), recorded)
        self.assertIn(("include_3d", "ENT3D_edge_3d"), recorded)
        self.assertIn(("sketch_point", 0.0, 0.0, 6.0), recorded)
        self.assertIn(("cond_dir", "loft_angle", "loft_weight"), recorded)
        self.assertIn(("cond_curv", "1.5"), recorded)
        self.assertIn(("loft_rail", "PATH_True"), recorded)
        self.assertIn(("cond_tan", "1.0"), recorded)
        self.assertIn(("cond_pt_tan", "0.8"), recorded)
        self.assertIn(("loft_centreline", "PATH_True"), recorded)

        # Verify standalone script export produces syntactically valid Python for 3D sketch + full loft plans.
        with tempfile.TemporaryDirectory() as tmpdir:
            res = generate_standalone_script(cleaned, tmpdir)
            self.assertTrue(res["ok"])
            script_src = Path(res["script_path"]).read_text(encoding="utf-8")
            ast.parse(script_src)

    def test_loft_and_3d_sketch_schema_validation_rules(self) -> None:
        from PARMA.core.plan_schema import PlanValidationError

        # Cannot combine guide_rails and centreline/centerline in the same loft.
        with self.assertRaises(PlanValidationError):
            validate_plan(
                {
                    "title": "Bad Loft",
                    "steps": [
                        {
                            "id": "lf_bad",
                            "action": "loft_profiles",
                            "params": {
                                "sketches": ["S1", "S2"],
                                "guide_rails": ["R1"],
                                "centreline": "CL1",
                            },
                        }
                    ],
                }
            )

        # Invalid end_condition is rejected.
        with self.assertRaises(PlanValidationError):
            validate_plan(
                {
                    "title": "Bad End Condition",
                    "steps": [
                        {
                            "id": "lf_bad_cond",
                            "action": "loft_profiles",
                            "params": {
                                "sketches": ["S1", "S2"],
                                "start_condition": "magic_curve",
                            },
                        }
                    ],
                }
            )

        # Closed polyline requires >= 3 points, whereas open polyline allows 2 points.
        with self.assertRaises(PlanValidationError):
            validate_plan(
                {
                    "title": "Too Few Closed Points",
                    "steps": [
                        {"id": "ln1", "action": "sketch_line_loop", "params": {"sketch": "S1", "points": [[0, 0], [10, 0]]}}
                    ],
                }
            )
        ok_open = validate_plan(
            {
                "title": "Open 3D Segment",
                "steps": [
                    {
                        "id": "ln2",
                        "action": "sketch_line_loop",
                        "params": {"sketch": "S1", "closed": False, "points": [[0, 0, 0], [10, 0, 20]]},
                    }
                ],
            }
        )
        self.assertEqual(len(ok_open["steps"]), 1)


class TestSplitToPrinter(unittest.TestCase):
    def test_assesses_oversized_model_and_builds_sensible_split_prompt_with_labels(self) -> None:
        # Mock a 420 mm x 160 mm x 90 mm solid body (cm in Fusion: 42 x 16 x 9).
        body = types.SimpleNamespace(
            name="Large_Bracket",
            entityToken="tok_body_1",
            boundingBox=types.SimpleNamespace(
                minPoint=types.SimpleNamespace(x=0.0, y=0.0, z=0.0),
                maxPoint=types.SimpleNamespace(x=42.0, y=16.0, z=9.0),
            ),
        )
        design = types.SimpleNamespace(
            rootComponent=types.SimpleNamespace(bRepBodies=_FakeCollection([body]))
        )

        opts = list_printer_and_material_options()
        self.assertGreaterEqual(len(opts["printers"]), 8)
        self.assertGreaterEqual(len(opts["materials"]), 5)

        assessment = assess_model_for_printer_split(
            design,
            printer_id="bambu_a1_mini",  # 180 x 180 x 180 mm (170 mm usable with 10 mm margin)
            material_id="PETG",
            joinery_style="tabs_and_slots",
            label_faces=True,
        )
        self.assertTrue(assessment["ok"])
        self.assertFalse(assessment["fits_without_split"])
        self.assertEqual(assessment["min_segments_per_axis"]["x"], 3)
        self.assertEqual(assessment["min_segments_per_axis"]["y"], 1)
        self.assertEqual(assessment["suggested_mating_labels"], ["A1", "A2"])
        self.assertEqual(assessment["material"]["joint_clearance_mm"], 0.25)

        prompt = build_split_to_printer_prompt(assessment, user_notes="Keep ribs intact")
        self.assertIn("Bambu Lab A1 Mini", prompt)
        self.assertIn("PETG", prompt)
        self.assertIn("DO NOT blindly chop", prompt)
        self.assertIn("A1, A2", prompt)
        self.assertIn("Keep ribs intact", prompt)

    def test_model_fitting_when_rotated_90_deg_does_not_require_split(self) -> None:
        # 200 mm x 240 mm x 100 mm fits on Prusa MK4 (250 x 210 x 220 mm) when rotated 90 deg on XY!
        mesh_analysis = {
            "source_name": "tray.stl",
            "bounding_box_mm": {
                "min": [0.0, 0.0, 0.0],
                "max": [200.0, 240.0, 100.0],
                "size_x_mm": 200.0,
                "size_y_mm": 240.0,
                "size_z_mm": 100.0,
            },
        }
        assessment = assess_model_for_printer_split(
            None,
            printer_id="prusa_mk4",
            material_id="PLA",
            bed_margin_mm=5.0,
            mesh_analysis=mesh_analysis,
        )
        self.assertTrue(assessment["ok"])
        self.assertTrue(assessment["fits_without_split"])


if __name__ == "__main__":
    unittest.main()
