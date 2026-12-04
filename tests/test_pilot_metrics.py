import unittest
from pathlib import Path

from tools.evaluate_pilot import evaluate, load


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
        predicted.pop("demo-c")
        with self.assertRaisesRegex(ValueError, "same nonempty set"):
            evaluate(expected, predicted)
