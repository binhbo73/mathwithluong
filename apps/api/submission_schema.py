import sqlalchemy as sa

from .assignment_schema import assignments, versions  # Register referenced tables.
from .catalog_schema import metadata


submissions = sa.Table(
    "submissions", metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("assignment_id", sa.Uuid, sa.ForeignKey(assignments.c.id), nullable=False),
    sa.Column("rubric_version_id", sa.Uuid, sa.ForeignKey(versions.c.id), nullable=False),
    sa.Column("student_id", sa.Uuid, nullable=False, index=True),
    sa.Column("request_id", sa.Uuid, nullable=False),
    sa.Column("attempt_no", sa.SmallInteger, nullable=False),
    sa.Column("submitted_at", sa.DateTime(timezone=True)),
    sa.Column("status", sa.String(24), nullable=False),
    # Giáo viên trả bài để học sinh nộp lại (ảnh không đọc được): lời nhắn hiển thị cho học sinh.
    sa.Column("return_reason", sa.Text),
    sa.UniqueConstraint("assignment_id", "student_id", "request_id", name="uq_submission_request"),
    sa.UniqueConstraint("assignment_id", "student_id", "attempt_no", name="uq_submission_attempt"),
)

submission_files = sa.Table(
    "submission_files", metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("submission_id", sa.Uuid, sa.ForeignKey(submissions.c.id), nullable=False),
    sa.Column("client_id", sa.Uuid, nullable=False),
    sa.Column("mime", sa.String(32), nullable=False),
    sa.Column("size_bytes", sa.Integer, nullable=False),
    sa.Column("sha256", sa.String(64)),
    sa.Column("storage_key", sa.String(160)),
    sa.Column("page_count", sa.SmallInteger),
    sa.Column("position", sa.SmallInteger),
    sa.UniqueConstraint("submission_id", "client_id", name="uq_submission_file_client"),
    sa.UniqueConstraint("submission_id", "sha256", name="uq_submission_file_hash"),
    sa.UniqueConstraint("submission_id", "position", name="uq_submission_file_position"),
)

grading_jobs = sa.Table(
    "grading_jobs", metadata,
    sa.Column("submission_id", sa.Uuid, sa.ForeignKey(submissions.c.id), primary_key=True),
    sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False, index=True),
    sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
    sa.Column("dispatched_at", sa.DateTime(timezone=True)),
)
