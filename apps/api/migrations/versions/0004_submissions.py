"""Add submission drafts, file reservations and the grading outbox."""

from alembic import op

from apps.api.submission_schema import grading_jobs, submission_files, submissions


revision = "0004_submissions"
down_revision = "0003_assignments"
branch_labels = None
depends_on = None

TABLES = (submissions, submission_files, grading_jobs)


def upgrade() -> None:
    for table in TABLES:
        table.create(op.get_bind())
        if op.get_context().dialect.name == "postgresql":
            op.execute(f"ALTER TABLE {table.name} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    for table in reversed(TABLES):
        table.drop(op.get_bind())
