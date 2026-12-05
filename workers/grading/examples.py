"""Truy xuất ví dụ chấm (RAG) để AI áp dụng barem giống cách giáo viên đã chấm trước đó.

Nguồn: bảng ``grading_examples`` — mỗi dòng là một quyết định đạt/chưa đạt của giáo viên ở một mục barem,
kèm trích đoạn bài làm. Chỉ lấy ví dụ của chính giáo viên phụ trách lớp, không bao giờ của bài đang chấm.

1. Cùng câu hỏi, cùng mục barem: khớp chính xác theo ``question_id`` + ``item_code``.
2. Nếu còn thiếu: câu khác có tiêu chí gần nghĩa (cosine giữa embedding của riêng tiêu chí ≥ SIMILARITY) —
   tuỳ chọn, lỗi thì bỏ qua.

Ví dụ chỉ để AI hiệu chỉnh mức chặt của tiêu chí; điểm vẫn do ``scoring`` tính từ bằng chứng của chính bài này.
"""

import logging
import math
import os
import re
from dataclasses import dataclass
from uuid import UUID

import httpx
from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from apps.api.assignment_schema import Snapshot, assignments
from apps.api.catalog_schema import classes, questions
from apps.api.grading_schema import grading_examples
from apps.api.submission_schema import submissions

logger = logging.getLogger(__name__)

PER_ITEM = 3
SIMILAR_PER_ITEM = 2
# Đo trên gemini-embedding-001 với tiêu chí toán tiếng Việt: cùng kỹ năng ≈ 0,92–0,94, bước khác hoặc chủ đề
# khác ≤ 0,84. Chỉ so tiêu chí: nếu kèm cả đề, phần đề lấn át và các bước khác nhau của cùng dạng bị coi là giống.
SIMILARITY = 0.88
MAX_CANDIDATES = 2000
EMBED_BATCH = 100
EMBED_PER_RUN = 300
DEFAULT_EMBED_MODEL = "gemini-embedding-001"
DIMENSIONS = 768


@dataclass(frozen=True)
class Example:
    excerpt: str
    status: str
    corrected: bool
    same_question: bool
    id: UUID | None = None

    def payload(self) -> dict:
        return {
            "student_work": self.excerpt or "(không tìm thấy bước này trong bài)",
            "teacher_decision": self.status,
            "teacher_corrected_ai": self.corrected,
            "same_question": self.same_question,
        }


Examples = dict[tuple[UUID, str], list[Example]]


def teacher_of(engine: Engine, submission_id: UUID) -> UUID | None:
    with engine.connect() as db:
        return db.scalar(select(classes.c.teacher_id).select_from(
            submissions.join(assignments, submissions.c.assignment_id == assignments.c.id)
            .join(classes, classes.c.id == assignments.c.class_id),
        ).where(submissions.c.id == submission_id))


def pick(rows: list[dict], limit: int, same_question: bool) -> list[Example]:
    """Ưu tiên lần giáo viên sửa AI (nhiều thông tin nhất), rồi cân bằng đạt/chưa đạt, mới nhất trước."""
    ordered = sorted(rows, key=lambda row: (row["ai_status"] in (None, row["status"]), -row["created_at"].timestamp()))
    unique = {}
    for row in ordered:
        key = (row["status"], " ".join(row["excerpt"].split()))
        if "[?]" not in key[1] and (key[1] or key[0] == "not_met"):
            unique.setdefault(key, row)
    ordered = list(unique.values())
    chosen: list[dict] = []
    for status in ("met", "not_met"):
        first = next((row for row in ordered if row["status"] == status and row not in chosen), None)
        if first is not None:
            chosen.append(first)
    chosen += [row for row in ordered if row not in chosen]
    return [Example(row["excerpt"], row["status"], row["ai_status"] not in (None, row["status"]), same_question, row["id"])
            for row in sorted(chosen[:limit], key=ordered.index)]


def embed_model() -> str | None:
    model = os.getenv("GRADING_EMBED_MODEL", DEFAULT_EMBED_MODEL)
    if os.getenv("GRADING_EXAMPLE_SEARCH", "1") == "0" or not os.getenv("GEMINI_API_KEY"):
        return None
    return model if re.fullmatch(r"[a-zA-Z0-9._-]{1,80}", model) else None


def embed(model: str, texts: list[str]) -> list[list[float]]:
    vectors: list[list[float]] = []
    for start in range(0, len(texts), EMBED_BATCH):
        batch = texts[start:start + EMBED_BATCH]
        response = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents",
            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
            json={"requests": [{
                "model": f"models/{model}", "content": {"parts": [{"text": text}]},
                "taskType": "SEMANTIC_SIMILARITY", "outputDimensionality": DIMENSIONS,
            } for text in batch]},
            timeout=httpx.Timeout(30, connect=5),
        )
        response.raise_for_status()
        values = [item["values"] for item in response.json()["embeddings"]]
        if len(values) != len(batch) or any(len(vector) != DIMENSIONS for vector in values):
            raise ValueError("unexpected embedding shape")
        vectors.extend(values)
    return vectors


def cosine(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return dot / norm if norm else 0.0


def same_text(left: str, right: str) -> bool:
    return " ".join(left.split()).casefold() == " ".join(right.split()).casefold()


def criterion_text(criterion: str) -> str:
    return " ".join(criterion.split())[:1000]


def similar(engine: Engine, model: str, wanted: list[tuple[UUID, str, str, UUID]], candidates: list[dict]) -> Examples:
    """Ví dụ từ câu khác có tiêu chí gần nghĩa nhất. Thiếu embedding thì tính và lưu lại để lần sau dùng."""
    # Giới hạn số ví dụ được tính embedding mỗi lần chấm; phần còn lại được tính ở các lần sau.
    missing = [row for row in candidates if row["embedding"] is None or row["embedding_model"] != model][:EMBED_PER_RUN]
    if missing:
        vectors = embed(model, [criterion_text(row["criterion"]) for row in missing])
        with engine.begin() as db:
            for row, vector in zip(missing, vectors):
                row["embedding"], row["embedding_model"] = vector, model
                db.execute(update(grading_examples).where(grading_examples.c.id == row["id"])
                           .values(embedding=vector, embedding_model=model))
    queries = embed(model, [text for _, _, text, _ in wanted])
    found: Examples = {}
    for (question_id, code, _, topic_id), query in zip(wanted, queries):
        scored = sorted(
            ((cosine(query, row["embedding"]), row) for row in candidates
             if row["question_id"] != question_id and row["topic_id"] == topic_id
             and row["embedding"] is not None and row["embedding_model"] == model),
            key=lambda pair: -pair[0],
        )
        rows = [row for score, row in scored if score >= SIMILARITY][:SIMILAR_PER_ITEM * 3]
        if rows:
            found[(question_id, code)] = pick(rows, SIMILAR_PER_ITEM, same_question=False)
    return found


def retrieve(engine: Engine, submission_id: UUID, snapshot: Snapshot) -> Examples:
    if os.getenv("GRADING_EXAMPLES", "1") == "0":
        return {}
    teacher_id = teacher_of(engine, submission_id)
    if teacher_id is None:
        return {}
    with engine.connect() as db:
        candidates = [dict(row) for row in db.execute(select(grading_examples, questions.c.topic_id).outerjoin(
            questions, questions.c.id == grading_examples.c.question_id,
        ).where(
            grading_examples.c.teacher_id == teacher_id, grading_examples.c.submission_id != submission_id,
        ).order_by(grading_examples.c.created_at.desc()).limit(MAX_CANDIDATES)).mappings()]
    if not candidates:
        return {}
    examples: Examples = {}
    wanted = []
    for question in snapshot.questions:
        for item in question.items:
            # Cùng câu, cùng mục và tiêu chí chưa bị sửa: quyết định cũ áp dụng được nguyên vẹn.
            exact = [row for row in candidates
                     if row["question_id"] == question.question_id and row["item_code"] == item.code
                     and same_text(row["criterion"], item.description) and same_text(row["prompt"], question.prompt_md)]
            chosen = pick(exact, PER_ITEM, same_question=True) if exact else []
            if chosen:
                examples[(question.question_id, item.code)] = chosen
            if len(chosen) < PER_ITEM and question.topic_id is not None and any(
                row["topic_id"] == question.topic_id and row["question_id"] != question.question_id for row in candidates
            ):
                wanted.append((question.question_id, item.code, criterion_text(item.description), question.topic_id))
    model = embed_model()
    if wanted and model:
        try:
            topics = {topic for _, _, _, topic in wanted}
            for key, extra in similar(engine, model, wanted, [row for row in candidates if row["topic_id"] in topics]).items():
                room = PER_ITEM - len(examples.get(key, []))
                if room > 0:
                    examples.setdefault(key, []).extend(extra[:room])
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            logger.warning("Example search skipped: %s", type(error).__name__)
    return examples
