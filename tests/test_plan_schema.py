"""Unit tests for PARMA/core/plan_schema.py."""

from __future__ import annotations

import unittest

from PARMA.core.plan_schema import (
    PlanValidationError,
    extract_plan_from_response,
    is_safe_expression,
    is_safe_identifier,
    validate_plan,
)


class TestPlanSchema(unittest.TestCase):
    def test_valid_parametric_plan_passes(self) -> None:
        plan = {
            "title": "Mounting Bracket",
            "summary": "60 mm x 40 mm bracket with 5.5 mm M5 hole.",
            "parameters": [
                {"name": "bracket_width", "expression": "60 mm", "unit": "mm", "comment": "Overall width"},
                {"name": "bracket_height", "expression": "40 mm", "unit": "mm", "comment": "Overall height"},
                {"name": "plate_thickness", "expression": "6 mm", "unit": "mm", "comment": "Plate thickness"},
            ],
            "steps": [
                {
                    "id": "s1",
                    "action": "create_sketch",
                    "label": "Create base sketch",
                    "params": {"name": "Base_Sketch", "plane": "XY"},
                },
                {
                    "id": "s2",
                    "action": "sketch_rectangle_centred",
                    "label": "Draw centred rectangle",
                    "params": {"sketch": "Base_Sketch", "width": "bracket_width", "height": "bracket_height"},
                },
                {
                    "id": "s3",
                    "action": "extrude_profile",
                    "label": "Extrude base plate",
                    "params": {"sketch": "Base_Sketch", "distance": "plate_thickness", "operation": "new_body"},
                },
            ],
        }
        cleaned = validate_plan(plan, review_only=False)
        self.assertEqual(cleaned["title"], "Mounting Bracket")
        self.assertEqual(len(cleaned["parameters"]), 3)
        self.assertEqual(len(cleaned["steps"]), 3)

    def test_disallowed_action_is_rejected(self) -> None:
        bad_plan = {
            "title": "Unsafe",
            "parameters": [],
            "steps": [{"action": "exec_python", "params": {"code": "print(1)"}}],
        }
        with self.assertRaises(PlanValidationError) as ctx:
            validate_plan(bad_plan)
        self.assertTrue(any("disallowed action" in err for err in ctx.exception.errors))

    def test_review_only_blocks_mutating_steps_and_parameters(self) -> None:
        mutating_plan = {
            "title": "Edit Attempt",
            "parameters": [
                {"name": "wall_mm", "expression": "4 mm", "unit": "mm", "comment": "Wall thickness"}
            ],
            "steps": [
                {"action": "create_sketch", "params": {"name": "S1", "plane": "XY"}},
            ],
        }
        with self.assertRaises(PlanValidationError) as ctx:
            validate_plan(mutating_plan, review_only=True)
        joined = " ".join(ctx.exception.errors)
        self.assertIn("Review Only", joined)

    def test_review_only_allows_read_only_inspection_steps(self) -> None:
        read_plan = {
            "title": "Model Inspection",
            "parameters": [],
            "steps": [
                {"action": "read_model_summary", "params": {}},
                {"action": "check_interference", "params": {}},
                {"action": "get_physical_properties", "params": {}},
            ],
        }
        cleaned = validate_plan(read_plan, review_only=True)
        self.assertEqual(len(cleaned["steps"]), 3)

    def test_safe_expression_and_identifier_checks(self) -> None:
        self.assertTrue(is_safe_identifier("m5_clearance_hole"))
        self.assertFalse(is_safe_identifier("__import__"))
        self.assertFalse(is_safe_identifier("class"))
        self.assertFalse(is_safe_identifier("123bad"))

        self.assertTrue(is_safe_expression("bracket_width / 2 + 3.4 mm"))
        self.assertTrue(is_safe_expression("max(10 mm, plate_thickness * 2)"))
        self.assertFalse(is_safe_expression("__import__('os').system('rm -rf')"))
        self.assertFalse(is_safe_expression("10 mm; exec('x')"))
        self.assertFalse(is_safe_expression("(10 mm + 5 mm"))
        # Booleans and non-finite floats must never be accepted as numeric expressions.
        self.assertFalse(is_safe_expression(True))
        self.assertFalse(is_safe_expression(False))
        self.assertFalse(is_safe_expression(float("nan")))
        self.assertFalse(is_safe_expression(float("inf")))

    def test_whitespace_required_field_and_non_numeric_line_loop_rejected(self) -> None:
        bad_plan = {
            "title": "Bad Line Loop",
            "parameters": [],
            "steps": [
                {"action": "create_sketch", "params": {"name": "   ", "plane": "XY"}},
                {
                    "action": "sketch_line_loop",
                    "params": {"sketch": "S1", "points": [[0, 0], ["bad", 10], [10, 0]]},
                },
            ],
        }
        with self.assertRaises(PlanValidationError) as ctx:
            validate_plan(bad_plan)
        joined = " ".join(ctx.exception.errors)
        self.assertIn("missing required field 'name'", joined)
        self.assertIn("2- or 3-element numeric [x, y] or [x, y, z]", joined)

    def test_extract_plan_from_fenced_json_response(self) -> None:
        raw = (
            "Here is a simple parametric spacer.\n"
            "```json\n"
            '{"title": "Spacer", "parameters": [], "steps": [{"action": "read_model_summary", "params": {}}]}\n'
            "```"
        )
        reply, plan = extract_plan_from_response(raw)
        self.assertIn("parametric spacer", reply)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["title"], "Spacer")


if __name__ == "__main__":
    unittest.main()
