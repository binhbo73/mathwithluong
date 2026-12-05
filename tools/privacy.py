"""Operator commands for scoped deletion. Preview is the default."""

import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, insert, or_, select, update

from apps.api.assignment_schema import versions
from apps.api.catalog_schema import memberships, student_profiles
from apps.api.database import database_engine
from apps.api.grading_schema import grade_evidence, grading_examples, grading_runs, question_grades
from apps.api.privacy_schema import deletions
from apps.api.review_schema import review_actions
from apps.api.submission_schema import grading_jobs, submission_files, submissions
from apps.api.submission_storage import UPLOAD_TTL, staging_key, storage


def eligible(db, *, student: UUID | None, cutoff: datetime | None, limit: int) -> list[UUID]:
    if student is not None:
        return list(db.scalars(select(submissions.c.id).where(
            submissions.c.student_id == student, submissions.c.status != "deleting",
        ).order_by(submissions.c.id).limit(limit)))
    # Only close out old submissions for assignments that reject late attempts.
    rows = db.execute(select(submissions.c.id, versions.c.snapshot).join(
        versions, versions.c.id == submissions.c.rubric_version_id,
    ).where(
        submissions.c.status.in_(("draft", "graded", "review", "approved")),
        or_(submissions.c.submitted_at.is_(None), submissions.c.submitted_at < cutoff),
    ).order_by(submissions.c.id)).mappings()
    result = []
    for row in rows:
        snapshot = row["snapshot"]
        if not snapshot["allow_late"] and datetime.fromisoformat(snapshot["due_at"]) < cutoff:
            result.append(row["id"])
            if len(result) >= limit:
                break
    return result


def schedule(engine, *, clock: datetime, student: UUID | None, days: int | None, limit: int, apply: bool) -> int:
    with engine.begin() as db:
        cutoff = clock - timedelta(days=days) if days is not None else None
        ids = eligible(db, student=student, cutoff=cutoff, limit=limit)
        if not apply:
            return len(ids)
        if student is not None:
            db.execute(delete(memberships).where(memberships.c.user_id == student))
            db.execute(delete(student_profiles).where(student_profiles.c.user_id == student))
        ids = list(db.scalars(update(submissions).where(
            submissions.c.id.in_(ids), submissions.c.status != "deleting",
        ).values(status="deleting").returning(submissions.c.id)))
        if ids:
            db.execute(insert(deletions), [
                {"submission_id": item, "purge_after": clock + timedelta(seconds=UPLOAD_TTL)} for item in ids
            ])
        return len(ids)


def purge(engine, bucket, *, clock: datetime, limit: int, apply: bool) -> tuple[int, int]:
    with engine.connect() as db:
        ids = list(db.scalars(select(deletions.c.submission_id).where(deletions.c.purge_after <= clock)
                              .order_by(deletions.c.purge_after, deletions.c.submission_id).limit(limit)))
    if not apply:
        return len(ids), 0
    removed = failures = 0
    for submission_id in ids:
        try:
            with engine.begin() as db:
                job = db.scalar(select(deletions.c.submission_id).where(
                    deletions.c.submission_id == submission_id,
                ).with_for_update())
                if job is None:
                    continue
                files = db.scalars(select(submission_files.c.id).where(
                    submission_files.c.submission_id == submission_id,
                ))
                for file_id in files:
                    bucket.delete(staging_key(file_id))
                bucket.delete_sealed(submission_id)
                runs = select(grading_runs.c.id).where(grading_runs.c.submission_id == submission_id)
                db.execute(delete(review_actions).where(review_actions.c.submission_id == submission_id))
                db.execute(delete(grading_examples).where(grading_examples.c.submission_id == submission_id))
                db.execute(delete(grade_evidence).where(grade_evidence.c.grading_run_id.in_(runs)))
                db.execute(delete(question_grades).where(question_grades.c.grading_run_id.in_(runs)))
                for table in (grading_runs, grading_jobs, submission_files, deletions):
                    db.execute(delete(table).where(table.c.submission_id == submission_id))
                db.execute(delete(submissions).where(submissions.c.id == submission_id))
            removed += 1
        except HTTPException:
            # The queue record remains for a retry. Object deletes are idempotent.
            failures += 1
    return removed, failures


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("retain", "erase-student", "purge"))
    parser.add_argument("--student", type=UUID)
    parser.add_argument("--days", type=int)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.limit <= 1000:
        parser.error("--limit must be between 1 and 1000")
    if (args.operation == "retain") != (args.days is not None) or (args.days is not None and not 1 <= args.days <= 36500):
        parser.error("retain requires --days between 1 and 36500")
    if (args.operation == "erase-student") != (args.student is not None):
        parser.error("erase-student requires exactly one --student UUID")
    engine = database_engine(os.environ["DATABASE_URL"])
    clock = datetime.now(timezone.utc)
    if args.operation == "purge":
        count, failures = purge(engine, storage() if args.apply else None, clock=clock, limit=args.limit, apply=args.apply)
        print(json.dumps({"mode": "apply" if args.apply else "preview", "count": count, "failures": failures}))
        if failures:
            raise SystemExit(1)
    else:
        count = schedule(engine, clock=clock, student=args.student, days=args.days, limit=args.limit, apply=args.apply)
        print(json.dumps({"mode": "apply" if args.apply else "preview", "count": count}))


if __name__ == "__main__":
    main()
