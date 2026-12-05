import sqlalchemy as sa

from .catalog_schema import metadata
from .submission_schema import submissions


grading_runs = sa.Table(
    "grading_runs", metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("submission_id", sa.Uuid, sa.ForeignKey(submissions.c.id), nullable=False, unique=True),
    sa.Column("rubric_version_id", sa.Uuid, sa.ForeignKey("rubric_versions.id"), nullable=False),
    sa.Column("status", sa.String(24), nullable=False),
    sa.Column("attempts", sa.SmallInteger, nullable=False),
    sa.Column("lease_token", sa.Uuid),
    sa.Column("lease_until", sa.DateTime(timezone=True)),
    sa.Column("provider", sa.String(40)),
    sa.Column("model", sa.String(160)),
    sa.Column("prompt_version", sa.String(32)),
    sa.Column("preprocess_version", sa.String(32)),
    sa.Column("crop_top_fraction", sa.Numeric(5, 4)),
    sa.Column("scoring_version", sa.String(32)),
    sa.Column("input_hash", sa.String(64)),
    sa.Column("total", sa.Numeric(8, 2)),
    sa.Column("passed", sa.Boolean),
    sa.Column("review_reasons", sa.JSON, nullable=False),
    sa.Column("provider_calls", sa.JSON, nullable=False),
    sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("finished_at", sa.DateTime(timezone=True)),
)

question_grades = sa.Table(
    "question_grades", metadata,
    sa.Column("grading_run_id", sa.Uuid, sa.ForeignKey(grading_runs.c.id), primary_key=True),
    sa.Column("question_id", sa.Uuid, primary_key=True),
    sa.Column("position", sa.SmallInteger, nullable=False),
    sa.Column("score", sa.Numeric(8, 2), nullable=False),
    sa.Column("maximum", sa.Numeric(8, 2), nullable=False),
    sa.Column("recognition", sa.Numeric(7, 6)),
    # Bài làm câu này do AI chép lại trước khi chấm; null với các lần chấm cũ.
    sa.Column("transcript", sa.Text),
)

grade_evidence = sa.Table(
    "grade_evidence", metadata,
    sa.Column("grading_run_id", sa.Uuid, primary_key=True),
    sa.Column("question_id", sa.Uuid, primary_key=True),
    sa.Column("item_code", sa.String(32), primary_key=True),
    sa.Column("status", sa.String(16), nullable=False),
    sa.Column("confidence", sa.Numeric(7, 6), nullable=False),
    sa.Column("page", sa.SmallInteger),
    sa.Column("bbox", sa.JSON),
    sa.Column("excerpt", sa.Text, nullable=False),
    sa.ForeignKeyConstraint(
        ["grading_run_id", "question_id"],
        [question_grades.c.grading_run_id, question_grades.c.question_id],
    ),
)

# Ví dụ chấm do giáo viên xác nhận ở từng mục barem, dùng làm ngữ cảnh truy xuất (RAG) khi AI chấm bài sau.
# Chỉ giữ trích đoạn bài làm ngắn, không có thông tin học sinh; xoá theo submission_id khi xoá bài.
grading_examples = sa.Table(
    "grading_examples", metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("teacher_id", sa.Uuid, nullable=False),
    sa.Column("submission_id", sa.Uuid, sa.ForeignKey(submissions.c.id), nullable=False),
    sa.Column("question_id", sa.Uuid, nullable=False),
    sa.Column("item_code", sa.String(32), nullable=False),
    sa.Column("prompt", sa.Text, nullable=False),
    sa.Column("criterion", sa.Text, nullable=False),
    sa.Column("excerpt", sa.Text, nullable=False),
    sa.Column("status", sa.String(16), nullable=False),
    sa.Column("ai_status", sa.String(16)),
    sa.Column("embedding", sa.JSON),
    sa.Column("embedding_model", sa.String(80)),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("status in ('met', 'not_met')", name="ck_grading_example_status"),
    sa.UniqueConstraint("submission_id", "question_id", "item_code", name="uq_grading_example_item"),
    sa.Index("ix_grading_examples_teacher_question", "teacher_id", "question_id", "item_code"),
)
