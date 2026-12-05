from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import Field
from sqlalchemy import case, delete, insert, select, update

from workers.grading.preprocess import InvalidDocument, review_page

from .assignment_schema import Points, Snapshot, assignments, versions
from .auth import Actor, Teacher
from .catalog import Input
from .catalog_schema import classes
from .database import Database
from .grading_schema import grade_evidence, grading_examples, grading_runs, question_grades
from .review_results import automatic_result, latest_review, public_review
from .review_schema import ErrorCode, review_actions
from .submission_schema import grading_jobs, submission_files, submissions
from .submission_storage import storage
from .submissions import MAX_TOTAL_BYTES, digest_view, submission_result, visible_submission


router = APIRouter(tags=["review"])


class QuestionDecision(Input):
    question_id: UUID
    score: Points
    error_code: ErrorCode | None = None
    # Nhận xét, hướng dẫn sửa bài của giáo viên cho riêng câu này (học sinh xem cùng barem).
    comment: str = Field(default="", max_length=1000)


class ItemDecision(Input):
    question_id: UUID
    item_code: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    status: Literal["met", "not_met"]


class ReturnInput(Input):
    reason: str = Field(min_length=3, max_length=600)


class ReviewInput(Input):
    expected_revision: int = Field(ge=0)
    request_id: UUID
    reason: str = Field(min_length=3, max_length=1200)
    required_met: bool | None = None
    # Kết luận Đạt/Chưa đạt của giáo viên. Bỏ trống: tự tính theo điểm đạt và điều kiện bắt buộc.
    passed: bool | None = None
    # Lời nhắn chung gửi học sinh khi công bố điểm.
    feedback: str = Field(default="", max_length=2000)
    questions: list[QuestionDecision] = Field(min_length=1, max_length=100)
    # Giáo viên xác nhận từng mục barem đạt/chưa đạt; được lưu làm ví dụ cho AI ở các lần chấm sau.
    items: list[ItemDecision] = Field(default_factory=list, max_length=2000)


def save_examples(db, snapshot: Snapshot, run_id: UUID, submission_id: UUID, teacher_id: UUID,
                  decisions: list[ItemDecision]) -> None:
    """Ghi lại quyết định từng mục của giáo viên kèm trích đoạn bài làm AI đã tìm thấy. Duyệt lại thì thay bản cũ."""
    questions = {question.question_id: question for question in snapshot.questions}
    seen = set()
    for decision in decisions:
        question = questions.get(decision.question_id)
        if question is None or decision.item_code not in {item.code for item in question.items}:
            raise HTTPException(422, "Quyết định mục barem không khớp barem đã gắn")
        key = (decision.question_id, decision.item_code)
        if key in seen:
            raise HTTPException(422, "Một mục barem chỉ được xác nhận một lần")
        seen.add(key)
    db.execute(delete(grading_examples).where(grading_examples.c.submission_id == submission_id))
    if not decisions:
        return
    evidence = {
        (row["question_id"], row["item_code"]): row
        for row in db.execute(select(grade_evidence).where(grade_evidence.c.grading_run_id == run_id)).mappings()
    }
    clock = datetime.now(timezone.utc)
    rows = []
    for decision in decisions:
        question = questions[decision.question_id]
        criterion = next(item.description for item in question.items if item.code == decision.item_code)
        found = evidence.get((decision.question_id, decision.item_code))
        rows.append({
            "id": uuid4(), "teacher_id": teacher_id, "submission_id": submission_id,
            "question_id": decision.question_id, "item_code": decision.item_code,
            "prompt": question.prompt_md[:4000], "criterion": criterion,
            "excerpt": (found["excerpt"] if found else "")[:500], "status": decision.status,
            "ai_status": found["status"] if found else None, "created_at": clock,
        })
    db.execute(insert(grading_examples), rows)


@router.get("/review-queue")
def queue(
    actor: Teacher, db: Database, state: Literal["pending", "approved"] = "pending",
    limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0),
):
    # Bài AI đang chấm cũng hiện (chưa mở được) để giáo viên biết bài đã về.
    statuses = ("review", "graded", "queued", "grading") if state == "pending" else ("approved",)
    query = select(
        submissions.c.id, submissions.c.status, submissions.c.attempt_no, submissions.c.submitted_at,
        submissions.c.student_id, assignments.c.draft, classes.c.name.label("class_name"),
        grading_runs.c.total.label("ai_total"), grading_runs.c.passed.label("ai_passed"),
        grading_runs.c.review_reasons,
    ).select_from(submissions.join(assignments, submissions.c.assignment_id == assignments.c.id)
                  .join(classes, classes.c.id == assignments.c.class_id)
                  .outerjoin(grading_runs, grading_runs.c.submission_id == submissions.c.id)).where(
        classes.c.teacher_id == actor.id, submissions.c.status.in_(statuses),
    )
    candidates = db.execute(query.order_by(
        case((submissions.c.status == "review", 0), (submissions.c.status == "graded", 1), else_=2),
        submissions.c.submitted_at, submissions.c.id,
    ).limit(limit + 1).offset(offset)).mappings().all()
    return {
        "items": [{
            **{key: row[key] for key in row.keys() if key != "draft"}, "title": row["draft"]["title"],
            "max_total": str(sum(Decimal(str(item["max_score"])) for item in row["draft"]["questions"])),
            "final_total": (latest_review(row["id"], db) or {}).get("after_result", {}).get("total")
            if row["status"] == "approved" else None,
        } for row in candidates[:limit]],
        "next_offset": offset + limit if len(candidates) > limit else None,
    }


@router.get("/submissions/{submission_id}/review")
def details(submission_id: UUID, actor: Teacher, db: Database):
    row = visible_submission(submission_id, actor, db)
    current = submission_result(submission_id, actor, db)
    snapshot = db.scalar(select(versions.c.snapshot).where(versions.c.id == row["rubric_version_id"]))
    history = db.execute(select(review_actions).where(review_actions.c.submission_id == submission_id)
                         .order_by(review_actions.c.revision.desc())).mappings()
    items = db.execute(select(
        grading_examples.c.question_id, grading_examples.c.item_code, grading_examples.c.status,
    ).where(grading_examples.c.submission_id == submission_id)).mappings()
    return {
        "submission": digest_view(row, db), "result": current,
        "rubric": snapshot, "history": [public_review(action) for action in history],
        "item_decisions": [dict(item) for item in items],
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
            "comment": decided.comment.strip(),
        })
    passed = total >= snapshot.pass_score and required_met if data.passed is None else data.passed
    after = {"questions": scores, "total": str(total), "passed": passed, "required_met": required_met,
             "passed_by_teacher": data.passed is not None, "feedback": data.feedback.strip()}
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
    save_examples(db, snapshot, run["id"], submission_id, actor.id, data.items)
    db.execute(update(submissions).where(submissions.c.id == submission_id).values(status="approved"))
    from .set_import import ensure_notes
    ensure_notes([question.question_id for question in snapshot.questions], db)
    return public_review(action)


@router.post("/submissions/{submission_id}/regrade")
def regrade(submission_id: UUID, actor: Teacher, db: Database):
    """Cho AI chấm lại bài (ví dụ lần trước dịch vụ AI bận). Kết quả cũ của AI được xoá; bài đã duyệt thì không chấm lại."""
    assignment_ids = select(assignments.c.id).join(classes).where(classes.c.teacher_id == actor.id)
    row = db.execute(update(submissions).where(
        submissions.c.id == submission_id, submissions.c.assignment_id.in_(assignment_ids),
        submissions.c.status.in_(("review", "graded")),
    ).values(status="queued").returning(submissions)).mappings().one_or_none()
    if row is None:
        raise HTTPException(409, "Chỉ chấm lại được bài đang chờ duyệt, chưa duyệt")
    run = db.scalar(select(grading_runs.c.id).where(grading_runs.c.submission_id == submission_id))
    if run is not None:
        db.execute(delete(question_grades).where(question_grades.c.grading_run_id == run))
        db.execute(delete(grade_evidence).where(grade_evidence.c.grading_run_id == run))
        db.execute(update(grading_runs).where(grading_runs.c.id == run).values(
            status="retry", attempts=0, total=None, passed=None, review_reasons=[],
            lease_token=None, lease_until=None, finished_at=None,
        ))
    db.execute(delete(grading_jobs).where(grading_jobs.c.submission_id == submission_id))
    db.execute(insert(grading_jobs).values(submission_id=submission_id, next_attempt_at=datetime.now(timezone.utc)))
    return digest_view(row, db)


@router.post("/submissions/{submission_id}/return")
def return_for_resubmission(submission_id: UUID, data: ReturnInput, actor: Teacher, db: Database):
    """Trả bài cho học sinh nộp lại khi ảnh không đọc được. Lượt này không tính vào số lượt, hạn nộp vẫn áp dụng."""
    assignment_ids = select(assignments.c.id).join(classes).where(classes.c.teacher_id == actor.id)
    row = db.execute(update(submissions).where(
        submissions.c.id == submission_id, submissions.c.assignment_id.in_(assignment_ids),
        submissions.c.status.in_(("review", "graded")),
    ).values(status="returned", return_reason=data.reason).returning(submissions)).mappings().one_or_none()
    if row is None:
        raise HTTPException(409, "Chỉ trả lại được bài đang chờ duyệt hoặc có điểm tạm tính, chưa duyệt")
    db.execute(delete(grading_examples).where(grading_examples.c.submission_id == submission_id))
    return digest_view(row, db)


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
