import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from tools.evaluate_pilot import evaluate, load, main


class PilotMetricsTests(unittest.TestCase):
    def test_reference_metrics_distinguish_false_pass_and_review(self):
        path = Path("tools/pilot_samples")
        expected = load(path / "reference.jsonl")
        predicted = load(path / "predictions.jsonl")
        report = evaluate(expected, predicted)
        self.assertAlmostEqual(report["formula_exact_match"], 2 / 3)
        self.assertAlmostEqual(report["question_segmentation_accuracy"], 2 / 3)
        self.assertEqual(report["rubric_precision"], .75)
        self.assertEqual(report["rubric_recall"], .75)
        self.assertEqual(report["mean_absolute_score_error"], .5)
        self.assertEqual(report["false_pass_rate"], 1)
        self.assertEqual(report["false_fail_rate"], 0)
        self.assertAlmostEqual(report["review_rate"], 1 / 3)
        self.assertAlmostEqual(report["release_rate"], 2 / 3)
        self.assertEqual(report["released_serious_errors"], 1)
        self.assertEqual(report["released_serious_error_rate"], 0.5)
        self.assertGreater(report["released_serious_error_upper95_wilson"], 0.5)
        predicted.pop("demo-c")
        with self.assertRaisesRegex(ValueError, "same nonempty set"):
            evaluate(expected, predicted)

    def test_comparison_and_group_threshold_can_hold_a_release(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            reference = folder / "reference.jsonl"
            reference.write_text('{"case_id":"a","group":"hard","score":"1","passed":true}\n', encoding="utf-8")
            predictions = folder / "predictions.jsonl"
            predictions.write_text('{"case_id":"a","score":"1","passed":null}\n', encoding="utf-8")
            thresholds = folder / "thresholds.json"
            thresholds.write_text('{"groups.hard.release_rate":{"min":0.1}}', encoding="utf-8")
            output = StringIO()
            with (patch.object(sys, "argv", ["evaluate_pilot", str(reference), str(predictions),
                                            "--compare", str(predictions), "--thresholds", str(thresholds)]),
                  redirect_stdout(output), self.assertRaises(SystemExit) as error):
                main()
            self.assertEqual(error.exception.code, 2)
            report = json.loads(output.getvalue())
            self.assertEqual(report["groups"]["hard"]["released_cases"], 0)
            self.assertIn(str(predictions), report["comparisons"])
            self.assertEqual(report["threshold_misses"], ["groups.hard.release_rate"])
