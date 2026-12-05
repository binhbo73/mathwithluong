"""Related formulas and study notes that AI prepares for each question."""

import sqlalchemy as sa
from alembic import op


revision = "0013_study_notes"
down_revision = "0012_set_imports"
branch_labels = None
depends_on = None


def missing(table: str, column: str) -> bool:
    # Cơ sở dữ liệu mới đã có sẵn cột vì migration 0002 tạo bảng từ định nghĩa hiện tại.
    return column not in {item["name"] for item in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if missing("questions", "study_notes"):
        with op.batch_alter_table("questions") as batch:
            batch.add_column(sa.Column("study_notes", sa.JSON))
    if missing("question_sets", "notes_status"):
        with op.batch_alter_table("question_sets") as batch:
            batch.add_column(sa.Column("notes_status", sa.String(16)))


def downgrade() -> None:
    with op.batch_alter_table("question_sets") as batch:
        batch.drop_column("notes_status")
    with op.batch_alter_table("questions") as batch:
        batch.drop_column("study_notes")
