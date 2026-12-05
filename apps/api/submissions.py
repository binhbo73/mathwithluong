import hmac
import time
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field, field_validator
from sqlalchemy import delete, func, insert, select, update
from starlette.concurrency import run_in_threadpool

from .assignment_schema import Snapshot, assignments, versions
from .auth import Actor, User
from .catalog import Input
from .catalog_schema import classes, memberships, questions as bank_questions
from .database import Database
from .grading_schema import grade_evidence, grading_examples, grading_runs
from .review_results import automatic_result, latest_review, public_review
from .submission_files import MAX_BYTES, MAX_PAGES, InvalidFile, check_file
from .submission_scan import scan_upload
from .submission_schema import grading_jobs, submission_files, submissions
from .submission_storage import LocalStorage, staging_key, storage


router = APIRouter(prefix="/submissions", tags=["submissions"])
MAX_FILES = 10
MAX_RESERVATIONS = 30
MAX_TOTAL_BYTES = 40 * 1024 * 1024


def now() -> datetime:
    return datetime.now(timezone.utc)


class StartInput(Input):
    assignment_id: UUID
    request_id: UUID


class FileInput(Input):
    client_id: UUID
    mime: Literal["image/jpeg", "image/png", "application/pdf"]
    size_bytes: int = Field(ge=1, le=MAX_BYTES)


class SubmitInput(Input):
    file_ids: list[UUID] = Field(min_length=1, max_length=MAX_FILES)

    @field_validator("file_ids")
    @classmethod
    def unique_files(cls, ids: list[UUID]) -> list[UUID]:
        if len(set(ids)) != len(ids):
            raise ValueError("Danh sách tệp có mục trùng")
        return ids


def check_window(snapshot: dict, timestamp: datetime) -> None:
    policy = Snapshot.model_validate(snapshot)
    if timestamp < policy.open_at:
        raise HTTPException(409, "Bài giao chưa mở")
    if timestamp > policy.due_at and not policy.allow_late:
        raise HTTPException(409, "Bài giao đã hết hạn")


def digest_view(row, db: Database):
    version = db.scalar(select(versions.c.version_no).where(versions.c.id == row["rubric_version_id"]))
    files = db.execute(select(
        submission_files.c.id, submission_files.c.mime, submission_files.c.size_bytes,
        submission_files.c.position, submission_files.c.page_count,
    ).where(
        submission_files.c.submission_id == row["id"], submission_files.c.position.is_not(None),
    ).order_by(submission_files.c.position)).mappings()
    result = {key: row[key] for key in (
        "id", "assignment_id", "rubric_version_id", "attempt_no", "submitted_at", "status",
    )}
    result["version_no"] = version
    result["files"] = [dict(item) for item in files]
    if row["status"] == "returned":
        result["return_reason"] = row["return_reason"]
    if row["status"] == "queued":
        sent = db.scalar(select(grading_jobs.c.dispatched_at).where(grading_jobs.c.submission_id == row["id"]))
        result["queue_status"] = "dispatched" if sent is not None else "pending"
    return result


# Lượt không tính vào số lượt nộp: giáo viên trả lại, hoặc học sinh rút về để sửa trước khi có điểm.
NOT_COUNTED = ("returned", "withdrawn")
# Học sinh được rút bài để sửa khi bài chưa có điểm hiện cho em (đang chờ chấm, đang chấm, chờ giáo viên duyệt).
WITHDRAWABLE = ("queued", "grading", "review")


def owned(actor: User):
    return submissions.c.student_id == actor.id


def lock_submission(submission_id: UUID, actor: User, db: Database):
    row = db.execute(update(submissions).where(
        submissions.c.id == submission_id, owned(actor), submissions.c.status != "deleting",
    ).values(status=submissions.c.status).returning(submissions)).mappings().one_or_none()
    if row is None or actor.role != "student":
        raise HTTPException(404, "Không tìm thấy bài nộp")
    return row


@router.post("")
def start(data: StartInput, actor: Actor, db: Database):
    if actor.role != "student":
        raise HTTPException(403, "Cần quyền học sinh")
    # Serialize attempts with both other starts and publication of a new rubric.
    assignment = db.execute(update(assignments).where(
        assignments.c.id == data.assignment_id,
        assignments.c.published_version > 0,
        assignments.c.class_id.in_(select(memberships.c.class_id).where(memberships.c.user_id == actor.id)),
    ).values(revision=assignments.c.revision).returning(assignments)).mappings().one_or_none()
    if assignment is None:
        raise HTTPException(404, "Không tìm thấy bài giao đã phát hành")
    previous = select(submissions).where(
        submissions.c.assignment_id == data.assignment_id, owned(actor),
    )
    retry = db.execute(previous.where(submissions.c.request_id == data.request_id)).mappings().one_or_none()
    if retry is not None:
        if retry["status"] == "deleting":
            raise HTTPException(404, "Không tìm thấy bài nộp")
        return digest_view(retry, db)
    version = db.execute(select(versions).where(
        versions.c.assignment_id == data.assignment_id,
        versions.c.version_no == assignment["published_version"],
    )).mappings().one()
    check_window(version["snapshot"], now())
    last = db.execute(previous.order_by(submissions.c.attempt_no.desc()).limit(1)).mappings().first()
    if last is not None and last["status"] == "draft":
        raise HTTPException(409, "Đã có lượt nộp đang soạn. Hãy mở lại lượt đó.")
    number = 1 if last is None else last["attempt_no"] + 1
    # Lượt giáo viên trả lại (ảnh không đọc được) và lượt học sinh tự rút để sửa không tính vào số lượt.
    used = db.scalar(select(func.count()).select_from(submissions).where(
        submissions.c.assignment_id == data.assignment_id, owned(actor), submissions.c.status.not_in(NOT_COUNTED),
    ))
    if used >= version["snapshot"]["max_attempts"]:
        raise HTTPException(409, "Đã hết lượt nộp")
    row = db.execute(insert(submissions).values(
        id=uuid4(), assignment_id=data.assignment_id, rubric_version_id=version["id"],
        student_id=actor.id, request_id=data.request_id, attempt_no=number, status="draft",
    ).returning(submissions)).mappings().one()
    return digest_view(row, db)


@router.get("")
def list_submissions(assignment_id: UUID, actor: Actor, db: Database):
    if actor.role != "student":
        raise HTTPException(403, "Cần quyền học sinh")
    rows = db.execute(select(submissions).where(
        submissions.c.assignment_id == assignment_id, owned(actor),
        submissions.c.status != "deleting",
    ).order_by(submissions.c.attempt_no.desc())).mappings().all()
    return [digest_view(row, db) for row in rows]


def visible_submission(submission_id: UUID, actor: User, db: Database):
    query = select(submissions).where(submissions.c.id == submission_id, submissions.c.status != "deleting")
    if actor.role == "teacher":
        query = query.join(assignments, assignments.c.id == submissions.c.assignment_id).join(
            classes, classes.c.id == assignments.c.class_id,
        ).where(classes.c.teacher_id == actor.id, submissions.c.status != "draft")
    else:
        query = query.where(owned(actor))
    row = db.execute(query).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Không tìm thấy bài nộp")
    return row


@router.post("/{submission_id}/withdraw")
def withdraw(submission_id: UUID, actor: Actor, db: Database):
    """Học sinh rút bài đã nộp để sửa và nộp lại. Chỉ khi chưa có điểm và còn hạn; lượt rút không tính vào số lượt.

    Máy chấm chỉ xử lý bài ở trạng thái chờ chấm/đang chấm, nên bài đã rút sẽ không bị ghi điểm nữa.
    """
    row = lock_submission(submission_id, actor, db)
    if row["status"] not in WITHDRAWABLE:
        raise HTTPException(409, "Chỉ sửa được bài đang chờ chấm hoặc chờ thầy cô duyệt, chưa có điểm")
    snapshot = db.scalar(select(versions.c.snapshot).where(versions.c.id == row["rubric_version_id"]))
    check_window(snapshot, now())
    db.execute(delete(grading_jobs).where(grading_jobs.c.submission_id == submission_id))
    changed = db.execute(update(submissions).where(submissions.c.id == submission_id).values(status="withdrawn")
                         .returning(submissions)).mappings().one()
    return digest_view(changed, db)


@router.get("/{submission_id}/status")
def status(submission_id: UUID, actor: Actor, db: Database):
    row = visible_submission(submission_id, actor, db)
    return digest_view(row, db)


@router.get("/{submission_id}/result")
def result(submission_id: UUID, actor: Actor, db: Database):
    """Điểm kèm kết quả từng mục barem và kiến thức liên quan, để học sinh xem lại bài."""
    found = submission_result(submission_id, actor, db)
    row = visible_submission(submission_id, actor, db)
    run = db.execute(select(grading_runs).where(grading_runs.c.submission_id == submission_id)).mappings().one()
    attach_breakdown(found, row, run, actor, db)
    return found


def submission_result(submission_id: UUID, actor: User, db: Database) -> dict:
    """Điểm của lượt nộp (tự chấm hoặc đã duyệt). Dùng cho tệp xuất dữ liệu và trang duyệt bài."""
    row = visible_submission(submission_id, actor, db)
    if row["status"] not in ("graded", "approved") and not (row["status"] == "review" and actor.role == "teacher"):
        raise HTTPException(409, "Chưa có kết quả được phép hiển thị")
    run = db.execute(select(grading_runs).where(grading_runs.c.submission_id == submission_id)).mappings().one()
    automatic = automatic_result(run, db)
    final = latest_review(submission_id, db) if row["status"] == "approved" else None
    scores = final["after_result"] if final else automatic
    # Bản chép bài của AI luôn lấy từ lần chấm máy, kể cả khi điểm đã được giáo viên duyệt lại.
    transcripts = {item["question_id"]: item.get("transcript") for item in automatic["questions"]}
    result = {
        "submission_id": submission_id, "rubric_version_id": row["rubric_version_id"],
        "status": row["status"], "total": scores["total"], "passed": scores["passed"],
        "questions": [{**item, "transcript": transcripts.get(item["question_id"])} for item in scores["questions"]],
    }
    if actor.role == "teacher":
        result["review_reasons"] = run["review_reasons"]
        if final is not None:
            result["review"] = public_review(final)
        result["audit"] = {key: run[key] for key in (
            "id", "attempts", "provider", "model", "prompt_version", "preprocess_version",
            "scoring_version", "input_hash", "crop_top_fraction", "provider_calls", "started_at", "finished_at",
        )}
        result["evidence"] = [dict(item) for item in db.execute(select(grade_evidence).where(
            grade_evidence.c.grading_run_id == run["id"]
        )).mappings()]
    return result


def attach_breakdown(result: dict, row, run, actor: User, db: Database) -> None:
    """Thêm cho mỗi câu: kết quả từng mục barem (đạt/chưa đạt) và kiến thức liên quan do AI soạn sẵn.

    Nội dung mục barem và đáp án chỉ hiện khi học sinh đã hết lượt nộp hoặc đã quá hạn, để học sinh còn lượt không
    chép barem rồi nộp lại. Giáo viên luôn thấy đủ.
    """
    snapshot = Snapshot.model_validate(db.scalar(select(versions.c.snapshot).where(
        versions.c.id == row["rubric_version_id"])))
    statuses = {(item["question_id"], item["item_code"]): item["status"] for item in db.execute(select(
        grade_evidence.c.question_id, grade_evidence.c.item_code, grade_evidence.c.status,
    ).where(grade_evidence.c.grading_run_id == run["id"])).mappings()}
    if row["status"] == "approved":
        # Giáo viên đã xác nhận từng mục khi duyệt: dùng kết luận của giáo viên.
        final = latest_review(row["id"], db)
        result["feedback"] = (final["after_result"].get("feedback") or None) if final else None
        statuses.update({(item["question_id"], item["item_code"]): item["status"] for item in db.execute(select(
            grading_examples.c.question_id, grading_examples.c.item_code, grading_examples.c.status,
        ).where(grading_examples.c.submission_id == row["id"])).mappings()})
    if actor.role == "teacher" or row["status"] == "approved":
        # Giáo viên đã duyệt: công bố đầy đủ barem, đáp án và hướng dẫn cho học sinh.
        reveal = True
    else:
        used = db.scalar(select(func.count()).select_from(submissions).where(
            submissions.c.assignment_id == row["assignment_id"], submissions.c.student_id == row["student_id"],
            submissions.c.status.not_in((*NOT_COUNTED, "draft")),
        ))
        reveal = used >= snapshot.max_attempts or now() > snapshot.due_at
    notes = {str(item["id"]): item["study_notes"] for item in db.execute(select(
        bank_questions.c.id, bank_questions.c.study_notes,
    ).where(bank_questions.c.id.in_([question.question_id for question in snapshot.questions]))).mappings()}
    by_id = {str(question.question_id): question for question in snapshot.questions}
    result["reveal"] = reveal
    for entry in result["questions"]:
        question = by_id.get(str(entry["question_id"]))
        if question is None:
            continue
        entry["items"] = [{
            "code": item.code, "points": str(item.points), "required": item.required,
            "status": statuses.get((question.question_id, item.code), "uncertain"),
            "description": item.description if reveal else None,
        } for item in question.items]
        entry["answer_key"] = question.answer_key if reveal else None
        entry["study_notes"] = notes.get(str(question.question_id))


@router.post("/{submission_id}/files/presign")
def presign(submission_id: UUID, data: FileInput, actor: Actor, db: Database):
    submission = lock_submission(submission_id, actor, db)
    if submission["status"] != "draft":
        raise HTTPException(409, "Lượt nộp đã được gửi")
    snapshot = db.scalar(select(versions.c.snapshot).where(versions.c.id == submission["rubric_version_id"]))
    check_window(snapshot, now())
    query = select(submission_files).where(submission_files.c.submission_id == submission_id)
    reserved = db.execute(query.where(submission_files.c.client_id == data.client_id)).mappings().one_or_none()
    if reserved is not None:
        if (reserved["mime"], reserved["size_bytes"]) != (data.mime, data.size_bytes):
            raise HTTPException(409, "Mã tệp đã được dùng cho tệp có định dạng hoặc kích thước khác")
        file_id = reserved["id"]
    else:
        count = db.scalar(select(func.count()).select_from(query.subquery()))
        if count >= MAX_RESERVATIONS:
            raise HTTPException(409, "Lượt nộp đã đạt giới hạn tệp chuẩn bị")
        file_id = uuid4()
        db.execute(insert(submission_files).values(
            id=file_id, submission_id=submission_id, **data.model_dump(),
        ))
    return {"id": file_id, "upload_url": storage().presign(file_id, data.mime, data.size_bytes), "mime": data.mime}


@router.put("/upload/{file_id}", status_code=204)
async def local_upload(file_id: UUID, expires: int, signature: str, request: Request, db: Database):
    target = storage()
    if (
        not isinstance(target, LocalStorage) or expires <= time.time()
        or not hmac.compare_digest(signature.encode(), target.signature(file_id, expires).encode())
    ):
        raise HTTPException(403, "Liên kết tải tệp không hợp lệ hoặc đã hết hạn")
    file = db.execute(select(submission_files).join(submissions).where(
        submission_files.c.id == file_id, submissions.c.status == "draft",
    )).mappings().one_or_none()
    if file is None:
        raise HTTPException(404, "Không tìm thấy yêu cầu tải tệp")
    if request.headers.get("content-type") != file["mime"]:
        raise HTTPException(415, "Loại tệp không khớp yêu cầu tải lên")
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > file["size_bytes"]:
            raise HTTPException(413, "Tệp tải lên vượt kích thước đăng ký")
        content.extend(chunk)
    if len(content) != file["size_bytes"]:
        raise HTTPException(422, "Tệp tải lên chưa đủ")
    await run_in_threadpool(target.put, staging_key(file_id), bytes(content), file["mime"])
    return Response(status_code=204)


@router.post("/{submission_id}/submit")
def submit(submission_id: UUID, data: SubmitInput, actor: Actor, db: Database):
    row = lock_submission(submission_id, actor, db)
    if row["status"] != "draft":
        previous = digest_view(row, db)
        if [file["id"] for file in previous["files"]] != data.file_ids:
            raise HTTPException(409, "Lượt nộp đã được gửi với danh sách tệp khác")
        return previous

    submitted_at = now()
    snapshot = db.scalar(select(versions.c.snapshot).where(versions.c.id == row["rubric_version_id"]))
    check_window(snapshot, submitted_at)
    files = db.execute(select(submission_files).where(
        submission_files.c.submission_id == submission_id, submission_files.c.id.in_(data.file_ids),
    )).mappings()
    by_id = {file["id"]: file for file in files}
    if len(by_id) != len(data.file_ids):
        raise HTTPException(422, "Có tệp không thuộc lượt nộp")
    if sum(file["size_bytes"] for file in by_id.values()) > MAX_TOTAL_BYTES:
        raise HTTPException(413, "Tổng dung lượng bài vượt 40 MiB")

    bucket = storage()
    checked = []
    digests = set()
    pages = total_bytes = 0
    for position, file_id in enumerate(data.file_ids, start=1):
        file = by_id[file_id]
        uploaded = bucket.get_uploaded(file_id, file["size_bytes"])
        scan_upload(uploaded)
        try:
            validated = check_file(uploaded, file["mime"])
        except InvalidFile as error:
            raise HTTPException(422, f"Tệp {position}: {error}") from error
        if validated.digest in digests:
            raise HTTPException(422, "Bài nộp có tệp trùng nội dung")
        digests.add(validated.digest)
        pages += validated.page_count
        total_bytes += len(validated.content)
        if pages > MAX_PAGES or total_bytes > MAX_TOTAL_BYTES:
            raise HTTPException(413, "Bài nộp vượt 30 trang hoặc 40 MiB sau chuẩn hóa")
        checked.append((file, validated))

    for position, (file, validated) in enumerate(checked, start=1):
        file_id = file["id"]
        # The browser can still write to staging while its link is valid.
        # Workers only ever read the separate, validated object.
        key = f"sealed/{submission_id}/{file_id}-{validated.digest}"
        bucket.put(key, validated.content, file["mime"])
        db.execute(update(submission_files).where(submission_files.c.id == file_id).values(
            storage_key=key, sha256=validated.digest, position=position, page_count=validated.page_count,
        ))
    db.execute(insert(grading_jobs).values(submission_id=submission_id, next_attempt_at=submitted_at))
    queued = db.execute(update(submissions).where(submissions.c.id == submission_id)
                        .values(status="queued", submitted_at=submitted_at).returning(submissions)).mappings().one()
    return digest_view(queued, db)
