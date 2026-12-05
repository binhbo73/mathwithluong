"""Store teacher-confirmed rubric decisions that the grader retrieves as examples."""

from alembic import op

from apps.api.grading_schema import grading_examples


revision = "0009_grading_examples"
down_revision = "0008_question_rubric"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Cơ sở dữ liệu mới: 0002 đã tạo bảng từ định nghĩa hiện tại.
    grading_examples.create(op.get_bind(), checkfirst=True)
    if op.get_context().dialect.name == "postgresql":
        op.execute("ALTER TABLE grading_examples ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    grading_examples.drop(op.get_bind(), checkfirst=True)
