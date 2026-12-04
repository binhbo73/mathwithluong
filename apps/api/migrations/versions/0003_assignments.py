"""Add assignment drafts and published versions."""

import sqlalchemy as sa
from alembic import op


revision = "0003_assignments"
down_revision = "0002_catalog"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "assignments",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("class_id", sa.Uuid, sa.ForeignKey("classes.id"), nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("published_version", sa.Integer, nullable=False),
        sa.Column("draft", sa.JSON, nullable=False),
    )
    op.create_index("ix_assignments_class_id", "assignments", ["class_id"])
    op.create_table(
        "rubric_versions",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("assignment_id", sa.Uuid, sa.ForeignKey("assignments.id"), nullable=False),
        sa.Column("version_no", sa.Integer, nullable=False),
        sa.Column("draft_revision", sa.Integer, nullable=False),
        sa.Column("snapshot", sa.JSON, nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("assignment_id", "version_no", name="uq_rubric_version_no"),
        sa.UniqueConstraint("assignment_id", "draft_revision", name="uq_rubric_draft_revision"),
    )
    if op.get_context().dialect.name == "postgresql":
        op.execute("ALTER TABLE assignments ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE rubric_versions ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("rubric_versions")
    op.drop_index("ix_assignments_class_id", table_name="assignments")
    op.drop_table("assignments")
