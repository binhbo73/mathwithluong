"""Add a retryable queue for removing submission records and objects."""

from alembic import op
from sqlalchemy import func, select

from apps.api.privacy_schema import deletions


revision = "0007_privacy"
down_revision = "0006_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    deletions.create(op.get_bind())
    if op.get_context().dialect.name == "postgresql":
        op.execute("ALTER TABLE submission_deletions ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    if not op.get_context().as_sql and op.get_bind().scalar(select(func.count()).select_from(deletions)):
        raise RuntimeError("Finish pending submission deletions before downgrading")
    deletions.drop(op.get_bind())
