from datetime import timezone
from uuid import UUID

from sqlalchemy import select

from .database import Database
from .grading_schema import question_grades
from .review_schema import review_actions


def latest_review(submission_id: UUID, db: Database):
    return db.execute(select(review_actions).where(review_actions.c.submission_id == submission_id)
                      .order_by(review_actions.c.revision.desc()).limit(1)).mappings().first()


def public_review(row) -> dict:
    data = {key: row[key] for key in (
        "id", "teacher_id", "revision", "action", "reason", "before_result", "after_result", "created_at",
    )}
    if data["created_at"].tzinfo is None:
        data["created_at"] = data["created_at"].replace(tzinfo=timezone.utc)
    return data


def automatic_result(run, db: Database) -> dict:
    items = db.execute(select(question_grades).where(question_grades.c.grading_run_id == run["id"])
                       .order_by(question_grades.c.position)).mappings()
    return {
        "total": str(run["total"]) if run["total"] is not None else None,
        "passed": run["passed"],
        "questions": [{
            "question_id": str(item["question_id"]), "position": item["position"],
            "score": str(item["score"]), "maximum": str(item["maximum"]),
            "transcript": item["transcript"],
        } for item in items],
    }
