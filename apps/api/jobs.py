"""Việc chạy ngầm khi API chạy trên Vercel (serverless: không có tiến trình nền sống lâu).

Trên máy chủ thường, bài nộp do ``workers.grading`` chấm và bộ đề do luồng nền của API phân tích. Trên Vercel
không có tiến trình nào chạy mãi, nên các việc này được làm trong một yêu cầu HTTP:

* ``POST /jobs/kick``: trang web của người đang đăng nhập gọi khi có bài đang chờ chấm hoặc bộ đề đang phân tích.
* ``POST /jobs/run``: lịch chạy định kỳ (GitHub Actions) gọi kèm ``Authorization: Bearer $JOBS_SECRET``.

Mỗi lượt chỉ một nơi được chạy (khoá advisory trong PostgreSQL), lượt khác trả về ngay.
"""

import hmac
import logging
import os
import time
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException
from sqlalchemy import select, text

from .auth import Actor
from .catalog_schema import question_sets
from .database import database_engine

router = APIRouter(prefix="/jobs", tags=["jobs"])
logger = logging.getLogger("uvicorn.error")

# Vercel cắt hàm ở 300 giây: dừng nhận việc mới sau chừng này giây.
BUDGET_SECONDS = float(os.getenv("JOBS_BUDGET_SECONDS", "200"))
LOCK_KEY = 7_340_211  # khoá advisory dùng chung cho mọi lượt chạy việc ngầm


def inline() -> bool:
    """Chạy trên Vercel (hoặc ép bằng JOBS_INLINE=1): làm việc ngầm ngay trong yêu cầu thay vì luồng nền."""
    return bool(os.getenv("VERCEL")) or os.getenv("JOBS_INLINE") == "1"


def run_jobs(budget: float = BUDGET_SECONDS) -> dict:
    url = os.getenv("DATABASE_URL")
    if not url:
        raise HTTPException(503, "Chưa cấu hình cơ sở dữ liệu")
    engine = database_engine(url)
    done = {"graded": 0, "sets": 0, "notes": 0, "busy": False}
    if engine.dialect.name != "postgresql":
        return done | drain(engine, budget)
    with engine.connect() as lock:
        # Khoá theo giao dịch để vẫn đúng khi đi qua pooler chế độ transaction (Supabase cổng 6543).
        with lock.begin():
            if not lock.scalar(text("select pg_try_advisory_xact_lock(:key)"), {"key": LOCK_KEY}):
                return done | {"busy": True}
            return done | drain(engine, budget)


def drain(engine, budget: float) -> dict:
    from workers.grading.local import run_once

    from . import set_import

    deadline = time.monotonic() + budget
    graded = sets = notes = 0
    while time.monotonic() < deadline and run_once(engine) is not None:
        graded += 1
    with engine.connect() as db:
        rows = [dict(row) for row in db.execute(select(
            question_sets.c.id, question_sets.c.status, question_sets.c.import_lease_until, question_sets.c.notes_status,
        ).where((question_sets.c.status == "processing") | (question_sets.c.notes_status == "pending"))).mappings()]
    for row in rows:
        if time.monotonic() >= deadline:
            break
        if row["status"] == "processing":
            lease = set_import.utc(row["import_lease_until"])
            if lease is None or lease <= set_import.now():
                set_import.run(row["id"])  # tự soạn luôn kiến thức liên quan khi đọc xong
                sets += 1
        else:
            set_import.prepare_notes(row["id"])
            notes += 1
    if graded or sets or notes:
        logger.info("Jobs: graded %s, sets %s, notes %s", graded, sets, notes)
    return {"graded": graded, "sets": sets, "notes": notes}


@router.post("/kick")
def kick(_: Actor):
    return run_jobs()


@router.post("/run")
def scheduled(authorization: Annotated[str | None, Header()] = None):
    secret = os.getenv("JOBS_SECRET", "")
    if len(secret) < 16 or not hmac.compare_digest((authorization or "").encode(), f"Bearer {secret}".encode()):
        raise HTTPException(401, "Sai mã lịch chạy")
    return run_jobs()
