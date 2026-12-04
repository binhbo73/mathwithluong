"""Create classroom memberships and the teacher-owned question catalog."""

from alembic import op

from apps.api.catalog_schema import classes, memberships, question_sets, questions


revision = "0002_catalog"
down_revision = "0001_topics"
branch_labels = None
depends_on = None

TABLES = (classes, memberships, question_sets, questions)


def upgrade() -> None:
    connection = op.get_bind()
    for table in TABLES:
        table.create(connection)
        if op.get_context().dialect.name == "postgresql":
            # The API is the access path. Direct public clients get no rows.
            op.execute(f"ALTER TABLE {table.name} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    for table in reversed(TABLES):
        table.drop(op.get_bind())
