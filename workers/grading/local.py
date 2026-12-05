"""Chấm bài ngay trên máy, không cần Redis hay Celery.

Đọc hàng đợi ``grading_jobs`` giống dispatcher rồi chấm luôn trong cùng tiến trình. Dùng khi chạy thử cục bộ;
trên máy chủ vẫn chạy ``dispatch`` + Celery worker như cũ.

    python -m workers.grading.local          # chạy liên tục
    python -m workers.grading.local --once   # chấm hết hàng đợi hiện có rồi dừng
"""

import argparse
import logging
import os
import time
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy.engine import Engine

from apps.api.database import database_engine

from .dispatch import dispatch_one
from .worker import process

logger = logging.getLogger(__name__)


def run_once(engine: Engine, clock: datetime | None = None) -> UUID | None:
    """Nhận một bài đến hạn chấm và chấm nó. Trả về mã bài, hoặc None nếu hàng đợi trống."""
    picked: list[UUID] = []
    # dispatch_one giữ khoá dòng hàng đợi đến khi giao dịch kết thúc, nên chỉ ghi nhận mã bài ở đây
    # và chấm sau khi giao dịch đã commit (worker cũng cập nhật đúng dòng đó khi cần thử lại).
    if not dispatch_one(engine, picked.append, clock or datetime.now(timezone.utc)):
        return None
    for submission_id in picked:
        process(engine, submission_id)
    return picked[0] if picked else None


def drain(engine: Engine) -> int:
    count = 0
    while run_once(engine) is not None:
        count += 1
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--once", action="store_true", help="chấm hết hàng đợi hiện có rồi dừng")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    engine = database_engine(os.environ["DATABASE_URL"])
    if args.once:
        logger.info("Đã chấm %s bài", drain(engine))
        return
    logger.info("Đang chờ bài nộp để chấm (Ctrl+C để dừng)")
    while True:
        submission_id = run_once(engine)
        if submission_id is None:
            time.sleep(2)
        else:
            logger.info("Đã xử lý bài %s", submission_id)


if __name__ == "__main__":
    main()
