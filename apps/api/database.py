import os
from functools import lru_cache
from typing import Annotated, Iterator

from fastapi import Depends, HTTPException
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection, Engine


@lru_cache
def database_engine(url: str) -> Engine:
    options = {}
    # Pooler chế độ transaction của Supabase (cổng 6543) không giữ được prepared statement giữa các giao dịch.
    if url.startswith("postgresql") and ":6543/" in url:
        options["connect_args"] = {"prepare_threshold": None}
    return create_engine(url, pool_pre_ping=True, **options)


def transaction() -> Iterator[Connection]:
    url = os.getenv("DATABASE_URL")
    if not url:
        raise HTTPException(503, "Chưa cấu hình cơ sở dữ liệu")
    with database_engine(url).begin() as connection:
        if connection.dialect.name == "sqlite":
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        yield connection


Database = Annotated[Connection, Depends(transaction, scope="function")]
