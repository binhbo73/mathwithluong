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
    # Học sinh trong lớp có thấy bảng xếp hạng (tên và điểm của các bạn) hay không.
    sa.Column("show_leaderboard", sa.Boolean, nullable=False, server_default=sa.true()),
)

# Tên hiển thị của học sinh (do giáo viên đặt hoặc lấy từ tài khoản) và tài khoản do giáo viên tạo.
student_profiles = sa.Table(
    "student_profiles", metadata,
    sa.Column("user_id", sa.Uuid, primary_key=True),
    sa.Column("full_name", sa.String(120), nullable=False),
    sa.Column("username", sa.String(40), unique=True),
    sa.Column("created_by", sa.Uuid, index=True),
    sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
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
    # Phân tích tệp đề + barem chạy ngầm: draft (đang tải tệp) → processing → ready | failed.
    sa.Column("status", sa.String(16), nullable=False, server_default="ready"),
    sa.Column("import_error", sa.Text),
    sa.Column("import_warnings", sa.JSON),
    sa.Column("import_attempts", sa.SmallInteger, nullable=False, server_default="0"),
    sa.Column("import_lease_until", sa.DateTime(timezone=True)),
    # Giáo viên không đặt tên: lấy tên/mô tả ghi trong tệp đề khi phân tích xong.
    sa.Column("title_from_file", sa.Boolean, nullable=False, server_default=sa.false()),
    # Kiến thức liên quan (công thức, lưu ý, nâng cao) do AI soạn sau khi tách câu: pending → ready | failed.
    sa.Column("notes_status", sa.String(16)),
)

# Tệp đề và tệp barem gốc giáo viên tải lên (tối đa 10 MB mỗi tệp), giữ để phân tích lại và xem bản gốc.
question_set_sources = sa.Table(
    "question_set_sources", metadata,
    sa.Column("set_id", sa.Uuid, sa.ForeignKey("question_sets.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("kind", sa.String(16), primary_key=True),
    sa.Column("filename", sa.String(255), nullable=False),
    sa.Column("content", sa.LargeBinary, nullable=False),
    sa.CheckConstraint("kind in ('questions', 'rubric')", name="ck_question_set_source_kind"),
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
    # Kiến thức cho học sinh đọc sau khi nộp: {"formulas": [{"name", "latex", "note"}], "concepts": [...],
    # "mistakes": [...], "advanced": "..."}; null khi chưa soạn.
    sa.Column("study_notes", sa.JSON),
    sa.UniqueConstraint("set_id", "position", name="uq_question_set_position"),
    sa.CheckConstraint("max_score > 0", name="ck_questions_max_score"),
)
