import unittest
from decimal import Decimal as D

from workers.grading.scoring import Evidence, Question, RubricItem, grade


class GradingTests(unittest.TestCase):
    def setUp(self):
        self.questions = (
            Question("q1", D("2"), (RubricItem("method", D("1.25"), True),
                                    RubricItem("result", D("0.75")))),
        )
        self.matches = {"method": Evidence("met", D("0.98")), "result": Evidence("not_met", D("0.98"))}

    def score(self, matches=None, recognition="0.95", threshold="1"):
        return grade(
            self.questions, self.matches if matches is None else matches,
            {"q1": D(recognition)}, pass_score=D(threshold),
        )

    def test_score_is_reproducible_and_comes_from_rubric(self):
        result = self.score()
        self.assertEqual(result, self.score(dict(reversed(list(self.matches.items())))))
        self.assertEqual(result.total, D("1.25"))
        self.assertTrue(result.passed)

    def test_required_item_blocks_pass(self):
        result = self.score({"method": Evidence("not_met", D("1")),
                             "result": Evidence("met", D("1"))}, threshold="0.5")
        self.assertEqual(result.total, D("0.75"))
        self.assertFalse(result.passed)

    def test_missing_evidence_blocks_release(self):
        result = self.score({})
        self.assertIsNone(result.passed)
        self.assertIn("evidence:result", result.review_reasons)

    def test_low_confidence_blocks_release(self):
        result = self.score(recognition="0.40")
        self.assertIsNone(result.passed)
        self.assertIn("recognition:q1", result.review_reasons)

    def test_near_pass_score_blocks_release(self):
        result = self.score(threshold="1.30")
        self.assertIsNone(result.passed)
        self.assertIn("near_pass_score", result.review_reasons)

    def test_unknown_items_are_rejected(self):
        with self.assertRaises(ValueError):
            self.score({**self.matches, "extra": Evidence("met", D("1"))})

    def test_invalid_total_is_rejected(self):
        with self.assertRaises(ValueError):
            Question("q1", D("3"), (RubricItem("a", D("2")),))
