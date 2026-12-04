"""Persist teacher review decisions and class learning resources."""

from alembic import op

from apps.api.review_schema import learning_resources, review_actions


revision = "0006_review"
down_revision = "0005_grading"
branch_labels = None
depends_on = None

TABLES = (review_actions, learning_resources)


def upgrade() -> None:
    for table in TABLES:
        table.create(op.get_bind())
        if op.get_context().dialect.name == "postgresql":
            op.execute(f"ALTER TABLE {table.name} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    for table in reversed(TABLES):
        table.drop(op.get_bind())
