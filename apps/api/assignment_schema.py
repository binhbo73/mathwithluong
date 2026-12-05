from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

import sqlalchemy as sa
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, model_validator

from .catalog import Input
from .catalog_schema import metadata


assignments = sa.Table(
    "assignments", metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("class_id", sa.Uuid, sa.ForeignKey("classes.id"), nullable=False),
    sa.Column("revision", sa.Integer, nullable=False),
    sa.Column("published_version", sa.Integer, nullable=False),
    sa.Column("draft", sa.JSON, nullable=False),
)

versions = sa.Table(
    "rubric_versions", metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("assignment_id", sa.Uuid, sa.ForeignKey("assignments.id"), nullable=False),
    sa.Column("version_no", sa.Integer, nullable=False),
    sa.Column("draft_revision", sa.Integer, nullable=False),
    sa.Column("snapshot", sa.JSON, nullable=False),
    sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
)

Points = Annotated[Decimal, Field(ge=0, max_digits=8, decimal_places=2)]
Description = Annotated[str, StringConstraints(min_length=1, max_length=2000)]


class RubricItem(Input):
    code: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    description: Description
    points: Points
    required: bool = False


class ScoringAdjustment(Input):
    item_code: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    when: Literal["met", "not_met"]
    kind: Literal["cap", "deduct"]
    points: Points


class RubricQuestion(Input):
    question_id: UUID
    items: list[RubricItem] = Field(default_factory=list, max_length=100)
    notes: str = Field(default="", max_length=4000)
    adjustments: list[ScoringAdjustment] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def unique_codes(self):
        if len({item.code.casefold() for item in self.items}) != len(self.items):
            raise ValueError("Mã mục barem trùng trong cùng một câu")
        if len({(rule.item_code, rule.when, rule.kind) for rule in self.adjustments}) != len(self.adjustments):
            raise ValueError("Quy tắc điều chỉnh điểm bị trùng")
        return self


class AssignmentInput(Input):
    title: str = Field(min_length=1, max_length=160)
    open_at: AwareDatetime
    due_at: AwareDatetime
    pass_score: Points
    max_attempts: int = Field(default=1, ge=1, le=20)
    allow_late: bool = False
    questions: list[RubricQuestion] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_schedule(self):
        self.open_at = self.open_at.astimezone(timezone.utc)
        self.due_at = self.due_at.astimezone(timezone.utc)
        if self.open_at >= self.due_at:
            raise ValueError("Hạn nộp phải sau giờ mở")
        if len({question.question_id for question in self.questions}) != len(self.questions):
            raise ValueError("Mỗi câu chỉ được chọn một lần")
        return self


class NewAssignment(AssignmentInput):
    class_id: UUID


class EditAssignment(AssignmentInput):
    expected_revision: int = Field(ge=1)


class RevisionRequest(Input):
    expected_revision: int = Field(ge=1)


class ReviseRubric(RevisionRequest):
    pass_score: Points
    questions: list[RubricQuestion] = Field(min_length=1, max_length=100)
    # Bài đã phát hành vẫn đổi được tên, giờ mở, hạn nộp, số lượt và nộp muộn (áp dụng khi phát hành bản mới).
    title: str | None = Field(default=None, min_length=1, max_length=160)
    open_at: AwareDatetime | None = None
    due_at: AwareDatetime | None = None
    max_attempts: int | None = Field(default=None, ge=1, le=20)
    allow_late: bool | None = None


class SnapshotQuestion(RubricQuestion):
    topic_id: UUID | None
    prompt_md: str
    answer_key: str
    max_score: Points


class Snapshot(AssignmentInput):
    questions: list[SnapshotQuestion] = Field(default_factory=list, max_length=100)

    def publication_errors(self) -> list[str]:
        errors = []
        if not self.questions:
            errors.append("Cần ít nhất một câu")
        if self.pass_score > sum((question.max_score for question in self.questions), Decimal(0)):
            errors.append("Điểm đạt vượt tổng điểm của bài")
        for position, question in enumerate(self.questions, start=1):
            total = sum((item.points for item in question.items), Decimal(0))
            if not question.items or total != question.max_score:
                errors.append(f"Câu {position}: tổng barem phải bằng {question.max_score} điểm")
            codes = {item.code for item in question.items}
            if any(rule.item_code not in codes or rule.points > question.max_score for rule in question.adjustments):
                errors.append(f"Câu {position}: quy tắc điểm phải dùng mục có thật và số điểm trong giới hạn câu")
        return errors
