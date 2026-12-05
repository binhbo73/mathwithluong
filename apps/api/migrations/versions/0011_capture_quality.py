"""Keep the AI transcript of each graded question and let teachers return unreadable work for resubmission."""

import sqlalchemy as sa
from alembic import op


revision = "0011_capture_quality"
down_revision = "0010_student_profiles"
branch_labels = None
depends_on = None


def missing(table: str, column: str) -> bool:
    # Các migration trước tạo bảng từ định nghĩa hiện tại, nên cơ sở dữ liệu mới đã có sẵn cột.
    return column not in {item["name"] for item in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if missing("question_grades", "transcript"):
        with op.batch_alter_table("question_grades") as batch:
            batch.add_column(sa.Column("transcript", sa.Text))
    if missing("submissions", "return_reason"):
        with op.batch_alter_table("submissions") as batch:
            batch.add_column(sa.Column("return_reason", sa.Text))


def downgrade() -> None:
    with op.batch_alter_table("submissions") as batch:
        batch.drop_column("return_reason")
    with op.batch_alter_table("question_grades") as batch:
        batch.drop_column("transcript")
