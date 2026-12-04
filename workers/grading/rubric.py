from typing import TYPE_CHECKING

from .scoring import Adjustment, Question, RubricItem

if TYPE_CHECKING:
    from apps.api.assignment_schema import Snapshot


def scoring_questions(snapshot: "Snapshot") -> tuple[Question, ...]:
    return tuple(
        Question(
            str(question.question_id), question.max_score,
            tuple(RubricItem(f"{question.question_id}:{item.code}", item.points, item.required)
                  for item in question.items),
            tuple(Adjustment(f"{question.question_id}:{rule.item_code}", rule.when, rule.kind, rule.points)
                  for rule in question.adjustments),
        )
        for question in snapshot.questions
    )
