import secrets
from decimal import Decimal
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError

from .auth import Actor, Teacher
from .catalog_schema import classes, memberships, question_sets, questions, topics
from .database import Database


router = APIRouter()
MAX_BANK_QUESTIONS = 2000
JoinCode = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[0-9A-Fa-f]{16}$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ClassInput(Input):
    name: str = Field(min_length=1, max_length=120)
    school_year: str = Field(pattern=r"^[0-9]{4}-[0-9]{4}$")

    @field_validator("school_year")
    @classmethod
    def consecutive_years(cls, value: str) -> str:
        start, end = map(int, value.split("-"))
        if end != start + 1:
            raise ValueError("Năm học phải gồm hai năm liên tiếp")
        return value


class JoinInput(Input):
    code: JoinCode
    # Họ tên học sinh nhập khi vào lớp, hiện trong danh sách lớp và bảng xếp hạng.
    full_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None


class TopicInput(Input):
    name: str = Field(min_length=1, max_length=200)
    grade_level: int = Field(ge=6, le=12)
    slug: str = Field(max_length=200, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    parent_id: UUID | None = None


class BankRubricItem(Input):
    code: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    description: str = Field(min_length=1, max_length=2000)
    points: Decimal = Field(ge=0, max_digits=8, decimal_places=2)
    required: bool = False


class QuestionInput(Input):
    topic_id: UUID | None = None
    prompt_md: str = Field(min_length=1, max_length=12000)
    answer_key: str = Field(default="", max_length=12000)
    max_score: Decimal = Field(gt=0, max_digits=6, decimal_places=2)
    rubric: list[BankRubricItem] = Field(default_factory=list, max_length=100)

    @field_validator("rubric")
    @classmethod
    def unique_codes(cls, items: list[BankRubricItem]) -> list[BankRubricItem]:
        if len({item.code.casefold() for item in items}) != len(items):
            raise ValueError("Mã mục barem trong một câu không được trùng")
        return items

    def row(self) -> dict:
        return {**self.model_dump(exclude={"rubric"}), "rubric": [item.model_dump(mode="json") for item in self.rubric]}


class SetInput(Input):
    title: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=4000)
    questions: list[QuestionInput] = Field(default_factory=list, max_length=MAX_BANK_QUESTIONS)


@router.get("/me")
def me(actor: Actor):
    return actor


@router.post("/classes", status_code=201)
def create_class(data: ClassInput, actor: Teacher, db: Database):
    return dict(db.execute(insert(classes).values(
        **data.model_dump(), id=uuid4(), teacher_id=actor.id, join_code=secrets.token_hex(8).upper(),
    ).returning(classes)).mappings().one())


def visible_classes(actor: Actor):
    if actor.role == "teacher":
        return select(classes).where(classes.c.teacher_id == actor.id)
    return (
        select(classes.c.id, classes.c.name, classes.c.school_year)
        .join(memberships, memberships.c.class_id == classes.c.id)
        .where(memberships.c.user_id == actor.id)
    )


@router.get("/classes")
def list_classes(actor: Actor, db: Database):
    return [dict(row) for row in db.execute(
        visible_classes(actor).order_by(classes.c.name, classes.c.id)
    ).mappings()]


def join(data: JoinInput, actor: Actor, db: Database, class_id: UUID | None = None):
    if actor.role != "student":
        raise HTTPException(403, "Cần quyền học sinh")
    query = select(classes.c.id, classes.c.name, classes.c.school_year).where(
        classes.c.join_code == data.code
    )
    if class_id is not None:
        query = query.where(classes.c.id == class_id)
    classroom = db.execute(query).mappings().one_or_none()
    if classroom is None:
        raise HTTPException(404, "Không tìm thấy lớp theo mã này")
    make_insert = sqlite_insert if db.dialect.name == "sqlite" else pg_insert
    db.execute(make_insert(memberships).values(
        class_id=classroom["id"], user_id=actor.id
    ).on_conflict_do_nothing(index_elements=[memberships.c.class_id, memberships.c.user_id]))
    from .classroom import remember_name
    remember_name(actor, " ".join(data.full_name.split()) if data.full_name else None, db)
    return dict(classroom)


@router.post("/classes/join")
def join_by_code(data: JoinInput, actor: Actor, db: Database):
    return join(data, actor, db)


@router.post("/classes/{class_id}/join")
def join_class(class_id: UUID, data: JoinInput, actor: Actor, db: Database):
    return join(data, actor, db, class_id)


@router.get("/classes/{class_id}")
def get_class(class_id: UUID, actor: Actor, db: Database):
    row = db.execute(visible_classes(actor).where(classes.c.id == class_id)).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Không tìm thấy lớp")
    return dict(row)


@router.get("/topics")
def list_topics(actor: Actor, db: Database):
    return [dict(row) for row in db.execute(
        select(topics).order_by(topics.c.grade_level, topics.c.slug)
    ).mappings()]


@router.post("/topics", status_code=201)
def create_topic(data: TopicInput, actor: Teacher, db: Database):
    check_parent(data, db)
    try:
        return dict(db.execute(insert(topics).values(id=uuid4(), **data.model_dump())
                               .returning(topics)).mappings().one())
    except IntegrityError as error:
        raise HTTPException(409, "Mã chủ đề đã tồn tại trong khối này") from error


def check_parent(data: TopicInput, db: Database, topic_id: UUID | None = None) -> None:
    if data.parent_id is None:
        return
    if data.parent_id == topic_id:
        raise HTTPException(422, "Chủ đề không thể là cha của chính nó")
    grade = db.scalar(select(topics.c.grade_level).where(topics.c.id == data.parent_id))
    if grade != data.grade_level:
        raise HTTPException(422, "Chủ đề cha phải tồn tại và cùng khối")


@router.put("/topics/{topic_id}")
def edit_topic(topic_id: UUID, data: TopicInput, actor: Teacher, db: Database):
    check_parent(data, db, topic_id)
    if data.grade_level != db.scalar(select(topics.c.grade_level).where(topics.c.id == topic_id)) and db.scalar(
            select(func.count()).select_from(topics).where(topics.c.parent_id == topic_id)):
        raise HTTPException(409, "Chủ đề đang có chủ đề con nên không đổi khối được")
    try:
        row = db.execute(update(topics).where(topics.c.id == topic_id).values(**data.model_dump())
                         .returning(topics)).mappings().one_or_none()
    except IntegrityError as error:
        raise HTTPException(409, "Mã chủ đề đã tồn tại trong khối này") from error
    if row is None:
        raise HTTPException(404, "Không tìm thấy chủ đề")
    return dict(row)


@router.delete("/topics/{topic_id}", status_code=204)
def delete_topic(topic_id: UUID, actor: Teacher, db: Database):
    """Xoá chủ đề: câu hỏi đang gắn chủ đề này được bỏ gắn (giữ nguyên câu hỏi)."""
    from .review_schema import learning_resources

    if db.scalar(select(topics.c.id).where(topics.c.id == topic_id)) is None:
        raise HTTPException(404, "Không tìm thấy chủ đề")
    if db.scalar(select(func.count()).select_from(topics).where(topics.c.parent_id == topic_id)):
        raise HTTPException(409, "Chủ đề đang có chủ đề con. Hãy xoá hoặc chuyển các chủ đề con trước.")
    if db.scalar(select(func.count()).select_from(learning_resources).where(learning_resources.c.topic_id == topic_id)):
        raise HTTPException(409, "Chủ đề đang có tài liệu ôn tập. Hãy xoá các tài liệu đó trước.")
    db.execute(update(questions).where(questions.c.topic_id == topic_id).values(topic_id=None))
    db.execute(delete(topics).where(topics.c.id == topic_id))
    return Response(status_code=204)


@router.get("/question-sets")
def list_question_sets(actor: Teacher, db: Database):
    from .set_import import resume_stale

    counts = select(questions.c.set_id, func.count().label("question_count")).group_by(questions.c.set_id).subquery()
    query = select(
        *[column for column in question_sets.c if column.name != "import_lease_until"],
        func.coalesce(counts.c.question_count, 0).label("question_count"),
    ).outerjoin(counts, counts.c.set_id == question_sets.c.id).where(
        question_sets.c.teacher_id == actor.id, question_sets.c.status != "draft",
    )
    rows = [dict(row) for row in db.execute(query.order_by(question_sets.c.title, question_sets.c.id)).mappings()]
    if any(row["status"] == "processing" or row["notes_status"] == "pending" for row in rows):
        resume_stale(db)
    return rows


@router.get("/question-sets/{set_id}")
def get_question_set(set_id: UUID, actor: Teacher, db: Database):
    result = db.execute(select(question_sets).where(
        question_sets.c.id == set_id, question_sets.c.teacher_id == actor.id
    )).mappings().one_or_none()
    if result is None:
        raise HTTPException(404, "Không tìm thấy bộ đề")
    items = db.execute(select(questions).where(questions.c.set_id == set_id)
                       .order_by(questions.c.position)).mappings()
    return {**result, "questions": [dict(item) for item in items]}


@router.post("/question-sets", status_code=201)
def create_question_set(data: SetInput, actor: Teacher, db: Database):
    topic_ids = {item.topic_id for item in data.questions if item.topic_id is not None}
    if topic_ids and topic_ids != set(db.scalars(select(topics.c.id).where(topics.c.id.in_(topic_ids)))):
        raise HTTPException(422, "Có chủ đề không tồn tại")
    set_id = uuid4()
    db.execute(insert(question_sets).values(
        id=set_id, teacher_id=actor.id, title=data.title, description=data.description,
    ))
    if data.questions:
        db.execute(insert(questions), [
            {"id": uuid4(), "set_id": set_id, "position": position, **item.row()}
            for position, item in enumerate(data.questions, start=1)
        ])
    return get_question_set(set_id, actor, db)
