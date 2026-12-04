"""Create the topic catalog."""

import sqlalchemy as sa
from alembic import op


revision = "0001_topics"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "topics",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("parent_id", sa.Uuid(), sa.ForeignKey("topics.id")),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("grade_level", sa.SmallInteger(), nullable=False),
        sa.Column("slug", sa.String(200), nullable=False),
        sa.CheckConstraint("grade_level between 6 and 12", name="ck_topics_grade_level"),
        sa.UniqueConstraint("grade_level", "slug", name="uq_topics_grade_slug"),
    )
    op.create_index("ix_topics_parent_id", "topics", ["parent_id"])
    if op.get_context().dialect.name == "postgresql":
        op.execute("ALTER TABLE topics ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_index("ix_topics_parent_id", table_name="topics")
    op.drop_table("topics")
