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
