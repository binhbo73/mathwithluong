"""Save question sets at once and read their question and rubric files in the background."""

import sqlalchemy as sa
from alembic import op

from apps.api.catalog_schema import question_set_sources


revision = "0012_set_imports"
down_revision = "0011_capture_quality"
branch_labels = None
depends_on = None

COLUMNS = (
    sa.Column("status", sa.String(16), nullable=False, server_default="ready"),
    sa.Column("import_error", sa.Text),
    sa.Column("import_warnings", sa.JSON),
    sa.Column("import_attempts", sa.SmallInteger, nullable=False, server_default="0"),
    sa.Column("import_lease_until", sa.DateTime(timezone=True)),
    sa.Column("title_from_file", sa.Boolean, nullable=False, server_default=sa.false()),
)


def upgrade() -> None:
    # Cơ sở dữ liệu mới đã có sẵn cột vì migration 0002 tạo bảng từ định nghĩa hiện tại.
    present = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("question_sets")}
    missing = [column for column in COLUMNS if column.name not in present]
    if missing:
        with op.batch_alter_table("question_sets") as batch:
            for column in missing:
                batch.add_column(column)
    question_set_sources.create(op.get_bind(), checkfirst=True)
    if op.get_context().dialect.name == "postgresql":
        op.execute("ALTER TABLE question_set_sources ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    question_set_sources.drop(op.get_bind(), checkfirst=True)
    with op.batch_alter_table("question_sets") as batch:
        for column in reversed(COLUMNS):
            batch.drop_column(column.name)
