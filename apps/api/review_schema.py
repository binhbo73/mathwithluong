from typing import Literal

import sqlalchemy as sa

from .catalog_schema import classes, metadata, topics
from .grading_schema import grading_runs
from .submission_schema import submissions


ErrorCode = Literal["arithmetic", "algebra", "reasoning", "missing_steps", "notation"]

review_actions = sa.Table(
    "review_actions", metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("submission_id", sa.Uuid, sa.ForeignKey(submissions.c.id), nullable=False),
    sa.Column("grading_run_id", sa.Uuid, sa.ForeignKey(grading_runs.c.id), nullable=False),
    sa.Column("teacher_id", sa.Uuid, nullable=False),
    sa.Column("revision", sa.Integer, nullable=False),
    sa.Column("request_id", sa.Uuid, nullable=False),
    sa.Column("action", sa.String(16), nullable=False),
    sa.Column("reason", sa.Text, nullable=False),
    sa.Column("before_result", sa.JSON, nullable=False),
    sa.Column("after_result", sa.JSON, nullable=False),
    sa.Column("request_body", sa.JSON, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint("submission_id", "revision", name="uq_review_revision"),
    sa.UniqueConstraint("submission_id", "request_id", name="uq_review_request"),
)

learning_resources = sa.Table(
    "learning_resources", metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("class_id", sa.Uuid, sa.ForeignKey(classes.c.id), nullable=False),
    sa.Column("topic_id", sa.Uuid, sa.ForeignKey(topics.c.id), nullable=False),
    sa.Column("title", sa.String(160), nullable=False),
    sa.Column("error_code", sa.String(24)),
    sa.Column("url", sa.String(2000)),
    sa.Column("stream_uid", sa.String(32)),
    sa.Column("start_seconds", sa.Integer, nullable=False),
    sa.CheckConstraint("(url is null) <> (stream_uid is null)", name="ck_learning_resource_source"),
    sa.CheckConstraint("start_seconds >= 0", name="ck_learning_resource_start"),
    sa.Index("ix_learning_resources_class_topic", "class_id", "topic_id"),
)
