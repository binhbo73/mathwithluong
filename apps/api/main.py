import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from .assignments import router as assignments_router
from .catalog import router
from .classroom import router as classroom_router
from .database import database_engine
from .imports import router as imports_router
from .learning import router as learning_router
from .operations import request_log, router as operations_router
from .privacy import router as privacy_router
from .report import router as report_router
from .jobs import router as jobs_router
from .reviews import router as reviews_router
from .set_import import resume_stale, router as set_import_router
from .submissions import router as submissions_router


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Bộ đề đang phân tích dở khi API tắt: chạy lại ngay khi khởi động.
    if url := os.getenv("DATABASE_URL"):
        try:
            with database_engine(url).connect() as db:
                resume_stale(db)
        except Exception:  # Cơ sở dữ liệu chưa sẵn sàng: lượt mở danh sách bộ đề sau sẽ chạy lại.
            pass
    yield


app = FastAPI(title="Học toán cùng anh Lương", lifespan=lifespan)
app.include_router(set_import_router)
app.include_router(jobs_router)
app.include_router(router)
app.include_router(classroom_router)
app.include_router(assignments_router)
app.include_router(submissions_router)
app.include_router(reviews_router)
app.include_router(learning_router)
app.include_router(imports_router)
app.include_router(report_router)
app.include_router(privacy_router)
app.include_router(operations_router)
app.middleware("http")(request_log)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
