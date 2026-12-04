import sqlalchemy as sa


metadata = sa.MetaData()

topics = sa.Table(
    "topics", metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("parent_id", sa.Uuid, sa.ForeignKey("topics.id")),
    sa.Column("name", sa.String(200), nullable=False),
    sa.Column("grade_level", sa.SmallInteger, nullable=False),
    sa.Column("slug", sa.String(200), nullable=False),
)

classes = sa.Table(
    "classes", metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("teacher_id", sa.Uuid, nullable=False, index=True),
    sa.Column("name", sa.String(120), nullable=False),
    sa.Column("school_year", sa.String(9), nullable=False),
    sa.Column("join_code", sa.String(16), nullable=False, unique=True),
)

memberships = sa.Table(
    "class_memberships", metadata,
    sa.Column("class_id", sa.Uuid, sa.ForeignKey("classes.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("user_id", sa.Uuid, primary_key=True, index=True),
    sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
)

question_sets = sa.Table(
    "question_sets", metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("teacher_id", sa.Uuid, nullable=False, index=True),
    sa.Column("title", sa.String(160), nullable=False),
    sa.Column("description", sa.Text, nullable=False),
)

questions = sa.Table(
    "questions", metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("set_id", sa.Uuid, sa.ForeignKey("question_sets.id", ondelete="CASCADE"), nullable=False),
    sa.Column("topic_id", sa.Uuid, sa.ForeignKey("topics.id"), index=True),
    sa.Column("position", sa.SmallInteger, nullable=False),
    sa.Column("prompt_md", sa.Text, nullable=False),
    sa.Column("answer_key", sa.Text, nullable=False),
    sa.Column("max_score", sa.Numeric(6, 2), nullable=False),
    # Barem gắn sẵn với câu hỏi: [{code, description, points, required}], tự điền khi giao bài.
    sa.Column("rubric", sa.JSON, nullable=False, server_default="[]"),
    sa.UniqueConstraint("set_id", "position", name="uq_question_set_position"),
    sa.CheckConstraint("max_score > 0", name="ck_questions_max_score"),
)
