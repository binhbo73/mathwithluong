from fastapi import FastAPI

from .assignments import router as assignments_router
from .catalog import router
from .imports import router as imports_router
from .learning import router as learning_router
from .operations import request_log, router as operations_router
from .privacy import router as privacy_router
from .report import router as report_router
from .reviews import router as reviews_router
from .submissions import router as submissions_router


app = FastAPI(title="Học toán cùng anh Lương")
app.include_router(router)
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
