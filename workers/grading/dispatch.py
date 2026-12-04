"""Deliver committed submission jobs to Celery using an at-least-once outbox."""

import logging
import os
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from uuid import UUID

from celery import Celery
from kombu.exceptions import OperationalError
from redis.exceptions import RedisError
from sqlalchemy import or_, select, update
from sqlalchemy.engine import Engine

from apps.api.database import database_engine
from apps.api.submission_schema import grading_jobs, submissions


TASK_NAME = "grading.process_submission"
QUEUE_NAME = "grading"
logger = logging.getLogger(__name__)


def enqueue(celery: Celery, submission_id: UUID) -> None:
    job_id = str(submission_id)
    celery.send_task(
        TASK_NAME, args=[job_id], task_id=job_id, queue=QUEUE_NAME,
        retry=False, ignore_result=True,
    )


def dispatch_one(engine: Engine, publish: Callable[[UUID], None], clock: datetime) -> bool:
    with engine.begin() as db:
        row = db.execute(select(grading_jobs).join(submissions).where(
            submissions.c.status.in_(("queued", "grading")),
            or_(grading_jobs.c.dispatched_at.is_(None), grading_jobs.c.dispatched_at <= clock - timedelta(minutes=12)),
            grading_jobs.c.next_attempt_at <= clock,
        ).order_by(grading_jobs.c.next_attempt_at, grading_jobs.c.submission_id)
            .limit(1).with_for_update(of=grading_jobs, skip_locked=True)).mappings().one_or_none()
        if row is None:
            return False
        job_id = row["submission_id"]
        statement = update(grading_jobs).where(grading_jobs.c.submission_id == job_id)
        attempts = row["attempts"] + 1
        try:
            publish(job_id)
        except (OperationalError, RedisError, OSError):
            delay = min(300, 2 ** min(attempts, 9))
            logger.warning("Could not dispatch grading job %s at attempt %s", job_id, attempts)
            db.execute(statement.values(attempts=attempts, next_attempt_at=clock + timedelta(seconds=delay)))
        else:
            db.execute(statement.values(attempts=attempts, dispatched_at=clock))
        return True


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    engine = database_engine(os.environ["DATABASE_URL"])
    celery = Celery("mathwithluong", broker=os.environ["CELERY_BROKER_URL"])
    celery.conf.broker_transport_options = {"socket_timeout": 5, "socket_connect_timeout": 3}
    while True:
        if not dispatch_one(engine, lambda job_id: enqueue(celery, job_id), datetime.now(timezone.utc)):
            time.sleep(1)


if __name__ == "__main__":
    main()
