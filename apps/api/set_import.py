"""Lưu bộ đề ngay, đọc tệp đề + barem thành câu hỏi có barem chạy ngầm trên máy chủ.

Giáo viên chỉ tải tệp lên rồi đi làm việc khác. Một luồng nền đọc hai tệp (song song), tách câu, ghép barem và
nhờ AI đọc từng nhóm câu (song song, tự chờ khi gói miễn phí hết lượt), rồi ghi câu hỏi vào bộ đề.
Bộ đề có trạng thái: draft (đang tải tệp) → processing → ready | failed.

Lượt phân tích giữ "lease" trong cơ sở dữ liệu: API khởi động lại giữa chừng thì lượt đó được chạy lại khi hết lease,
và hai tiến trình API không cùng phân tích một bộ đề.
"""

import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, Response
from pydantic import Field, ValidationError
from sqlalchemy import delete, insert, select, update

from . import ai_import, study_notes
from .assignment_schema import assignments
from .auth import Teacher
from .catalog import MAX_BANK_QUESTIONS, Input, QuestionInput
from .catalog_schema import classes, question_set_sources, question_sets, questions, topics
from .database import Database, database_engine
from .document_import import ImportFailed, OCRBusy, read_document
from .imports import read_body
from .jobs import inline


logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=20)
MAX_ATTEMPTS = 3
# Nhóm nhỏ (5 câu) để mỗi lượt AI trả lời nhanh; 4 nhóm chạy cùng lúc.
CHUNK_PARTS = 5
CHUNK_CHARS = 8000
PARALLEL = 4
BUSY_RETRIES = 6
BUSY_MESSAGE = "AI đang quá tải (giới hạn gói miễn phí). Bấm “Phân tích lại” sau vài phút."

executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="set-import")


def now() -> datetime:
    return datetime.now(timezone.utc)


def utc(timestamp: datetime | None) -> datetime | None:
    if timestamp is None:
        return None
    return timestamp.replace(tzinfo=timezone.utc) if timestamp.tzinfo is None else timestamp.astimezone(timezone.utc)


def busy_wait(call, *args):
    """Gọi lại khi AI/OCR báo bận, chờ đúng số giây máy chủ AI gợi ý."""
    for attempt in range(BUSY_RETRIES):
        try:
            return call(*args)
        except (OCRBusy, ai_import.AIBusy) as busy:
            if attempt == BUSY_RETRIES - 1:
                raise
            time.sleep(busy.retry_after)


# =============================================================== Phân tích (không chạm cơ sở dữ liệu)

def pairing(blocks: list[dict], extra: list[dict]):
    """Ghép khối barem/đáp án với khối đề: theo số câu khi số không trùng nhau, nếu không thì theo thứ tự."""
    if not extra or all(block["number"] is None for block in extra):
        return lambda index: ""

    def unique(items: list[dict]) -> bool:
        return all(item["number"] is not None for item in items) and len({item["number"] for item in items}) == len(items)

    if unique(blocks) and unique(extra):
        by_number = {block["number"]: block["text"] for block in extra}
        return lambda index: by_number.get(blocks[index]["number"], "")
    return lambda index: extra[index]["text"] if index < len(extra) else ""


def chunk(parts: list[dict]) -> list[list[dict]]:
    chunks: list[list[dict]] = []
    current: list[dict] = []
    size = 0
    for part in parts:
        length = len(part["question"]) + len(part["rubric"])
        if current and (len(current) >= CHUNK_PARTS or size + length > CHUNK_CHARS):
            chunks.append(current)
            current, size = [], 0
        current.append({**part, "question": part["question"][:20000], "rubric": part["rubric"][:20000]})
        size += length
    if current:
        chunks.append(current)
    return chunks


def default_rubric(answer: str, score: str) -> list[dict]:
    description = f"Ra đúng kết quả: {answer}" if answer else "Lời giải đúng và đầy đủ"
    return [{"code": "B1", "description": description[:2000], "points": score, "required": True}]


def rubric_total(items: list[dict]) -> Decimal:
    return sum((Decimal(str(item["points"])) for item in items), Decimal(0))


def analyse(sources: dict[str, tuple[str, bytes]], catalog: list[dict]) -> dict:
    """Đọc tệp đề (bắt buộc) và tệp barem (nếu có) thành danh sách câu hỏi có barem."""
    def read(kind: str) -> dict:
        filename, content = sources[kind]
        return busy_wait(lambda: ai_import.segment(read_document(content, filename, True), kind, catalog))

    # Hai tệp đọc cùng lúc: tệp Word có công thức MathType phải dựng PDF rồi OCR, mỗi tệp mất cả phút.
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = {kind: pool.submit(read, kind) for kind in sources}
        prepared = pending["questions"].result()
        rubric = pending["rubric"].result() if "rubric" in pending else None

    warnings = [*prepared["warnings"], *(rubric["warnings"] if rubric else [])]
    rubric_table = {item["number"]: item for item in (rubric["parsed"] or [])} if rubric else {}
    rubric_blocks = rubric["blocks"] if rubric and not rubric["parsed"] else []
    structured = prepared["parsed"]
    if structured:
        blocks = [{"number": item["number"], "text": f"Câu {item['number']} ({item['max_score']} điểm). {item['prompt_md']}"
                   + (f"\nĐáp án: {item['answer_key']}" if item["answer_key"] else "")} for item in structured]
    else:
        blocks = prepared["blocks"]

    # Barem hoặc đề không đánh số câu: gửi cả barem làm "barem chung", AI tự khớp theo nội dung từng câu.
    def loose(items: list[dict]) -> bool:
        return bool(items) and any(item["number"] is None for item in items)

    rubric_text = "\n\n".join(block["text"] for block in rubric_blocks)
    shared = ""
    if rubric_blocks and (loose(rubric_blocks) or loose(blocks)):
        if prepared["ai"] and len(rubric_text) <= 30000:
            shared = rubric_text
        else:
            warnings.append("Tệp barem quá dài và không đánh số “Câu 1, Câu 2…” nên chưa ghép được với từng câu."
                            if prepared["ai"] else
                            "Tệp barem không đánh số “Câu 1, Câu 2…”: cần bật AI để tự ghép barem với từng câu.")

    # Barem chung thay cho việc ghép theo số câu chỉ khi barem/đề không đánh số. Bảng đáp án trắc nghiệm ở đầu
    # barem (trước "Câu N") thì gửi kèm làm barem chung, các câu tự luận vẫn ghép barem theo số câu.
    paired_by_number = not shared
    intro = (rubric or {}).get("intro", "")
    if intro and prepared["ai"] and not shared:
        shared = intro

    generated = 0
    if structured and not rubric_blocks and not prepared["answers"] and not shared:
        found = [{**item, "rubric": []} for item in structured]
    else:
        from_rubric = pairing(blocks, rubric_blocks) if paired_by_number else (lambda index: "")
        from_answers = pairing(blocks, prepared["answers"])
        parts = [{"number": block["number"], "question": block["text"],
                  "rubric": "\n\n".join(text for text in (from_rubric(index), from_answers(index)) if text)}
                 for index, block in enumerate(blocks)]
        groups = chunk(parts)
        with ThreadPoolExecutor(max_workers=min(PARALLEL, len(groups))) as pool:
            results = list(pool.map(lambda group: busy_wait(ai_import.extract, group, catalog, shared), groups))
        found = []
        for result in results:
            found.extend(result["questions"])
            warnings.extend(result["warnings"])
            generated += result["generated_rubrics"]

    drafts = []
    for item in found:
        table = rubric_table.get(item.get("number"))
        if table and table["items"]:
            item = {**item, "rubric": table["items"],
                    "max_score": table["max_score"] or format(rubric_total(table["items"]).normalize(), "f")}
        elif not item["rubric"]:
            generated += 1
            item = {**item, "rubric": default_rubric(item.get("answer_key", ""), str(item["max_score"]))}
        drafts.append(item)
    if not drafts:
        raise ImportFailed("Không tìm thấy câu hỏi nào trong tệp đề.")
    if len(drafts) > MAX_BANK_QUESTIONS:
        warnings.append(f"Bộ đề tối đa {MAX_BANK_QUESTIONS} câu, đã bỏ {len(drafts) - MAX_BANK_QUESTIONS} câu cuối.")
        drafts = drafts[:MAX_BANK_QUESTIONS]
    if generated:
        warnings.insert(0, f"{generated} câu chưa có barem chi tiết: đã tạo 1 mục “ra đúng kết quả” bằng toàn bộ điểm.")
    return {"title": prepared.get("title", ""), "description": prepared.get("description", ""),
            "questions": drafts, "warnings": list(dict.fromkeys(warnings))}


# Chữ thừa của tệp gốc: tiêu đề câu lặp lại ở đầu đề, chân trang ("Trang 2", "Trang 1/3"), tên trang web, "--- HẾT ---".
HEAD = re.compile(r"^\s*Câu\s*\d+\s*(?:\([^)\n]*\))?\s*[.:)]?\s*(?:\([^)\n]*điểm[^)\n]*\)\s*[.:]?)?\s*", re.IGNORECASE)
NOISE = ai_import.NOISE_LINE


def clean_prompt(text: str) -> str:
    """Bỏ chữ thừa của tệp gốc khỏi đề một câu, giữ nguyên nội dung và công thức."""
    lines = [line for line in HEAD.sub("", text or "", count=1).splitlines() if not NOISE.match(line)]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def validated(drafts: list[dict], warnings: list[str]) -> list[dict]:
    """Câu không hợp lệ (điểm sai, mã barem trùng…) được sửa về barem một mục thay vì làm hỏng cả bộ đề."""
    rows = []
    for position, draft in enumerate(drafts, 1):
        fields = {key: draft.get(key) for key in ("topic_id", "prompt_md", "answer_key", "max_score", "rubric")}
        fields["answer_key"] = fields["answer_key"] or ""
        if isinstance(fields["prompt_md"], str):
            fields["prompt_md"] = clean_prompt(fields["prompt_md"]) or fields["prompt_md"]
        try:
            rows.append(QuestionInput.model_validate(fields).row())
        except ValidationError:
            try:
                fields["rubric"] = default_rubric(fields["answer_key"], str(fields["max_score"]))
                rows.append(QuestionInput.model_validate(fields).row())
                warnings.append(f"Câu {position}: barem đọc được không hợp lệ, đã thay bằng 1 mục “ra đúng kết quả”.")
            except ValidationError:
                warnings.append(f"Câu {position}: không đọc được (thiếu đề hoặc điểm không hợp lệ), đã bỏ qua.")
    return rows


# =============================================================== Chạy ngầm

def claim(engine, set_id: UUID) -> dict | None:
    # Luồng nền có thể chạy trước khi yêu cầu HTTP kịp ghi xong: chờ tối đa vài giây.
    for _ in range(10):
        with engine.begin() as db:
            row = db.execute(select(question_sets).where(question_sets.c.id == set_id)).mappings().one_or_none()
            if row is None or row["status"] not in ("processing", "draft"):
                return None
            if row["status"] == "processing":
                lease = utc(row["import_lease_until"])
                if lease is not None and lease > now():
                    return None
                if row["import_attempts"] >= MAX_ATTEMPTS:
                    db.execute(update(question_sets).where(question_sets.c.id == set_id).values(
                        status="failed", import_lease_until=None,
                        import_error="Phân tích bị gián đoạn nhiều lần. Bấm “Phân tích lại”.",
                    ))
                    return None
                changed = db.execute(update(question_sets).where(
                    question_sets.c.id == set_id, question_sets.c.import_attempts == row["import_attempts"],
                ).values(import_lease_until=now() + LEASE, import_attempts=row["import_attempts"] + 1))
                return dict(row) if changed.rowcount else None
        time.sleep(.5)
    return None


def fail(engine, set_id: UUID, message: str) -> None:
    with engine.begin() as db:
        db.execute(update(question_sets).where(question_sets.c.id == set_id).values(
            status="failed", import_error=message[:2000], import_lease_until=None,
        ))


def run(set_id: UUID) -> None:
    url = os.getenv("DATABASE_URL")
    if not url:
        return
    engine = database_engine(url)
    row = claim(engine, set_id)
    if row is None:
        return
    started = time.monotonic()
    try:
        with engine.connect() as db:
            sources = {item["kind"]: (item["filename"], item["content"]) for item in db.execute(
                select(question_set_sources).where(question_set_sources.c.set_id == set_id)).mappings()}
            catalog = [dict(item) for item in db.execute(select(topics.c.id, topics.c.name, topics.c.slug)).mappings()]
        if "questions" not in sources:
            raise ImportFailed("Bộ đề chưa có tệp đề.")
        result = analyse(sources, catalog)
        warnings = result["warnings"]
        rows = validated(result["questions"], warnings)
        if not rows:
            raise ImportFailed("Không đọc được câu hỏi hợp lệ nào trong tệp đề.")
        known = {item["id"] for item in catalog}
        with engine.begin() as db:
            values = {"status": "ready", "import_error": None, "import_warnings": warnings[:100],
                      "import_lease_until": None}
            if row["title_from_file"] and result["title"].strip():
                values["title"] = result["title"].strip()[:160]
            if not row["description"] and result["description"].strip():
                values["description"] = result["description"].strip()[:4000]
            db.execute(delete(questions).where(questions.c.set_id == set_id))
            db.execute(insert(questions), [{
                "id": uuid4(), "set_id": set_id, "position": position,
                **{**item, "topic_id": item["topic_id"] if item["topic_id"] in known else None},
            } for position, item in enumerate(rows, 1)])
            db.execute(update(question_sets).where(question_sets.c.id == set_id).values(**values))
        logger.info("Question set %s read: %d questions in %.1fs", set_id, len(rows), time.monotonic() - started)
    except (ImportFailed, ai_import.AIUnavailable) as error:
        fail(engine, set_id, str(error))
    except (OCRBusy, ai_import.AIBusy):
        fail(engine, set_id, BUSY_MESSAGE)
    except Exception as error:  # Lỗi bất ngờ: bộ đề vẫn giữ tệp gốc để phân tích lại.
        logger.exception("Question set %s import stopped with %s", set_id, type(error).__name__)
        fail(engine, set_id, "Máy chủ gặp lỗi khi phân tích bộ đề. Bấm “Phân tích lại” để thử lần nữa.")
    else:
        # Bộ đề đã dùng được; kiến thức liên quan soạn tiếp ở phía sau.
        prepare_notes(set_id)


_running_notes: set[UUID] = set()
_notes_lock = threading.Lock()


def prepare_notes(set_id: UUID) -> None:
    """AI soạn công thức và kiến thức liên quan cho mọi câu của bộ đề (chạy lại được, ghi đè bản cũ)."""
    url = os.getenv("DATABASE_URL")
    if not url or ai_import.ai_model() is None:
        return
    with _notes_lock:
        if set_id in _running_notes:
            return
        _running_notes.add(set_id)
    engine = database_engine(url)
    try:
        with engine.begin() as db:
            db.execute(update(question_sets).where(question_sets.c.id == set_id).values(notes_status="pending"))
            rows = [dict(row) for row in db.execute(select(
                questions.c.id, questions.c.prompt_md, questions.c.answer_key, questions.c.rubric,
            ).where(questions.c.set_id == set_id).order_by(questions.c.position)).mappings()]
        found = study_notes.generate(rows, busy_wait)
        with engine.begin() as db:
            for question_id, notes in found.items():
                db.execute(update(questions).where(questions.c.id == question_id).values(study_notes=notes))
            db.execute(update(question_sets).where(question_sets.c.id == set_id).values(
                notes_status="ready" if found else "failed"))
    except Exception as error:  # Kiến thức liên quan chỉ là phần thêm: lỗi không ảnh hưởng bộ đề.
        logger.warning("Study notes for set %s stopped with %s", set_id, type(error).__name__)
        with engine.begin() as db:
            db.execute(update(question_sets).where(question_sets.c.id == set_id).values(notes_status="failed"))
    finally:
        with _notes_lock:
            _running_notes.discard(set_id)


def enqueue(set_id: UUID) -> None:
    # Trên Vercel không có luồng nền sống sau khi trả lời: bộ đề đã ở trạng thái "processing", /jobs sẽ đọc nó.
    if not inline():
        executor.submit(run, set_id)


def ensure_notes(question_ids, db) -> None:
    """Bộ đề có câu chưa có công thức/kiến thức liên quan thì cho AI soạn ngầm (bộ đề cũ, hoặc lần trước AI bận)."""
    ids = [UUID(str(item)) for item in question_ids]
    if not ids or ai_import.ai_model() is None:
        return
    missing = db.scalars(select(questions.c.set_id).join(question_sets, question_sets.c.id == questions.c.set_id).where(
        questions.c.id.in_(ids), questions.c.study_notes.is_(None), question_sets.c.status == "ready",
        (question_sets.c.notes_status.is_(None)) | (question_sets.c.notes_status != "pending"),
    ).distinct())
    for set_id in missing:
        if inline():  # Không giữ yêu cầu chờ AI: đánh dấu để /jobs soạn sau.
            db.execute(update(question_sets).where(question_sets.c.id == set_id).values(notes_status="pending"))
        else:
            enqueue_notes(set_id)


def enqueue_notes(set_id: UUID) -> None:
    if not inline():  # Trên Vercel: notes_status đã là "pending", /jobs sẽ soạn.
        executor.submit(prepare_notes, set_id)


_resumed = threading.Lock()


def resume_stale(db) -> None:
    """Chạy lại các lượt phân tích bị bỏ dở (API khởi động lại giữa chừng) khi lease đã hết."""
    if inline():  # Trên Vercel, /jobs chạy lại các lượt này.
        return
    if not _resumed.acquire(blocking=False):
        return
    try:
        clock = now()
        for row in db.execute(select(
            question_sets.c.id, question_sets.c.status, question_sets.c.import_lease_until, question_sets.c.notes_status,
        ).where((question_sets.c.status == "processing") | (question_sets.c.notes_status == "pending"))).mappings():
            if row["status"] == "processing":
                lease = utc(row["import_lease_until"])
                if lease is None or lease <= clock:
                    enqueue(row["id"])
            elif row["id"] not in _running_notes:
                enqueue_notes(row["id"])
    finally:
        _resumed.release()


# =============================================================== API

router = APIRouter(prefix="/question-sets", tags=["question-sets"])
Kind = Literal["questions", "rubric"]
MEDIA = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}


class ImportStart(Input):
    title: str = Field(default="", max_length=160)
    description: str = Field(default="", max_length=4000)


def owned_set(set_id: UUID, actor, db, *, lock: bool = True) -> dict:
    """Bộ đề của giáo viên. lock: khoá dòng tới hết giao dịch (dùng khi sửa); chỉ đọc thì không khoá."""
    query = select(question_sets).where(question_sets.c.id == set_id, question_sets.c.teacher_id == actor.id)
    row = db.execute(query.with_for_update() if lock else query).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Không tìm thấy bộ đề")
    return dict(row)


@router.post("/imports", status_code=201)
def start_import(data: ImportStart, actor: Teacher, db: Database):
    """Bước 1: tạo bộ đề nháp. Chưa đặt tên thì lấy tên ghi trong tệp đề khi phân tích xong."""
    set_id = uuid4()
    title = data.title.strip()
    db.execute(insert(question_sets).values(
        id=set_id, teacher_id=actor.id, title=title or "Bộ đề mới", description=data.description.strip(),
        status="draft", title_from_file=not title,
    ))
    return {"id": set_id, "status": "draft"}


@router.put("/{set_id}/sources/{kind}", status_code=204)
async def upload_source(set_id: UUID, kind: Kind, request: Request, actor: Teacher, db: Database,
                        filename: str = Query(min_length=1, max_length=255)):
    """Bước 2: gửi tệp đề / tệp barem (giữ nguyên bản gốc, tối đa 10 MB)."""
    from starlette.concurrency import run_in_threadpool

    content = await read_body(request)
    if not content:
        raise HTTPException(422, "Tệp rỗng")

    # Ghi cơ sở dữ liệu (có khoá dòng bộ đề) ở luồng phụ: chờ khoá không được chặn vòng lặp sự kiện của API.
    def store() -> None:
        row = owned_set(set_id, actor, db)
        if row["status"] == "processing":
            raise HTTPException(409, "Bộ đề đang được phân tích, chờ xong rồi hãy đổi tệp")
        db.execute(delete(question_set_sources).where(
            question_set_sources.c.set_id == set_id, question_set_sources.c.kind == kind))
        db.execute(insert(question_set_sources).values(set_id=set_id, kind=kind, filename=filename, content=content))

    await run_in_threadpool(store)
    return Response(status_code=204)


@router.post("/{set_id}/analyse", status_code=202)
def analyse_set(set_id: UUID, actor: Teacher, db: Database, background: BackgroundTasks):
    """Bước 3: bắt đầu phân tích ngầm. Gọi lại được khi bộ đề lỗi hoặc muốn đọc lại từ tệp gốc."""
    row = owned_set(set_id, actor, db)
    if row["status"] == "processing":
        return {"id": set_id, "status": "processing"}
    if used_by_assignment(set_id, actor, db):
        raise HTTPException(409, "Bộ đề đã được giao cho lớp nên không phân tích lại được (câu hỏi sẽ bị thay). "
                                 "Hãy tạo bộ đề mới từ tệp đã sửa.")
    kinds = set(db.scalars(select(question_set_sources.c.kind).where(question_set_sources.c.set_id == set_id)))
    if "questions" not in kinds:
        raise HTTPException(422, "Cần tải tệp đề trước khi phân tích")
    db.execute(update(question_sets).where(question_sets.c.id == set_id).values(
        status="processing", import_error=None, import_warnings=None, import_attempts=0, import_lease_until=None,
    ))
    background.add_task(enqueue, set_id)
    return {"id": set_id, "status": "processing"}


@router.post("/{set_id}/notes", status_code=202)
def regenerate_notes(set_id: UUID, actor: Teacher, db: Database, background: BackgroundTasks):
    """Soạn lại công thức và kiến thức liên quan cho các câu (ví dụ bộ đề tạo trước khi có tính năng này)."""
    row = owned_set(set_id, actor, db)
    if row["status"] != "ready":
        raise HTTPException(409, "Bộ đề cần phân tích xong trước")
    if ai_import.ai_model() is None:
        raise HTTPException(409, "Máy chủ chưa bật AI (IMPORT_AI=gemini và GEMINI_API_KEY)")
    db.execute(update(question_sets).where(question_sets.c.id == set_id).values(notes_status="pending"))
    background.add_task(enqueue_notes, set_id)
    return {"id": set_id, "notes_status": "pending"}


class EditQuestion(QuestionInput):
    # Câu đã có giữ nguyên mã (bài giao đang dùng câu vẫn khớp); câu mới để trống.
    id: UUID | None = None


class EditSet(Input):
    title: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=4000)
    questions: list[EditQuestion] = Field(min_length=1, max_length=MAX_BANK_QUESTIONS)


def assigned_question_ids(actor, db) -> set[str]:
    drafts = db.scalars(select(assignments.c.draft).join(classes, classes.c.id == assignments.c.class_id)
                        .where(classes.c.teacher_id == actor.id))
    return {str(item.get("question_id")) for draft in drafts for item in (draft or {}).get("questions", [])}


@router.put("/{set_id}")
def edit_set(set_id: UUID, data: EditSet, actor: Teacher, db: Database):
    """Sửa tên, mô tả và từng câu của bộ đề (đề, đáp án, điểm, barem), thêm/xoá/đổi thứ tự câu.

    Bài giao đã phát hành giữ nguyên bản đã chụp lúc giao; bài giao sau sẽ dùng nội dung mới.
    Câu đã đổi đề hoặc đáp án được AI soạn lại công thức và kiến thức liên quan.
    """
    from .catalog import get_question_set

    row = owned_set(set_id, actor, db)
    if row["status"] == "processing":
        raise HTTPException(409, "Bộ đề đang được phân tích, chờ xong rồi hãy sửa")
    existing = {item["id"]: dict(item) for item in db.execute(
        select(questions).where(questions.c.set_id == set_id)).mappings()}
    kept = [item.id for item in data.questions if item.id is not None]
    if len(set(kept)) != len(kept) or not set(kept) <= existing.keys():
        raise HTTPException(422, "Có câu không thuộc bộ đề này")
    removed = existing.keys() - set(kept)
    in_use = assigned_question_ids(actor, db)
    if blocked := [existing[item]["position"] for item in removed if str(item) in in_use]:
        raise HTTPException(409, f"Câu {', '.join(map(str, sorted(blocked)))} đang dùng trong bài giao nên không xoá được. "
                                 "Hãy bỏ câu đó khỏi bài giao trước.")
    topic_ids = {item.topic_id for item in data.questions if item.topic_id is not None}
    if topic_ids and topic_ids != set(db.scalars(select(topics.c.id).where(topics.c.id.in_(topic_ids)))):
        raise HTTPException(422, "Có chủ đề không tồn tại")
    if removed:
        db.execute(delete(questions).where(questions.c.id.in_(removed)))
    # Đổi thứ tự không vướng ràng buộc (bộ đề, vị trí) duy nhất: dời vị trí cũ sang số âm trước.
    db.execute(update(questions).where(questions.c.set_id == set_id).values(position=-questions.c.position))
    for position, item in enumerate(data.questions, 1):
        values = {**item.model_copy(update={}).row(), "position": position}
        values.pop("id", None)
        if item.id is None:
            db.execute(insert(questions).values(id=uuid4(), set_id=set_id, **values))
            continue
        before = existing[item.id]
        if before["prompt_md"] != values["prompt_md"] or before["answer_key"] != values["answer_key"]:
            values["study_notes"] = None
        db.execute(update(questions).where(questions.c.id == item.id).values(**values))
    db.execute(update(question_sets).where(question_sets.c.id == set_id).values(
        title=data.title, description=data.description, title_from_file=False,
    ))
    ensure_notes(list(db.scalars(select(questions.c.id).where(questions.c.set_id == set_id))), db)
    return get_question_set(set_id, actor, db)


@router.get("/{set_id}/sources/{kind}/view")
def view_source(set_id: UUID, kind: Kind, actor: Teacher, db: Database):
    """Tệp gốc hiển thị ngay trong trình duyệt: PDF/ảnh giữ nguyên, Word/Excel… đổi sang PDF.

    Hàm thường (không async): FastAPI chạy ở luồng phụ, việc đọc CSDL và đổi PDF không chặn các yêu cầu khác.
    """
    from .document_render import RenderFailed, RenderUnavailable, office_kind, to_pdf

    owned_set(set_id, actor, db, lock=False)
    source = db.execute(select(question_set_sources).where(
        question_set_sources.c.set_id == set_id, question_set_sources.c.kind == kind,
    )).mappings().one_or_none()
    if source is None:
        raise HTTPException(404, "Bộ đề chưa có tệp gốc này")
    extension = os.path.splitext(source["filename"].lower())[1]
    content, media = source["content"], {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg",
                                         ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(extension)
    if media is None:
        if office_kind(source["filename"]) is None:
            raise HTTPException(415, "Loại tệp này không xem trực tiếp được, hãy tải về")
        try:
            content, media = to_pdf(content, source["filename"]), "application/pdf"
        except RenderUnavailable as error:
            raise HTTPException(503, str(error)) from error
        except RenderFailed as error:
            raise HTTPException(422, str(error)) from error
    return Response(content, media_type=media, headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff", "Content-Disposition": "inline",
    })


def used_by_assignment(set_id: UUID, actor, db) -> bool:
    ids = {str(value) for value in db.scalars(select(questions.c.id).where(questions.c.set_id == set_id))}
    if not ids:
        return False
    drafts = db.scalars(select(assignments.c.draft).join(classes, classes.c.id == assignments.c.class_id)
                        .where(classes.c.teacher_id == actor.id))
    return any(str(item.get("question_id")) in ids for draft in drafts for item in (draft or {}).get("questions", []))


@router.delete("/{set_id}", status_code=204)
def delete_set(set_id: UUID, actor: Teacher, db: Database):
    """Xoá bộ đề cùng câu hỏi và tệp gốc. Bộ đề đang dùng trong bài giao thì phải xoá bài giao trước."""
    owned_set(set_id, actor, db)
    if used_by_assignment(set_id, actor, db):
        raise HTTPException(409, "Bộ đề đang được dùng trong bài giao. Hãy xoá các bài giao đó trước.")
    db.execute(delete(questions).where(questions.c.set_id == set_id))
    db.execute(delete(question_set_sources).where(question_set_sources.c.set_id == set_id))
    db.execute(delete(question_sets).where(question_sets.c.id == set_id))
    return Response(status_code=204)


@router.get("/{set_id}/sources/{kind}")
def download_source(set_id: UUID, kind: Kind, actor: Teacher, db: Database):
    owned_set(set_id, actor, db, lock=False)
    source = db.execute(select(question_set_sources).where(
        question_set_sources.c.set_id == set_id, question_set_sources.c.kind == kind,
    )).mappings().one_or_none()
    if source is None:
        raise HTTPException(404, "Bộ đề không có tệp này")
    extension = os.path.splitext(source["filename"].lower())[1]
    return Response(source["content"], media_type=MEDIA.get(extension, "application/octet-stream"), headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(source["filename"]),
    })
