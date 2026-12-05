from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import os
from collections import Counter

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import delete, func, insert, select, update

from workers.grading import scoring
from workers.grading.rubric import scoring_questions

from .assignment_schema import (
    AssignmentInput, EditAssignment, NewAssignment, RevisionRequest, ReviseRubric,
    Snapshot, SnapshotQuestion, assignments, versions,
)
from .auth import Actor, Teacher, User
from .catalog_schema import classes, memberships, question_set_sources, question_sets, questions
from .database import Database
from .document_render import RenderFailed, RenderUnavailable, office_kind, to_pdf


router = APIRouter(prefix="/assignments", tags=["assignments"])


def owned_filter(assignment_id: UUID, actor: User):
    return (
        (assignments.c.id == assignment_id)
        & assignments.c.class_id.in_(select(classes.c.id).where(classes.c.teacher_id == actor.id))
    )


def lock_assignment(assignment_id: UUID, actor: User, db: Database, expected_revision: int):
    # A write acquires the row lock on PostgreSQL and serializes writers on SQLite.
    row = db.execute(update(assignments).where(owned_filter(assignment_id, actor))
                     .values(revision=assignments.c.revision).returning(assignments)).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Không tìm thấy bài giao")
    if row["revision"] != expected_revision:
        raise HTTPException(409, "Bản nháp đã thay đổi. Hãy tải lại bài giao.")
    return row


def draft_snapshot(data: AssignmentInput, actor: User, db: Database) -> Snapshot:
    question_ids = [item.question_id for item in data.questions]
    sources = db.execute(
        select(questions).join(question_sets).where(
            questions.c.id.in_(question_ids), question_sets.c.teacher_id == actor.id,
        )
    ).mappings()
    by_id = {source["id"]: source for source in sources}
    if len(by_id) != len(question_ids):
        raise HTTPException(422, "Có câu hỏi không thuộc bộ đề của giáo viên")
    frozen_questions = []
    for item in data.questions:
        source = by_id[item.question_id]
        frozen_questions.append(SnapshotQuestion(
            **item.model_dump(), topic_id=source["topic_id"], prompt_md=source["prompt_md"],
            answer_key=source["answer_key"], max_score=source["max_score"],
        ))
    return Snapshot(**data.model_dump(exclude={"questions", "class_id", "expected_revision"}),
                    questions=frozen_questions)


def teacher_view(row):
    return {**dict(row), "publication_errors": Snapshot.model_validate(row["draft"]).publication_errors()}


def active_version_query():
    return select(versions, assignments.c.class_id).join(
        assignments, (assignments.c.id == versions.c.assignment_id)
        & (assignments.c.published_version == versions.c.version_no)
    )


def student_view(row):
    snapshot = Snapshot.model_validate(row["snapshot"])
    if snapshot.open_at > datetime.now(timezone.utc):
        return None
    visible = snapshot.model_dump(mode="json", exclude={"questions"})
    visible["questions"] = [
        item.model_dump(mode="json", include={"question_id", "topic_id", "prompt_md", "max_score"})
        for item in snapshot.questions
    ]
    return {"id": row["assignment_id"], "class_id": row["class_id"], "version_no": row["version_no"], **visible}


# Tệp đề gốc hiển thị được ngay trong trình duyệt (tệp Word/Excel… được đổi sang PDF).
VIEWABLE = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".webp": "image/webp"}


def source_of(question_ids, db: Database) -> dict | None:
    """Tệp đề gốc (chỉ tệp đề, không bao giờ là barem) của bộ đề chứa phần lớn các câu trong bài."""
    sets = Counter(db.scalars(select(questions.c.set_id).where(questions.c.id.in_([UUID(str(item)) for item in question_ids]))))
    for set_id, _ in sets.most_common():
        found = db.execute(select(question_set_sources.c.filename, question_set_sources.c.content).where(
            question_set_sources.c.set_id == set_id, question_set_sources.c.kind == "questions",
        )).mappings().one_or_none()
        if found is not None:
            extension = os.path.splitext(found["filename"].lower())[1]
            if extension in VIEWABLE or office_kind(found["filename"]) is not None:
                return dict(found)
    return None


def has_source(question_ids, db: Database) -> bool:
    sets = select(questions.c.set_id).where(questions.c.id.in_([UUID(str(item)) for item in question_ids]))
    names = db.scalars(select(question_set_sources.c.filename).where(
        question_set_sources.c.set_id.in_(sets), question_set_sources.c.kind == "questions"))
    return any(os.path.splitext(name.lower())[1] in VIEWABLE or office_kind(name) is not None for name in names)


def with_source(visible: dict, db: Database) -> dict:
    visible["has_source"] = has_source([item["question_id"] for item in visible["questions"]], db)
    return visible


@router.get("/{assignment_id}/source")
def assignment_source(assignment_id: UUID, actor: Actor, db: Database):
    """Tệp đề gốc giáo viên đã tải lên, để học sinh xem đúng như bản in (công thức, hình vẽ, bảng).

    Hàm thường (không async): FastAPI chạy ở luồng phụ, việc đổi PDF không chặn các yêu cầu khác.
    """
    visible = get_assignment(assignment_id, actor, db)
    question_ids = [item["question_id"] for item in (visible.get("draft") or visible)["questions"]]
    found = source_of(question_ids, db)
    if found is None:
        raise HTTPException(404, "Bài này không có tệp đề gốc để xem")
    extension = os.path.splitext(found["filename"].lower())[1]
    content, media = found["content"], VIEWABLE.get(extension)
    if media is None:
        try:
            content, media = to_pdf(content, found["filename"]), "application/pdf"
        except RenderUnavailable as error:
            raise HTTPException(503, "Máy chủ chưa hiển thị được tệp Word. Em xem đề ở phần bên dưới nhé.") from error
        except RenderFailed as error:
            raise HTTPException(422, str(error)) from error
    return Response(content, media_type=media, headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Content-Disposition": "inline",
    })


@router.post("", status_code=201)
def create_assignment(data: NewAssignment, actor: Teacher, db: Database):
    classroom = db.scalar(select(classes.c.id).where(
        classes.c.id == data.class_id, classes.c.teacher_id == actor.id,
    ))
    if classroom is None:
        raise HTTPException(404, "Không tìm thấy lớp")
    snapshot = draft_snapshot(data, actor, db)
    row = db.execute(insert(assignments).values(
        id=uuid4(), class_id=classroom, revision=1, published_version=0, draft=snapshot.model_dump(mode="json"),
    ).returning(assignments)).mappings().one()
    return teacher_view(row)


@router.get("")
def list_assignments(actor: Actor, db: Database):
    if actor.role == "teacher":
        query = select(assignments).join(classes).where(classes.c.teacher_id == actor.id)
        return [teacher_view(row) for row in db.execute(query.order_by(assignments.c.id)).mappings()]
    query = active_version_query().join(memberships, memberships.c.class_id == assignments.c.class_id).where(
        memberships.c.user_id == actor.id
    )
    return [with_source(visible, db) for row in db.execute(query).mappings()
            if (visible := student_view(row)) is not None]


@router.get("/{assignment_id}")
def get_assignment(assignment_id: UUID, actor: Actor, db: Database):
    if actor.role == "teacher":
        row = db.execute(select(assignments).where(owned_filter(assignment_id, actor))).mappings().one_or_none()
        if row is not None:
            return teacher_view(row)
    else:
        query = active_version_query().join(memberships, memberships.c.class_id == assignments.c.class_id).where(
            memberships.c.user_id == actor.id, assignments.c.id == assignment_id,
        )
        row = db.execute(query).mappings().one_or_none()
        if row is not None and (visible := student_view(row)) is not None:
            return with_source(visible, db)
    raise HTTPException(404, "Không tìm thấy bài giao")


def save_draft(assignment_id: UUID, revision: int, snapshot: Snapshot, db: Database):
    row = db.execute(update(assignments).where(assignments.c.id == assignment_id).values(
        draft=snapshot.model_dump(mode="json"), revision=revision + 1,
    ).returning(assignments)).mappings().one()
    return teacher_view(row)


@router.put("/{assignment_id}")
def edit_assignment(assignment_id: UUID, data: EditAssignment, actor: Teacher, db: Database):
    row = lock_assignment(assignment_id, actor, db, data.expected_revision)
    if row["published_version"]:
        raise HTTPException(409, "Bài đã phát hành. Hãy tạo bản nháp barem mới.")
    return save_draft(assignment_id, row["revision"], draft_snapshot(data, actor, db), db)


@router.get("/{assignment_id}/rubric/versions")
def list_versions(assignment_id: UUID, actor: Teacher, db: Database):
    if db.scalar(select(assignments.c.id).where(owned_filter(assignment_id, actor))) is None:
        raise HTTPException(404, "Không tìm thấy bài giao")
    return [dict(row) for row in db.execute(select(versions).where(
        versions.c.assignment_id == assignment_id,
    ).order_by(versions.c.version_no)).mappings()]


@router.post("/{assignment_id}/rubric/versions")
def revise_rubric(assignment_id: UUID, data: ReviseRubric, actor: Teacher, db: Database):
    row = lock_assignment(assignment_id, actor, db, data.expected_revision)
    if not row["published_version"]:
        raise HTTPException(409, "Hãy lưu barem trong bài giao nháp")
    current = Snapshot.model_validate(row["draft"])
    if [question.question_id for question in data.questions] != [
        question.question_id for question in current.questions
    ]:
        raise HTTPException(422, "Bản barem mới phải giữ nguyên danh sách và thứ tự câu")
    revised_questions = [
        {**question.model_dump(), **revision.model_dump()}
        for question, revision in zip(current.questions, data.questions, strict=True)
    ]
    settings = data.model_dump(include={"title", "open_at", "due_at", "max_attempts", "allow_late"}, exclude_none=True)
    try:
        snapshot = Snapshot.model_validate({
            **current.model_dump(), **settings, "questions": revised_questions, "pass_score": data.pass_score,
        })
    except ValidationError as error:
        raise HTTPException(422, [item["msg"] for item in error.errors()]) from error
    return save_draft(assignment_id, row["revision"], snapshot, db)


@router.delete("/{assignment_id}", status_code=204)
def delete_assignment(assignment_id: UUID, actor: Teacher, db: Database):
    """Xoá bài giao chưa có bài nộp nào (bài đã có học sinh nộp thì giữ lại để không mất điểm)."""
    from .submission_schema import submissions

    if db.scalar(select(assignments.c.id).where(owned_filter(assignment_id, actor))) is None:
        raise HTTPException(404, "Không tìm thấy bài giao")
    if db.scalar(select(func.count()).select_from(submissions).where(submissions.c.assignment_id == assignment_id)):
        raise HTTPException(409, "Bài giao đã có học sinh nộp bài nên không xoá được (để giữ điểm của các em). "
                                 "Bạn có thể đổi hạn nộp để đóng bài.")
    db.execute(delete(versions).where(versions.c.assignment_id == assignment_id))
    db.execute(delete(assignments).where(assignments.c.id == assignment_id))
    return Response(status_code=204)


@router.post("/{assignment_id}/publish")
def publish_assignment(assignment_id: UUID, data: RevisionRequest, actor: Teacher, db: Database):
    row = lock_assignment(assignment_id, actor, db, data.expected_revision)
    existing = db.execute(select(versions).where(
        versions.c.assignment_id == assignment_id, versions.c.draft_revision == row["revision"],
    )).mappings().one_or_none()
    if existing is not None:
        return dict(existing)
    snapshot = Snapshot.model_validate(row["draft"])
    if errors := snapshot.publication_errors():
        raise HTTPException(422, errors)
    version_no = row["published_version"] + 1
    published = db.execute(insert(versions).values(
        id=uuid4(), assignment_id=assignment_id, version_no=version_no, draft_revision=row["revision"],
        snapshot=snapshot.model_dump(mode="json"), published_at=datetime.now(timezone.utc),
    ).returning(versions)).mappings().one()
    db.execute(update(assignments).where(assignments.c.id == assignment_id).values(published_version=version_no))
    # Công thức và kiến thức liên quan cho học sinh ôn sau khi nộp: soạn ngay khi giao bài nếu bộ đề chưa có.
    from .set_import import ensure_notes
    ensure_notes([question.question_id for question in snapshot.questions], db)
    return dict(published)


class SavedPreviewInput(RevisionRequest):
    met_items: set[str] = Field(default_factory=set, max_length=10000)


class PreviewResult(BaseModel):
    question_scores: tuple[tuple[str, Decimal], ...]
    total: Decimal
    passed: bool | None
    review_reasons: tuple[str, ...]


@router.post("/{assignment_id}/rubric/preview")
def preview_saved(assignment_id: UUID, data: SavedPreviewInput, actor: Teacher, db: Database) -> PreviewResult:
    row = db.execute(select(assignments).where(owned_filter(assignment_id, actor))).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Không tìm thấy bài giao")
    if row["revision"] != data.expected_revision:
        raise HTTPException(409, "Bản nháp đã thay đổi. Hãy tải lại bài giao.")
    result = score_preview(Snapshot.model_validate(row["draft"]), data.met_items)
    return PreviewResult(
        question_scores=result.question_scores, total=result.total,
        passed=result.passed, review_reasons=result.review_reasons,
    )


def score_preview(snapshot: Snapshot, met_items: set[str]):
    if errors := snapshot.publication_errors():
        raise HTTPException(422, errors)
    questions_to_score = scoring_questions(snapshot)
    item_ids = {item.id for question in questions_to_score for item in question.items}
    if met_items - item_ids:
        raise HTTPException(422, "Có mục thử điểm không thuộc barem")
    return scoring.grade(
        questions_to_score,
        {item_id: scoring.Evidence("met" if item_id in met_items else "not_met", Decimal(1))
         for item_id in item_ids},
        {question.id: Decimal(1) for question in questions_to_score},
        pass_score=snapshot.pass_score,
    )
