"""Student display names, teacher-created student accounts and the class leaderboard switch."""

import sqlalchemy as sa
from alembic import op

from apps.api.catalog_schema import student_profiles


revision = "0010_student_profiles"
down_revision = "0009_grading_examples"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Cơ sở dữ liệu mới: 0002 đã tạo bảng từ định nghĩa hiện tại nên cột và bảng có thể đã có.
    if "show_leaderboard" not in {item["name"] for item in sa.inspect(op.get_bind()).get_columns("classes")}:
        with op.batch_alter_table("classes") as batch:
            batch.add_column(sa.Column("show_leaderboard", sa.Boolean, nullable=False, server_default=sa.true()))
    student_profiles.create(op.get_bind(), checkfirst=True)
    if op.get_context().dialect.name == "postgresql":
        op.execute("ALTER TABLE student_profiles ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    student_profiles.drop(op.get_bind(), checkfirst=True)
    with op.batch_alter_table("classes") as batch:
        batch.drop_column("show_leaderboard")
