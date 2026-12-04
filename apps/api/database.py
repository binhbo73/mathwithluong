import os
from functools import lru_cache
from typing import Annotated, Iterator

from fastapi import Depends, HTTPException
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection, Engine


@lru_cache
def database_engine(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True)


def transaction() -> Iterator[Connection]:
    url = os.getenv("DATABASE_URL")
    if not url:
        raise HTTPException(503, "Chưa cấu hình cơ sở dữ liệu")
    with database_engine(url).begin() as connection:
        if connection.dialect.name == "sqlite":
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        yield connection


Database = Annotated[Connection, Depends(transaction, scope="function")]
