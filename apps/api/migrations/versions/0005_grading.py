"""Persist grading runs, question scores and evidence."""

from alembic import op

from apps.api.grading_schema import grade_evidence, grading_runs, question_grades


revision = "0005_grading"
down_revision = "0004_submissions"
branch_labels = None
depends_on = None

TABLES = (grading_runs, question_grades, grade_evidence)


def upgrade() -> None:
    for table in TABLES:
        table.create(op.get_bind())
        if op.get_context().dialect.name == "postgresql":
            op.execute(f"ALTER TABLE {table.name} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    for table in reversed(TABLES):
        table.drop(op.get_bind())
