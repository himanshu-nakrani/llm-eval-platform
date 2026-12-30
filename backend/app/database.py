from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.config import Settings, get_settings, require_database_url


def create_db_engine(settings: Settings | None = None) -> Engine:
    """Create a PostgreSQL engine; no alternate database fallback is permitted."""

    resolved_settings = settings or get_settings()
    database_url = require_database_url(resolved_settings)
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        pool_timeout=30,
    )


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    return create_db_engine()


def get_db() -> Iterator[Session]:
    """Provide one request-scoped session; routers control transaction boundaries."""

    with Session(get_engine(), expire_on_commit=False) as session:
        yield session
