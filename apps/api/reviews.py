from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import Field
from sqlalchemy import case, insert, select, update

from workers.grading.preprocess import InvalidDocument, review_page

from .assignment_schema import Points, Snapshot, assignments, versions
from .auth import Actor, Teacher
from .catalog import Input
from .catalog_schema import classes
from .database import Database
from .grading_schema import grading_runs
from .review_results import automatic_result, latest_review, public_review
from .review_schema import ErrorCode, review_actions
from .submission_schema import submission_files, submissions
from .submission_storage import storage
from .submissions import MAX_TOTAL_BYTES, digest_view, result, visible_submission


router = APIRouter(tags=["review"])


class QuestionDecision(Input):
    question_id: UUID
    score: Points
    error_code: ErrorCode | None = None


class ReviewInput(Input):
    expected_revision: int = Field(ge=0)
    request_id: UUID
    reason: str = Field(min_length=3, max_length=1200)
    required_met: bool | None = None
    questions: list[QuestionDecision] = Field(min_length=1, max_length=100)


@router.get("/review-queue")
def queue(
    actor: Teacher, db: Database, state: Literal["pending", "approved"] = "pending",
    limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0),
):
    statuses = ("review", "graded") if state == "pending" else ("approved",)
    query = select(
        submissions.c.id, submissions.c.status, submissions.c.attempt_no, submissions.c.submitted_at,
        submissions.c.student_id, assignments.c.draft, classes.c.name.label("class_name"),
    ).select_from(submissions.join(assignments, submissions.c.assignment_id == assignments.c.id)
                  .join(classes, classes.c.id == assignments.c.class_id)).where(
        classes.c.teacher_id == actor.id, submissions.c.status.in_(statuses),
    )
    candidates = db.execute(query.order_by(
        case((submissions.c.status == "review", 0), else_=1), submissions.c.submitted_at, submissions.c.id,
    ).limit(limit + 1).offset(offset)).mappings().all()
    return {
        "items": [{**{key: row[key] for key in row.keys() if key != "draft"}, "title": row["draft"]["title"]}
                  for row in candidates[:limit]],
        "next_offset": offset + limit if len(candidates) > limit else None,
    }


@router.get("/submissions/{submission_id}/review")
def details(submission_id: UUID, actor: Teacher, db: Database):
    row = visible_submission(submission_id, actor, db)
    current = result(submission_id, actor, db)
    snapshot = db.scalar(select(versions.c.snapshot).where(versions.c.id == row["rubric_version_id"]))
    history = db.execute(select(review_actions).where(review_actions.c.submission_id == submission_id)
                         .order_by(review_actions.c.revision.desc())).mappings()
    return {
        "submission": digest_view(row, db), "result": current,
        "rubric": snapshot, "history": [public_review(action) for action in history],
    }


@router.post("/submissions/{submission_id}/review")
def approve(submission_id: UUID, data: ReviewInput, actor: Teacher, db: Database):
    assignment_ids = select(assignments.c.id).join(classes).where(classes.c.teacher_id == actor.id)
    row = db.execute(update(submissions).where(
        submissions.c.id == submission_id, submissions.c.assignment_id.in_(assignment_ids),
        submissions.c.status != "draft",
    ).values(status=submissions.c.status).returning(submissions)).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Không tìm thấy bài nộp")
    if row["status"] not in ("review", "graded", "approved"):
        raise HTTPException(409, "Bài chưa sẵn sàng để duyệt")
    request_body = data.model_dump(mode="json", exclude={"request_id"})
    existing = db.execute(select(review_actions).where(
        review_actions.c.submission_id == submission_id, review_actions.c.request_id == data.request_id,
    )).mappings().one_or_none()
    if existing is not None:
        if existing["request_body"] != request_body:
            raise HTTPException(409, "Mã duyệt đã dùng với nội dung khác")
        return public_review(existing)
    previous = latest_review(submission_id, db)
    revision = previous["revision"] if previous else 0
    if revision != data.expected_revision:
        raise HTTPException(409, "Kết quả đã thay đổi. Mở lại bài trước khi duyệt.")

    snapshot = Snapshot.model_validate(db.scalar(select(versions.c.snapshot).where(
        versions.c.id == row["rubric_version_id"],
    )))
    run = db.execute(select(grading_runs).where(grading_runs.c.submission_id == submission_id)).mappings().one()
    before = previous["after_result"] if previous else automatic_result(run, db)
    by_question = {item.question_id: item for item in data.questions}
    if len(by_question) != len(data.questions) or by_question.keys() != {q.question_id for q in snapshot.questions}:
        raise HTTPException(422, "Cần đúng một điểm cho mỗi câu trong barem đã gắn")
    has_required = any(item.required for question in snapshot.questions for item in question.items)
    if has_required and data.required_met is None:
        raise HTTPException(422, "Cần xác nhận điều kiện bắt buộc của barem")
    required_met = data.required_met if has_required else True
    scores = []
    total = Decimal("0.00")
    for position, question in enumerate(snapshot.questions, 1):
        decided = by_question[question.question_id]
        if decided.score > question.max_score:
            raise HTTPException(422, f"Điểm câu {position} vượt điểm tối đa")
        score = decided.score.quantize(Decimal(".01"))
        total += score
        scores.append({
            "question_id": str(question.question_id), "position": position,
            "score": str(score), "maximum": str(question.max_score), "error_code": decided.error_code,
        })
    passed = total >= snapshot.pass_score and required_met
    after = {"questions": scores, "total": str(total), "passed": passed, "required_met": required_met}
    changed = (
        {item["question_id"]: Decimal(item["score"]) for item in before["questions"]}
        != {item["question_id"]: Decimal(item["score"]) for item in scores}
        or (before["passed"] is not None and before["passed"] != passed)
    )
    action = db.execute(insert(review_actions).values(
        id=uuid4(), submission_id=submission_id, grading_run_id=run["id"], teacher_id=actor.id,
        revision=revision + 1, request_id=data.request_id, action="adjust" if changed else "confirm",
        reason=data.reason, before_result=before, after_result=after, request_body=request_body,
        created_at=datetime.now(timezone.utc),
    ).returning(review_actions)).mappings().one()
    db.execute(update(submissions).where(submissions.c.id == submission_id).values(status="approved"))
    return public_review(action)


@router.get("/submissions/{submission_id}/pages/{page}")
def page_image(submission_id: UUID, page: int, actor: Actor, db: Database):
    visible_submission(submission_id, actor, db)
    if page < 1:
        raise HTTPException(404, "Không tìm thấy trang bài")
    files = db.execute(select(submission_files).where(
        submission_files.c.submission_id == submission_id, submission_files.c.position.is_not(None),
    ).order_by(submission_files.c.position)).mappings()
    index = page - 1
    for file in files:
        if index < file["page_count"]:
            content = storage().read(file["storage_key"], MAX_TOTAL_BYTES, exact=False)
            try:
                image = review_page(content, file["mime"], index)
            except InvalidDocument as error:
                raise HTTPException(422, "Không đọc được trang bài") from error
            return Response(image, media_type="image/jpeg", headers={
                "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
            })
        index -= file["page_count"]
    raise HTTPException(404, "Không tìm thấy trang bài")
