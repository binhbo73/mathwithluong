import json
import logging
import os
from time import perf_counter
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from .database import database_engine
from .privacy_schema import deletions


router = APIRouter(tags=["operations"])
logger = logging.getLogger("uvicorn.error")


@router.get("/ready")
def readiness():
    url = os.getenv("DATABASE_URL")
    if not url:
        raise HTTPException(503, "Cơ sở dữ liệu chưa sẵn sàng")
    try:
        with database_engine(url).connect() as db:
            db.execute(select(deletions.c.submission_id).limit(0))
    except (SQLAlchemyError, ValueError) as error:
        raise HTTPException(503, "Cơ sở dữ liệu chưa sẵn sàng") from error
    return {"status": "ready"}


async def request_log(request: Request, call_next):
    started = perf_counter()
    request_id = str(uuid4())
    exception = None
    try:
        response = await call_next(request)
    except Exception as error:
        exception = type(error).__name__
        response = JSONResponse({"detail": "Lỗi khi xử lý yêu cầu"}, status_code=500)
    response.headers["X-Request-ID"] = request_id
    if response.status_code >= 500 or os.getenv("PILOT_REQUEST_LOGGING") == "1":
        route = request.scope.get("route")
        logger.log(logging.ERROR if response.status_code >= 500 else logging.INFO, "%s", json.dumps({
            "event": "api_request",
            "request_id": request_id,
            "method": request.method,
            "route": getattr(route, "path", None),
            "status": response.status_code,
            "elapsed_ms": round((perf_counter() - started) * 1000, 1),
            "exception": exception,
        }))
    return response
