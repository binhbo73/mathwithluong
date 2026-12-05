import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from celery import Celery
from fastapi import HTTPException
from sqlalchemy import insert, select, update
from sqlalchemy.engine import Engine

from apps.api.assignment_schema import Snapshot, versions
from apps.api.database import database_engine
from apps.api.grading_schema import grade_evidence, grading_runs, question_grades
from apps.api.submission_schema import grading_jobs, submission_files, submissions
from apps.api.submission_storage import storage

from .dispatch import QUEUE_NAME, TASK_NAME
from .examples import retrieve
from .pipeline import Evaluation, extract
from .preprocess import PREPROCESS_VERSION, InvalidDocument, prepare
from .providers import PROMPT_VERSION, ProviderError
from .scoring import SCORING_VERSION


LEASE = timedelta(minutes=10)
MAX_ATTEMPTS = 3
# Dịch vụ AI bận/hết lượt tạm thời: tự chấm lại nhiều lần (giãn dần tới 10 phút, tổng khoảng 1 giờ) thay vì
# chuyển ngay cho giáo viên chấm tay.
BUSY_ATTEMPTS = 10
BUSY_CODES = {"ocr_unavailable"}
MAX_BACKOFF_SECONDS = 600
MAX_SEALED_BYTES = 40 * 1024 * 1024
logger = logging.getLogger(__name__)

app = Celery("mathwithluong", broker=os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0"))
app.conf.update(
    task_routes={TASK_NAME: {"queue": QUEUE_NAME}},
    worker_prefetch_multiplier=1,
    broker_transport_options={"visibility_timeout": 900},
)


def now() -> datetime:
    return datetime.now(timezone.utc)


def utc(timestamp: datetime) -> datetime:
    return timestamp.replace(tzinfo=timezone.utc) if timestamp.tzinfo is None else timestamp.astimezone(timezone.utc)


def lock_submission(db, submission_id: UUID):
    return db.execute(update(submissions).where(
        submissions.c.id == submission_id, submissions.c.status.in_(("queued", "grading")),
    ).values(status=submissions.c.status).returning(submissions)).mappings().one_or_none()


@dataclass(frozen=True)
class Work:
    submission_id: UUID
    run_id: UUID
    lease_token: UUID
    attempts: int
    snapshot: dict
    files: list[dict]
    audit: dict


def claim(engine: Engine, submission_id: UUID) -> Work | None:
    with engine.begin() as db:
        submission = lock_submission(db, submission_id)
        if submission is None:
            return None
        clock = now()
        run = db.execute(select(grading_runs).where(grading_runs.c.submission_id == submission_id)).mappings().one_or_none()
        if run is not None:
            if run["lease_until"] is not None and utc(run["lease_until"]) > clock:
                return None
            if run["status"] == "retry":
                due = db.scalar(select(grading_jobs.c.next_attempt_at).where(grading_jobs.c.submission_id == submission_id))
                if due is not None and utc(due) > clock:
                    return None
            if run["attempts"] >= (BUSY_ATTEMPTS if run["status"] == "retry" else MAX_ATTEMPTS):
                db.execute(update(grading_runs).where(grading_runs.c.id == run["id"]).values(
                    status="review", lease_token=None, lease_until=None, finished_at=clock,
                    review_reasons=["worker_interrupted"],
                ))
                db.execute(update(submissions).where(submissions.c.id == submission_id).values(status="review"))
                return None

        lease_token = uuid4()
        run_id = uuid4() if run is None else run["id"]
        attempts = 1 if run is None else run["attempts"] + 1
        fields = {
            "status": "running", "attempts": attempts,
            "lease_token": lease_token, "lease_until": clock + LEASE, "review_reasons": [],
            "prompt_version": PROMPT_VERSION, "preprocess_version": PREPROCESS_VERSION, "scoring_version": SCORING_VERSION,
        }
        if run is None:
            db.execute(insert(grading_runs).values(
                **fields, id=run_id, submission_id=submission_id, rubric_version_id=submission["rubric_version_id"],
                provider_calls=[], started_at=clock,
            ))
        else:
            db.execute(update(grading_runs).where(grading_runs.c.id == run_id).values(**fields))
        db.execute(update(submissions).where(submissions.c.id == submission_id).values(status="grading"))
        snapshot = db.scalar(select(versions.c.snapshot).where(versions.c.id == submission["rubric_version_id"]))
        files = db.execute(select(submission_files).where(
            submission_files.c.submission_id == submission_id, submission_files.c.position.is_not(None),
        ).order_by(submission_files.c.position)).mappings()
        audit = {key: run[key] if run else None for key in ("provider", "model", "input_hash", "crop_top_fraction")}
        audit["provider_calls"] = list(run["provider_calls"]) if run else []
        return Work(submission_id, run_id, lease_token, attempts, snapshot, [dict(file) for file in files], audit)


def complete(
    engine: Engine, work: Work, evaluation: Evaluation | None, reasons: list[str], *, retry: bool = False,
) -> None:
    with engine.begin() as db:
        if lock_submission(db, work.submission_id) is None:
            return
        clock = now()
        submission_status = "queued" if retry else "review" if reasons else "graded"
        result = evaluation.result if evaluation else None
        changed = db.execute(update(grading_runs).where(
            grading_runs.c.id == work.run_id, grading_runs.c.lease_token == work.lease_token,
        ).values(
            **work.audit, status="retry" if retry else submission_status,
            review_reasons=reasons, lease_token=None, lease_until=None,
            total=result.total if result else None,
            passed=result.passed if result and not reasons else None,
            finished_at=None if retry else clock,
        ))
        if not changed.rowcount:
            return
        if result:
            maxima = {question["question_id"]: question["max_score"] for question in work.snapshot["questions"]}
            db.execute(insert(question_grades), [{
                "grading_run_id": work.run_id, "question_id": UUID(question_id), "position": position,
                "score": score, "maximum": Decimal(maxima[question_id]), "recognition": evaluation.recognition.get(question_id),
                "transcript": evaluation.transcripts.get(question_id),
            } for position, (question_id, score) in enumerate(result.question_scores, 1)])
            if evaluation.items:
                db.execute(insert(grade_evidence), [{
                    "grading_run_id": work.run_id, "question_id": question_id, "item_code": code,
                    **item.model_dump(exclude={"item"}),
                } for (question_id, code), item in evaluation.items.items()])
        db.execute(update(submissions).where(submissions.c.id == work.submission_id).values(status=submission_status))
        if retry:
            db.execute(update(grading_jobs).where(grading_jobs.c.submission_id == work.submission_id).values(
                dispatched_at=None,
                next_attempt_at=clock + timedelta(seconds=min(30 * work.attempts, MAX_BACKOFF_SECONDS)),
            ))


def crop_fraction() -> float:
    try:
        crop = float(os.getenv("GRADING_REDACT_TOP_FRACTION", "0"))
    except ValueError as error:
        raise ProviderError("ocr_not_configured") from error
    if not 0 <= crop <= 0.25:
        raise ProviderError("ocr_not_configured")
    return round(crop, 4)


def process(engine: Engine, submission_id: UUID) -> None:
    work = claim(engine, submission_id)
    if work is None:
        return
    try:
        snapshot = Snapshot.model_validate(work.snapshot)
        bucket = storage()
        crop = crop_fraction()
        work.audit["crop_top_fraction"] = Decimal(str(crop))
        pages, digest, page_warnings = prepare(
            work.files, lambda key: bucket.read(key, MAX_SEALED_BYTES, exact=False), crop,
        )
        work.audit["input_hash"] = digest
        try:
            examples = retrieve(engine, work.submission_id, snapshot)
        except Exception as error:
            # Ví dụ chấm chỉ giúp AI chấm sát hơn; thiếu thì vẫn chấm theo barem như bình thường.
            logger.warning("Example retrieval for run %s skipped: %s", work.run_id, type(error).__name__)
            examples = {}
        evaluation, ocr_warnings = extract(snapshot, pages, work.audit, examples)
        reasons = list(dict.fromkeys([*page_warnings, *ocr_warnings, *evaluation.result.review_reasons]))
        if not reasons and os.getenv("GRADING_FORCE_TEACHER_REVIEW", "0") == "1":
            work.audit["provider_calls"].append({"provider": "pilot", "candidate_passed": evaluation.result.passed})
            reasons.append("pilot_teacher_review")
    except ProviderError as error:
        limit = BUSY_ATTEMPTS if error.code in BUSY_CODES else MAX_ATTEMPTS
        complete(engine, work, None, [error.code], retry=error.retryable and work.attempts < limit)
    except InvalidDocument as error:
        complete(engine, work, None, [str(error)])
    except HTTPException:
        complete(engine, work, None, ["storage_unavailable"], retry=work.attempts < MAX_ATTEMPTS)
    except Exception as error:
        logger.error("Grading run %s stopped with %s", work.run_id, type(error).__name__)
        complete(engine, work, None, ["grading_internal_error"], retry=work.attempts < MAX_ATTEMPTS)
    else:
        complete(engine, work, evaluation, reasons)


@app.task(name=TASK_NAME, acks_late=True, reject_on_worker_lost=True, ignore_result=True)
def process_submission(submission_id: str) -> None:
    process(database_engine(os.environ["DATABASE_URL"]), UUID(submission_id))
