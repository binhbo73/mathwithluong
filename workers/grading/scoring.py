"""Deterministic grading of evidence against a published rubric."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal, Mapping, Sequence


ZERO = Decimal("0")
ONE = Decimal("1")
CENT = Decimal("0.01")
SCORING_VERSION = "decimal-v2"
Status = Literal["met", "not_met", "uncertain"]


@dataclass(frozen=True)
class RubricItem:
    id: str
    points: Decimal
    required: bool = False


@dataclass(frozen=True)
class Adjustment:
    item_id: str
    when: Literal["met", "not_met"]
    kind: Literal["cap", "deduct"]
    points: Decimal


@dataclass(frozen=True)
class Question:
    id: str
    maximum: Decimal
    items: tuple[RubricItem, ...]
    adjustments: tuple[Adjustment, ...] = ()

    def __post_init__(self) -> None:
        if not self.maximum.is_finite() or self.maximum <= ZERO:
            raise ValueError("Question maximum must be positive and finite")
        if not self.items or any(
            not item.points.is_finite() or item.points < ZERO for item in self.items
        ):
            raise ValueError("Rubric items must have finite, nonnegative points")
        if sum((item.points for item in self.items), ZERO) != self.maximum:
            raise ValueError("Rubric points must equal the question maximum")
        item_ids = {item.id for item in self.items}
        if any(
            rule.item_id not in item_ids or rule.when not in ("met", "not_met") or rule.kind not in ("cap", "deduct")
            or not rule.points.is_finite() or not ZERO <= rule.points <= self.maximum
            for rule in self.adjustments
        ):
            raise ValueError("Invalid scoring adjustment")


@dataclass(frozen=True)
class Evidence:
    status: Status
    confidence: Decimal

    def __post_init__(self) -> None:
        if self.status not in ("met", "not_met", "uncertain"):
            raise ValueError("Invalid evidence status")
        if not self.confidence.is_finite() or not ZERO <= self.confidence <= ONE:
            raise ValueError("Confidence must be between zero and one")


@dataclass(frozen=True)
class Result:
    question_scores: tuple[tuple[str, Decimal], ...]
    total: Decimal
    passed: bool | None
    review_reasons: tuple[str, ...]


def grade(
    questions: Sequence[Question],
    evidence: Mapping[str, Evidence],
    recognition: Mapping[str, Decimal],
    *,
    pass_score: Decimal,
    minimum_confidence: Decimal = Decimal("0.85"),
    review_margin: Decimal = Decimal("0.10"),
) -> Result:
    question_ids = {question.id for question in questions}
    item_ids = [item.id for question in questions for item in question.items]
    if not questions or len(question_ids) != len(questions) or len(set(item_ids)) != len(item_ids):
        raise ValueError("The rubric needs unique question and item identifiers")
    maximum = sum((question.maximum for question in questions), ZERO)
    if not pass_score.is_finite() or not ZERO <= pass_score <= maximum:
        raise ValueError("Pass score is outside the rubric range")
    if not minimum_confidence.is_finite() or not ZERO <= minimum_confidence <= ONE:
        raise ValueError("Invalid confidence threshold")
    if not review_margin.is_finite() or review_margin < ZERO:
        raise ValueError("Invalid review margin")
    if evidence.keys() - set(item_ids) or recognition.keys() - question_ids:
        raise ValueError("Evidence references an unknown rubric item or question")

    scores = []
    reasons = []
    required_met = True
    for question in questions:
        confidence = recognition.get(question.id)
        if confidence is not None and (
            not confidence.is_finite() or not ZERO <= confidence <= ONE
        ):
            raise ValueError("Invalid recognition confidence")
        if confidence is None or confidence < minimum_confidence:
            reasons.append(f"recognition:{question.id}")
        score = ZERO
        for item in question.items:
            match = evidence.get(item.id)
            if match is None or match.status == "uncertain" or match.confidence < minimum_confidence:
                reasons.append(f"evidence:{item.id}")
            if match is not None and match.status == "met":
                score += item.points
            elif item.required:
                required_met = False
        active = [
            rule for rule in question.adjustments
            if rule.item_id in evidence and evidence[rule.item_id].status == rule.when
        ]
        subtraction = sum((rule.points for rule in active if rule.kind == "deduct"), ZERO)
        ceiling = min((rule.points for rule in active if rule.kind == "cap"), default=question.maximum)
        scores.append((question.id, max(ZERO, min(score - subtraction, ceiling))))

    total = sum((score for _, score in scores), ZERO).quantize(CENT, rounding=ROUND_HALF_UP)
    if abs(total - pass_score) <= review_margin:
        reasons.append("near_pass_score")
    passed = None if reasons else total >= pass_score and required_met
    return Result(tuple(scores), total, passed, tuple(reasons))
