from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import Field, HttpUrl, model_validator
from sqlalchemy import delete, insert, select, update

from .assignment_schema import Snapshot, assignments, versions
from .auth import Actor, Teacher
from .catalog import Input
from .catalog_schema import classes, memberships, topics
from .database import Database
from .review_results import latest_review
from .review_schema import ErrorCode, learning_resources
from .stream_playback import playback_for, require_private_video
from .submissions import visible_submission


router = APIRouter(tags=["learning"])


class ResourceInput(Input):
    class_id: UUID
    topic_id: UUID
    title: str = Field(min_length=1, max_length=160)
    error_code: ErrorCode | None = None
    url: HttpUrl | None = None
    stream_uid: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    start_seconds: int = Field(default=0, ge=0, le=86400)

    @model_validator(mode="after")
    def validate_source(self):
        if (self.url is None) == (self.stream_uid is None):
            raise ValueError("Chọn một liên kết tài liệu hoặc một video Stream")
        if self.url and (
            self.url.scheme != "https" or self.url.username is not None or self.url.password is not None
            or len(str(self.url)) > 2000 or self.start_seconds
        ):
            raise ValueError("Tài liệu phải là liên kết HTTPS. Mốc bắt đầu chỉ dùng cho video.")
        return self


def resource_view(row):
    return {
        **{key: row[key] for key in ("id", "class_id", "topic_id", "title", "error_code", "url", "start_seconds")},
        "kind": "video" if row["stream_uid"] is not None else "link",
    }


@router.post("/learning-resources", status_code=201)
def create(data: ResourceInput, actor: Teacher, db: Database):
    if db.scalar(select(classes.c.id).where(classes.c.id == data.class_id, classes.c.teacher_id == actor.id)) is None:
        raise HTTPException(404, "Không tìm thấy lớp")
    if db.scalar(select(topics.c.id).where(topics.c.id == data.topic_id)) is None:
        raise HTTPException(422, "Không tìm thấy chủ đề")
    if data.stream_uid:
        require_private_video(data.stream_uid, data.start_seconds)
    row = db.execute(insert(learning_resources).values(
        **data.model_dump(exclude={"url"}), url=str(data.url) if data.url else None, id=uuid4(),
    ).returning(learning_resources)).mappings().one()
    return resource_view(row)


def owned_resource(resource_id: UUID, actor, db: Database) -> None:
    if db.scalar(select(learning_resources.c.id).join(classes).where(
            learning_resources.c.id == resource_id, classes.c.teacher_id == actor.id)) is None:
        raise HTTPException(404, "Không tìm thấy tài liệu")


@router.put("/learning-resources/{resource_id}")
def edit_resource(resource_id: UUID, data: ResourceInput, actor: Teacher, db: Database):
    owned_resource(resource_id, actor, db)
    if db.scalar(select(classes.c.id).where(classes.c.id == data.class_id, classes.c.teacher_id == actor.id)) is None:
        raise HTTPException(404, "Không tìm thấy lớp")
    if db.scalar(select(topics.c.id).where(topics.c.id == data.topic_id)) is None:
        raise HTTPException(422, "Không tìm thấy chủ đề")
    if data.stream_uid:
        require_private_video(data.stream_uid, data.start_seconds)
    row = db.execute(update(learning_resources).where(learning_resources.c.id == resource_id).values(
        **data.model_dump(exclude={"url"}), url=str(data.url) if data.url else None,
    ).returning(learning_resources)).mappings().one()
    return {**resource_view(row), "stream_uid": row["stream_uid"]}


@router.delete("/learning-resources/{resource_id}", status_code=204)
def delete_resource(resource_id: UUID, actor: Teacher, db: Database):
    owned_resource(resource_id, actor, db)
    db.execute(delete(learning_resources).where(learning_resources.c.id == resource_id))
    return Response(status_code=204)


@router.get("/learning-resources")
def list_resources(actor: Teacher, db: Database):
    rows = db.execute(select(learning_resources).join(classes).where(classes.c.teacher_id == actor.id)
                      .order_by(learning_resources.c.title, learning_resources.c.id)).mappings()
    return [{**resource_view(row), "stream_uid": row["stream_uid"]} for row in rows]


@router.get("/learning-resources/{resource_id}/playback")
def playback(resource_id: UUID, actor: Actor, db: Database, response: Response):
    eligible = (select(classes.c.id).where(classes.c.teacher_id == actor.id) if actor.role == "teacher"
                else select(memberships.c.class_id).where(memberships.c.user_id == actor.id))
    row = db.execute(select(learning_resources).where(
        learning_resources.c.id == resource_id, learning_resources.c.class_id.in_(eligible),
    )).mappings().one_or_none()
    if row is None or row["stream_uid"] is None:
        raise HTTPException(404, "Không tìm thấy video")
    response.headers["Cache-Control"] = "private, no-store"
    return playback_for(row["stream_uid"], row["start_seconds"])


@router.get("/submissions/{submission_id}/recommendations")
def recommend(submission_id: UUID, actor: Actor, db: Database):
    submission = visible_submission(submission_id, actor, db)
    if submission["status"] != "approved":
        return []
    decision = latest_review(submission_id, db)["after_result"]
    snapshot = Snapshot.model_validate(db.scalar(select(versions.c.snapshot).where(
        versions.c.id == submission["rubric_version_id"],
    )))
    topic_by_question = {str(question.question_id): question.topic_id for question in snapshot.questions}
    needs = [
        (topic_by_question[item["question_id"]], item["error_code"], item["position"])
        for item in decision["questions"]
        if topic_by_question[item["question_id"]] is not None
        and (item["error_code"] or Decimal(item["score"]) < Decimal(item["maximum"]))
    ]
    if not needs:
        return []
    class_id = db.scalar(select(assignments.c.class_id).where(assignments.c.id == submission["assignment_id"]))
    rows = db.execute(select(learning_resources).where(
        learning_resources.c.class_id == class_id,
        learning_resources.c.topic_id.in_({topic for topic, _, _ in needs}),
    ).order_by(learning_resources.c.title, learning_resources.c.id)).mappings()
    matches = []
    for row in rows:
        positions = [position for topic, error, position in needs
                     if row["topic_id"] == topic and (row["error_code"] is None or row["error_code"] == error)]
        if positions:
            matches.append({**resource_view(row), "positions": positions})
    matches.sort(key=lambda item: item["error_code"] is None)
    return matches[:12]
