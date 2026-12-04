"""Store a ready-made rubric on each bank question so assignments can reuse it."""

import sqlalchemy as sa
from alembic import op


revision = "0008_question_rubric"
down_revision = "0007_privacy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0002 tạo bảng từ catalog_schema hiện tại, nên cơ sở dữ liệu mới có thể đã có sẵn cột này.
    if op.get_context().as_sql or "rubric" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("questions")}:
        op.add_column("questions", sa.Column("rubric", sa.JSON, nullable=False, server_default="[]"))


def downgrade() -> None:
    op.drop_column("questions", "rubric")
