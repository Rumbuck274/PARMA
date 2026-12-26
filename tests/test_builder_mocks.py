"""Unit tests for PARMA/core/builder.py, notes.py, and preview.py using mocked adsk."""

from __future__ import annotations

import types
import unittest

from PARMA.core.builder import (
    ParametricBuilder,
    check_parametric_design,
    timeline_step_back,
    trigger_native_redo,
    trigger_native_undo,
)
from PARMA.core.notes import save_design_note
from PARMA.core.preview import PreviewManager


class _FakeCollection:
    def __init__(self, items=None) -> None:
        self._items = list(items or [])

    @property
    def count(self) -> int:
        return len(self._items)

    def item(self, idx: int):
        return self._items[idx]

    def add(self, obj):
        self._items.append(obj)
        return obj

    def itemByName(self, name: str):
        for it in self._items:
            if getattr(it, "name", None) == name:
                return it
        return None


class _FakeParameter:
    def __init__(self, name: str, expression: str, unit: str = "mm", comment: str = "") -> None:
        self.name = name
        self.expression = expression
        self.unit = unit
        self.comment = comment


class _FakeUserParameters(_FakeCollection):
    def add(self, name: str, value_input, unit: str, comment: str):
        param = _FakeParameter(name, value_input.expression, unit, comment)
        self._items.append(param)
        return param


class _FakeSketchLine:
    def __init__(self) -> None:
        self.startSketchPoint = object()
        self.endSketchPoint = object()


class _FakeSketchDimension:
    def __init__(self) -> None:
        self.parameter = _FakeParameter("d", "")


class _FakeSketch:
    def __init__(self, timeline) -> None:
        self.name = "Sketch"
        self.healthState = 0
        self.errorOrWarningMessage = ""
        self._timeline = timeline
        self.profiles = _FakeCollection([types.SimpleNamespace(name="Profile0")])
        self.dimensions_added = []

        def _add_center_rect(centre, corner):
            return _FakeCollection([_FakeSketchLine(), _FakeSketchLine(), _FakeSketchLine(), _FakeSketchLine()])

        def _add_circle(centre, radius):
            return types.SimpleNamespace(centre=centre, radius=radius)

        def _add_dist_dim(p1, p2, orient, text_pt):
            dim = _FakeSketchDimension()
            self.dimensions_added.append(dim)
            return dim

        def _add_diam_dim(circle, text_pt):
            dim = _FakeSketchDimension()
            self.dimensions_added.append(dim)
            return dim

        self.sketchCurves = types.SimpleNamespace(
            sketchLines=types.SimpleNamespace(
                addCenterPointRectangle=_add_center_rect,
                addByTwoPoints=lambda p1, p2: _FakeSketchLine(),
                count=0,
            ),
            sketchCircles=types.SimpleNamespace(addByCenterRadius=_add_circle),
        )
        self.sketchDimensions = types.SimpleNamespace(
            addDistanceDimension=_add_dist_dim,
            addDiameterDimension=_add_diam_dim,
        )


class _FakeTimelineGroups:
    def __init__(self) -> None:
        self.groups = []

    def add(self, start_index: int, end_index: int):
        grp = types.SimpleNamespace(start_index=start_index, end_index=end_index, name="")
        self.groups.append(grp)
        return grp


class _FakeTimeline:
    def __init__(self) -> None:
        self.markerPosition = 0
        self.count = 0
        self.timelineGroups = _FakeTimelineGroups()
        self.pruned = False

    def advance(self) -> None:
        self.count += 1
        self.markerPosition = self.count

    def moveToPreviousStep(self) -> None:
        if self.markerPosition > 0:
            self.markerPosition -= 1

    def deleteAllAfterMarker(self) -> None:
        self.pruned = True
        self.count = self.markerPosition


class _FakeDistanceExtent:
    def __init__(self, expr: str = "") -> None:
        self.distance = _FakeParameter("ext_dist", expr)


class _FakeExtrudeFeature:
    def __init__(self, expr: str, health_state: int = 0, err_msg: str = "") -> None:
        self.name = "Extrude"
        self.extentOne = _FakeDistanceExtent(expr)
        self.healthState = health_state
        self.errorOrWarningMessage = err_msg
        self.bodies = _FakeCollection([])


def _build_mock_adsk():
    return types.SimpleNamespace(
        core=types.SimpleNamespace(
            ValueInput=types.SimpleNamespace(
                createByString=lambda expr: types.SimpleNamespace(expression=expr)
            ),
            Point3D=types.SimpleNamespace(create=lambda x, y, z: (x, y, z)),
            ObjectCollection=types.SimpleNamespace(create=lambda: _FakeCollection()),
        ),
        fusion=types.SimpleNamespace(
            DesignTypes=types.SimpleNamespace(ParametricDesignType=1, DirectDesignType=0),
            FeatureHealthStates=types.SimpleNamespace(
                HealthyFeatureHealthState=0,
                WarningFeatureHealthState=1,
                ErrorFeatureHealthState=2,
            ),
            DimensionOrientations=types.SimpleNamespace(
                HorizontalDimensionOrientation=1,
                VerticalDimensionOrientation=2,
                AlignedDimensionOrientation=0,
            ),
            FeatureOperations=types.SimpleNamespace(
                NewBodyFeatureOperation=0,
                JoinFeatureOperation=1,
                CutFeatureOperation=2,
                IntersectFeatureOperation=3,
            ),
            DistanceExtentDefinition=types.SimpleNamespace(cast=lambda obj: obj),
        ),
    )


def _build_mock_design(design_type: int = 1, extrude_health: int = 0, extrude_err: str = ""):
    timeline = _FakeTimeline()
    sketches_list = _FakeCollection()
    extrudes_created = []

    def _add_sketch(plane):
        sk = _FakeSketch(timeline)
        sketches_list.add(sk)
        timeline.advance()
        return sk

    def _create_ext_input(profile, op):
        inp = types.SimpleNamespace(profile=profile, op=op, expr="")
        inp.setDistanceExtent = lambda sym, val_in: setattr(inp, "expr", val_in.expression)
        return inp

    def _add_extrude(ext_input):
        feat = _FakeExtrudeFeature(ext_input.expr, health_state=extrude_health, err_msg=extrude_err)
        extrudes_created.append(feat)
        timeline.advance()
        return feat

    sketches_api = types.SimpleNamespace(
        add=_add_sketch,
        itemByName=sketches_list.itemByName,
        count=0,
    )
    extrudes_api = types.SimpleNamespace(createInput=_create_ext_input, add=_add_extrude)

    root = types.SimpleNamespace(
        xYConstructionPlane="XY_PLANE",
        xZConstructionPlane="XZ_PLANE",
        yZConstructionPlane="YZ_PLANE",
        sketches=sketches_api,
        features=types.SimpleNamespace(extrudeFeatures=extrudes_api),
        customGraphicsGroups=_FakeCollection(),
    )

    saved_attrs = []
    attributes = types.SimpleNamespace(
        add=lambda group, name, val: saved_attrs.append((group, name, val)),
        itemsByGroup=lambda group: [
            types.SimpleNamespace(name=n, value=v) for g, n, v in saved_attrs if g == group
        ],
    )

    design = types.SimpleNamespace(
        designType=design_type,
        unitsManager=types.SimpleNamespace(defaultLengthUnits="mm"),
        userParameters=_FakeUserParameters(),
        timeline=timeline,
        rootComponent=root,
        attributes=attributes,
        _extrudes_created=extrudes_created,
        _sketches_list=sketches_list,
    )
    return design


class TestBuilderWithMocks(unittest.TestCase):
    def test_direct_modelling_mode_is_rejected_without_toggling(self) -> None:
        adsk_mod = _build_mock_adsk()
        design = _build_mock_design(design_type=0)
        res = check_parametric_design(design, adsk_mod)
        self.assertFalse(res["ok"])
        self.assertEqual(design.designType, 0)

    def test_parameter_linking_and_timeline_group_indices(self) -> None:
        adsk_mod = _build_mock_adsk()
        design = _build_mock_design(design_type=1)
        builder = ParametricBuilder(adsk_override=adsk_mod)

        plan = {
            "title": "Mounting Bracket",
            "summary": "Parametric plate",
            "parameters": [
                {"name": "plate_w", "expression": "80 mm", "unit": "mm", "comment": "Plate width"},
                {"name": "plate_h", "expression": "50 mm", "unit": "mm", "comment": "Plate height"},
                {"name": "plate_t", "expression": "8 mm", "unit": "mm", "comment": "Plate thickness"},
            ],
            "steps": [
                {"id": "s1", "action": "create_sketch", "label": "Base sketch", "params": {"name": "Base", "plane": "XY"}},
                {
                    "id": "s2",
                    "action": "sketch_rectangle_centred",
                    "label": "Centred rectangle",
                    "params": {"sketch": "Base", "width": "plate_w", "height": "plate_h"},
                },
                {
                    "id": "s3",
                    "action": "extrude_profile",
                    "label": "Extrude plate",
                    "params": {"sketch": "Base", "distance": "plate_t", "name": "Base_Extrude"},
                },
            ],
        }

        builder.load_plan(plan)
        outcome = builder.apply_all(design)

        self.assertTrue(outcome["ok"])
        self.assertTrue(outcome["done"])
        self.assertEqual(outcome["timeline_group"], "PARMA_01_Mounting_Bracket")

        # Verify timeline group indices cover features [0..1] (sketch + extrude).
        self.assertEqual(len(design.timeline.timelineGroups.groups), 1)
        grp = design.timeline.timelineGroups.groups[0]
        self.assertEqual(grp.start_index, 0)
        self.assertEqual(grp.end_index, 1)

        # Verify sketch dimensions were linked to parameter expressions.
        sketch = design._sketches_list.item(0)
        self.assertEqual(sketch.name, "PARMA_01_Base")
        self.assertEqual([d.parameter.expression for d in sketch.dimensions_added], ["plate_w", "plate_h"])

        # Verify extrude extentOne distance expression stayed linked to 'plate_t'.
        ext = design._extrudes_created[0]
        self.assertEqual(ext.name, "PARMA_01_Base_Extrude")
        self.assertEqual(ext.extentOne.distance.expression, "plate_t")

    def test_apply_all_pauses_on_feature_error_health_state(self) -> None:
        adsk_mod = _build_mock_adsk()
        design = _build_mock_design(design_type=1, extrude_health=2, extrude_err="Self-intersecting profile")
        builder = ParametricBuilder(adsk_override=adsk_mod)

        plan = {
            "title": "Faulty Extrude",
            "parameters": [],
            "steps": [
                {"id": "s1", "action": "create_sketch", "params": {"name": "S1", "plane": "XY"}},
                {"id": "s2", "action": "extrude_profile", "params": {"sketch": "S1", "distance": "10 mm"}},
                {"id": "s3", "action": "read_model_summary", "params": {}},
            ],
        }
        builder.load_plan(plan)
        outcome = builder.apply_all(design)

        self.assertFalse(outcome["ok"])
        self.assertTrue(outcome["paused"])
        self.assertEqual(len(outcome["results"]), 2)
        self.assertEqual(outcome["results"][1]["health"]["status"], "error")
        self.assertIn("Self-intersecting profile", outcome["results"][1]["health"]["message"])

    def test_undo_redo_and_timeline_rollback(self) -> None:
        executed = []
        fake_ui = types.SimpleNamespace(
            commandDefinitions=types.SimpleNamespace(
                itemById=lambda cid: types.SimpleNamespace(execute=lambda: executed.append(cid))
            )
        )
        undo_res = trigger_native_undo(fake_ui)
        redo_res = trigger_native_redo(fake_ui)
        self.assertEqual(undo_res["status"], "issued")
        self.assertFalse(undo_res["verified"])
        self.assertEqual(redo_res["status"], "issued")
        self.assertEqual(executed, ["UndoCommand", "RedoCommand"])

        design = _build_mock_design(design_type=1)
        design.timeline.advance()
        design.timeline.advance()
        rb = timeline_step_back(design, steps=1, prune=False)
        self.assertEqual(rb["marker_after"], 1)
        self.assertFalse(design.timeline.pruned)

        rb_prune = timeline_step_back(design, steps=1, prune=True)
        self.assertEqual(rb_prune["marker_after"], 0)
        self.assertTrue(design.timeline.pruned)

    def test_document_notes_blocks_secrets(self) -> None:
        design = _build_mock_design(design_type=1)
        saved = save_design_note(design, "bolt_spec", "Use M5 ISO 273 clearance (5.5 mm).")
        self.assertEqual(saved["name"], "bolt_spec")

        with self.assertRaises(ValueError):
            save_design_note(design, "bad", "my key", metadata={"api_key": "12345"})

        with self.assertRaises(ValueError):
            save_design_note(design, "bad2", "Use sk-1234567890abcdef1234 for auth")

    def test_preview_manager_cleanup(self) -> None:
        deleted = []
        fake_group = types.SimpleNamespace(
            id="PARMA_PREVIEW_1",
            isValid=True,
            deleteMe=lambda: deleted.append("PARMA_PREVIEW_1"),
        )
        design = _build_mock_design(design_type=1)
        design.rootComponent.customGraphicsGroups.add(fake_group)

        mgr = PreviewManager()
        removed = mgr.clear_previews(design)
        self.assertEqual(removed, 1)
        self.assertEqual(deleted, ["PARMA_PREVIEW_1"])

    def test_standalone_script_with_booleans_and_nulls_is_valid_python(self) -> None:
        import ast
        import tempfile
        from pathlib import Path
        from PARMA.core.exporter import generate_standalone_script

        plan = {
            "title": "Symmetric Plate",
            "summary": "Tests JSON true/false/null embedding.",
            "parameters": [
                {"name": "plate_t", "expression": "10 mm", "unit": "mm", "comment": "Thickness"}
            ],
            "steps": [
                {"id": "s1", "action": "create_sketch", "params": {"name": "Base", "plane": "XY"}},
                {
                    "id": "s2",
                    "action": "extrude_profile",
                    "params": {"sketch": "Base", "distance": "plate_t", "symmetric": True, "taper": None},
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            out = generate_standalone_script(plan, Path(tmp))
            self.assertTrue(out["ok"])
            src = Path(out["script_path"]).read_text(encoding="utf-8")
            # Must parse cleanly as valid Python syntax with zero NameErrors for true/false/null.
            ast.parse(src)
            self.assertIn("json.loads(", src)

    def test_fillet_prefers_modern_edge_set_inputs_api(self) -> None:
        adsk_mod = _build_mock_adsk()
        design = _build_mock_design(design_type=1)
        recorded = []

        edge_set_inputs = types.SimpleNamespace(
            addConstantRadiusEdgeSet=lambda edges, radius, tangent: recorded.append(("modern", edges.count, radius.expression))
        )
        fillets_api = types.SimpleNamespace(
            createInput=lambda: types.SimpleNamespace(edgeSetInputs=edge_set_inputs),
            add=lambda inp: types.SimpleNamespace(name="Fillet", healthState=0, errorOrWarningMessage="", bodies=_FakeCollection()),
        )
        design.rootComponent.features.filletFeatures = fillets_api
        design.findEntityByToken = lambda tok: [f"EDGE_{tok}"]

        builder = ParametricBuilder(adsk_override=adsk_mod)
        builder.load_plan(
            {
                "title": "Modern Fillet",
                "parameters": [],
                "steps": [
                    {
                        "id": "f1",
                        "action": "fillet_edges",
                        "params": {"radius": "2 mm", "edge_tokens": ["e1", "e2"]},
                    }
                ],
            }
        )
        res = builder.apply_all(design)
        self.assertTrue(res["ok"])
        self.assertEqual(recorded, [("modern", 2, "2 mm")])


if __name__ == "__main__":
    unittest.main()
