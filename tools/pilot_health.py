"""Output a private aggregate snapshot for the pilot operator."""

import json
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from apps.api.database import database_engine
from apps.api.grading_schema import grading_runs
from apps.api.privacy_schema import deletions
from apps.api.submission_schema import grading_jobs, submissions


def snapshot(engine, clock: datetime) -> dict:
    with engine.connect() as db:
        counts = {status: count for status, count in db.execute(
            select(submissions.c.status, func.count()).group_by(submissions.c.status)
        )}
        waiting = db.scalar(select(func.count()).select_from(grading_jobs.join(submissions)).where(
            submissions.c.status == "queued", grading_jobs.c.dispatched_at.is_(None),
            grading_jobs.c.next_attempt_at < clock - timedelta(minutes=2),
        ))
        stale = db.scalar(select(func.count()).select_from(grading_runs.join(submissions)).where(
            submissions.c.status == "grading", grading_runs.c.lease_until < clock,
        ))
        reasons: dict[str, int] = {}
        for entries in db.scalars(select(grading_runs.c.review_reasons).join(submissions).where(
            submissions.c.status == "review",
        )):
            for code in {value.split(":", 1)[0] for value in entries}:
                reasons[code] = reasons.get(code, 0) + 1
        due = db.scalar(select(func.count()).select_from(deletions).where(deletions.c.purge_after <= clock))
    return {"statuses": counts, "queued_over_2_minutes": waiting, "expired_worker_leases": stale,
            "review_reasons": reasons, "deletions_due": due}


if __name__ == "__main__":
    print(json.dumps(snapshot(database_engine(os.environ["DATABASE_URL"]), datetime.now(timezone.utc))))
