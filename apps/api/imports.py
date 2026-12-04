from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from . import ai_import
from .auth import Teacher
from .catalog_schema import topics
from .database import Database
from .document_import import MAX_BYTES, ImportFailed, parse_question_set, parse_rubric, read_document


router = APIRouter(prefix="/imports", tags=["imports"])
Filename = Query(min_length=1, max_length=255)


async def read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BYTES:
        raise HTTPException(413, "Tệp vượt quá 10 MB")
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BYTES:
            raise HTTPException(413, "Tệp vượt quá 10 MB")
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/question-set")
async def import_question_set(request: Request, actor: Teacher, db: Database, filename: str = Filename):
    """Đọc tệp bộ đề (mọi định dạng thường gặp) và trả về bản xem trước, chưa lưu."""
    content = await read_body(request)
    catalog = [dict(row) for row in db.execute(select(topics.c.id, topics.c.name, topics.c.slug)).mappings()]
    try:
        document = await run_in_threadpool(read_document, content, filename)
        return await run_in_threadpool(parse_question_set, document, catalog)
    except ImportFailed as error:
        raise HTTPException(422, str(error)) from error


@router.post("/rubric")
async def import_rubric(request: Request, actor: Teacher, filename: str = Filename):
    """Đọc tệp barem (mọi định dạng thường gặp) và trả về các mục theo từng câu, chưa lưu."""
    content = await read_body(request)
    try:
        document = await run_in_threadpool(read_document, content, filename)
        return await run_in_threadpool(parse_rubric, document)
    except ImportFailed as error:
        raise HTTPException(422, str(error)) from error


def topic_catalog(db) -> list[dict]:
    return [dict(row) for row in db.execute(select(topics.c.id, topics.c.name, topics.c.slug)).mappings()]


@router.get("/ai")
def ai_status(actor: Teacher):
    """Cho giao diện biết AI đọc đề đã bật chưa."""
    model = ai_import.ai_model()
    return {"enabled": model is not None, "model": model}


@router.post("/prepare")
async def prepare(request: Request, actor: Teacher, db: Database, filename: str = Filename,
                  kind: Literal["questions", "rubric"] = Query("questions")):
    """Đọc tệp và chia thành các khối “Câu N” để gửi từng phần cho AI. Chưa lưu gì."""
    content = await read_body(request)
    catalog = topic_catalog(db)
    try:
        document = await run_in_threadpool(read_document, content, filename)
        return await run_in_threadpool(ai_import.segment, document, kind, catalog)
    except ImportFailed as error:
        raise HTTPException(422, str(error)) from error


class Part(BaseModel):
    number: int | None = Field(default=None, ge=0, le=100000)
    question: str = Field(min_length=1, max_length=20000)
    rubric: str = Field(default="", max_length=20000)


class ExtractInput(BaseModel):
    parts: list[Part] = Field(min_length=1, max_length=60)
    shared_rubric: str = Field(default="", max_length=30000)

    @model_validator(mode="after")
    def bounded(self):
        if sum(len(part.question) + len(part.rubric) for part in self.parts) + len(self.shared_rubric) > 100000:
            raise ValueError("Mỗi lần chỉ gửi tối đa 80 000 ký tự")
        return self


@router.post("/extract")
def extract(data: ExtractInput, actor: Teacher, db: Database):
    """Đọc một nhóm câu (đề + barem tương ứng) thành câu hỏi có barem, bằng AI nếu đã bật."""
    try:
        return ai_import.extract([part.model_dump() for part in data.parts], topic_catalog(db), data.shared_rubric)
    except ai_import.AIBusy as busy:
        raise HTTPException(429, "AI đang bận (giới hạn gói miễn phí), sẽ tự thử lại",
                            headers={"Retry-After": str(busy.retry_after)}) from busy
    except ai_import.AIUnavailable as error:
        raise HTTPException(502, str(error)) from error
    except ImportFailed as error:
        raise HTTPException(422, str(error)) from error
